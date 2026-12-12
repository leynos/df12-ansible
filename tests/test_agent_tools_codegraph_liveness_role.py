"""Contract tests for the role's CodeGraph engine liveness timer.

``tasks/codegraph_liveness.yml`` installs the check, renders its service and
timer, and retires the timer on hand-off. These tests pin that wiring without
a systemd host: the rendered ``ExecStart`` is parsed by the check's own command
line, so the role and the check cannot drift apart, and the validation gate is
evaluated against an independent model of the values it must accept.
Molecule's ``rocky10-codegraph-daemon`` scenario proves the restart itself.

Run with::

    make test
"""

from __future__ import annotations

import shlex
import typing as typ

import pytest
from codegraph_daemon_expression_utils import daemon_tasks, evaluate
from codegraph_engine_unit_render import render
from codegraph_liveness_support import FILES_DIR, liveness_module
from conftest import REPO_ROOT
from hypothesis import given
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
LIVENESS_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_liveness.yml")
DEFAULTS = load_yaml_mapping(ROLE_DIR / "defaults/main.yml")
CONSTANTS = load_yaml_mapping(ROLE_DIR / "vars/main.yml")
SPECS = typ.cast(
    "dict[str, typ.Any]",
    load_yaml_mapping(ROLE_DIR / "meta/argument_specs.yml")["argument_specs"],
)
ENABLED = [
    "agent_tools_manage_codegraph_daemon | bool",
    "agent_tools_codegraph_liveness_enabled | bool",
]
SETTING_NAMES = (
    "agent_tools_codegraph_liveness_interval",
    "agent_tools_codegraph_liveness_timeout_seconds",
    "agent_tools_codegraph_liveness_attempts",
    "agent_tools_codegraph_liveness_retry_delay_seconds",
    "agent_tools_codegraph_liveness_startup_grace_seconds",
    "agent_tools_codegraph_liveness_max_restarts",
    "agent_tools_codegraph_liveness_restart_window_seconds",
)
cli = liveness_module("cli")


def _variables(**overrides: object) -> dict[str, object]:
    """Return the role's defaults and constants with ``overrides`` applied.

    Returns
    -------
    dict[str, object]
        The variables the liveness tasks read.
    """
    return {**DEFAULTS, **CONSTANTS, **overrides}


def _content(task_name: str, **overrides: object) -> str:
    """Render one ``copy`` task's ``content`` with the role's variables.

    Returns
    -------
    str
        The rendered file body.
    """
    task = find_yaml_task(LIVENESS_TASKS, task_name)
    copy = typ.cast("dict[str, object]", task["ansible.builtin.copy"])
    return str(render(copy["content"], _variables(**overrides)))


def _directives(unit: str) -> dict[str, str]:
    """Join continuation lines and map each directive to its value.

    Returns
    -------
    dict[str, str]
        Directive names to values; a repeated directive keeps its last value.
    """
    joined = unit.replace("\\\n", " ")
    return dict(
        line.split("=", 1)
        for line in joined.splitlines()
        if "=" in line and not line.startswith("#")
    )


def test_the_engine_entry_point_includes_the_check_after_its_own_lifecycle() -> None:
    """The hand-off branch retires the timer, and a managed engine runs first."""
    names = [task.get("name") for task in daemon_tasks()]
    include = names.index("Manage the CodeGraph engine liveness check")
    assert names.index("Start stopped CodeGraph engine service") < include, (
        "the engine must be started before the timer is armed"
    )
    assert names.index("Stop and disable the CodeGraph engine service") < include, (
        "a hand-off must stop the engine before retiring the timer"
    )
    task = daemon_tasks()[include]
    assert task["ansible.builtin.include_tasks"] == "codegraph_liveness.yml", (
        "the engine entry point must include the liveness tasks"
    )


def test_every_installed_module_is_the_package_on_disk() -> None:
    """Adding a module to the package without installing it fails here."""
    task = find_yaml_task(LIVENESS_TASKS, "Install the CodeGraph liveness check")
    installed = {item["src"] for item in typ.cast("list[dict[str, str]]", task["loop"])}
    on_disk = {"codegraph-engine-liveness"} | {
        f"codegraph_liveness/{path.name}"
        for path in (FILES_DIR / "codegraph_liveness").glob("*.py")
    }
    assert installed == on_disk, (
        "the install loop must list exactly the package's files"
    )


@pytest.mark.parametrize(
    "task_name",
    [
        "Verify CodeGraph engine liveness settings",
        "Ensure the CodeGraph liveness check directories exist",
        "Install the CodeGraph liveness check",
        "Describe the CodeGraph liveness probe workspace",
        "Install the CodeGraph liveness service",
        "Install the CodeGraph liveness timer",
        "Reload system units for the CodeGraph liveness check",
        "Enable and start the CodeGraph liveness timer",
    ],
)
def test_installation_runs_only_for_a_managed_enabled_engine(task_name: str) -> None:
    """Each install step is gated on both the engine and the check."""
    conditions = typ.cast(
        "list[str]", find_yaml_task(LIVENESS_TASKS, task_name)["when"]
    )
    assert conditions[:2] == ENABLED, (
        "the task must be gated on both the engine and the check"
    )


def test_a_disabled_or_handed_off_check_stops_its_timer() -> None:
    """Turning either switch off stops and disables the timer it left behind."""
    task = find_yaml_task(
        LIVENESS_TASKS, "Stop and disable the CodeGraph liveness timer"
    )
    args = typ.cast("dict[str, object]", task["ansible.builtin.systemd"])
    conditions = typ.cast("list[str]", task["when"])
    assert args == {
        "name": "{{ agent_tools_codegraph_liveness_timer }}",
        "enabled": False,
        "state": "stopped",
    }, "the timer must be stopped and disabled"
    gate = conditions[0]
    for managed, enabled in ((True, True), (True, False), (False, True)):
        expected_to_stop = not (managed and enabled)
        stops = evaluate(
            gate.replace("| bool", ""),
            agent_tools_manage_codegraph_daemon=managed,
            agent_tools_codegraph_liveness_enabled=enabled,
        )
        assert stops is expected_to_stop, (
            f"managed={managed}, enabled={enabled} must "
            f"{'stop' if expected_to_stop else 'keep'} the timer"
        )


def test_the_rendered_service_runs_the_check_with_the_role_settings() -> None:
    """``ExecStart`` parses with the check's own CLI into the role defaults."""
    service = _directives(_content("Install the CodeGraph liveness service"))
    argv = shlex.split(service["ExecStart"])
    assert argv[:3] == [
        "/usr/bin/python3",
        "-I",
        "/usr/local/libexec/codegraph-liveness/codegraph-engine-liveness",
    ], "the service must run the installed entry script in isolated mode"
    options = cli.parse(argv[3:])
    assert options.unit == "codegraph-engine.service", (
        "the check must watch the managed engine unit"
    )
    assert options.socket_path == "/run/codegraph/cg-engine.sock", (
        "the check must probe the managed socket"
    )
    assert options.workspace == "/opt/codegraph/liveness-probe", (
        "the check must attach the managed probe workspace"
    )
    settings = options.settings
    assert (settings.timeout, settings.attempts, settings.retry_delay) == (60, 3, 30), (
        "the probe timing must follow the role defaults"
    )
    assert (settings.startup_grace, settings.max_restarts) == (600, 3), (
        "the grace and budget must follow the role defaults"
    )
    assert settings.restart_window == 3600, "the window must follow the role default"
    assert str(options.state_path) == "/var/lib/codegraph-liveness/restarts.json", (
        "the history must live in the service's state directory"
    )


def test_the_rendered_service_is_bounded_and_unprivileged() -> None:
    """The run is time-bounded, holds no capability, and reaches only AF_UNIX."""
    service = _directives(
        _content(
            "Install the CodeGraph liveness service",
            agent_tools_codegraph_liveness_attempts=2,
            agent_tools_codegraph_liveness_timeout_seconds=5,
            agent_tools_codegraph_liveness_retry_delay_seconds=1,
        )
    )
    assert service["TimeoutStartSec"].strip() == str(2 * (5 + 1) + 360), (
        "the start timeout must cover every attempt plus the restart bound"
    )
    assert service["Type"] == "oneshot", "the check must run as a oneshot"
    assert not service["CapabilityBoundingSet"], "the bounding set must be empty"
    assert service["SupplementaryGroups"] == "lody", (
        "the socket must be reached through the shared group"
    )
    assert service["RestrictAddressFamilies"] == "AF_UNIX", (
        "the check must use only Unix sockets"
    )
    assert service["StateDirectory"] == "codegraph-liveness", (
        "the history must live in the managed state directory"
    )
    assert service["ProtectSystem"] == "strict", "the check must see a read-only system"


def test_the_rendered_timer_repeats_from_each_run_start() -> None:
    """A failed run still schedules the next one at the configured interval."""
    timer = _directives(
        _content(
            "Install the CodeGraph liveness timer",
            agent_tools_codegraph_liveness_interval="2min",
        )
    )
    assert timer["OnBootSec"] == "2min", (
        "the first run must wait one interval after boot"
    )
    assert timer["OnUnitActiveSec"] == "2min", (
        "runs must repeat at the interval from each start"
    )
    assert timer["Unit"] == "codegraph-engine-liveness.service", (
        "the timer must start the liveness service"
    )
    assert timer["WantedBy"] == "timers.target", (
        "the timer must be enabled through timers.target"
    )


def test_the_argument_specs_document_every_setting_with_its_default() -> None:
    """The public schema and the defaults name the same values."""
    options = SPECS["codegraph_engine"]["options"]
    for name in ("agent_tools_codegraph_liveness_enabled", *SETTING_NAMES):
        assert options[name]["default"] == DEFAULTS[name], name


def _validation() -> list[str]:
    """Return the liveness gate's expressions in setting order."""
    task = find_yaml_task(LIVENESS_TASKS, "Verify CodeGraph engine liveness settings")
    return typ.cast(
        "list[str]",
        typ.cast("dict[str, object]", task["ansible.builtin.assert"])["that"],
    )


def test_the_defaults_pass_the_gate() -> None:
    """The shipped defaults are valid settings."""
    variables = _variables()
    assert all(evaluate(expression, **variables) for expression in _validation()), (
        "the shipped defaults must pass the settings gate"
    )


# Independent model: (minimum, maximum digits) per whole-number setting.
_BOUNDS = {
    "agent_tools_codegraph_liveness_timeout_seconds": (1, 5),
    "agent_tools_codegraph_liveness_attempts": (1, 2),
    "agent_tools_codegraph_liveness_retry_delay_seconds": (0, 5),
    "agent_tools_codegraph_liveness_startup_grace_seconds": (0, 6),
    "agent_tools_codegraph_liveness_max_restarts": (0, 3),
    "agent_tools_codegraph_liveness_restart_window_seconds": (1, 7),
}


def _model_accepts(name: str, text: str) -> bool:
    """Return whether ``text`` is a canonical whole number in ``name``'s range."""
    minimum, digits = _BOUNDS[name]
    is_canonical = text.isascii() and text.isdigit() and (text == "0" or text[0] != "0")
    return is_canonical and len(text) <= digits and int(text) >= minimum


@given(
    name=st.sampled_from(sorted(_BOUNDS)),
    text=st.one_of(
        st.integers(min_value=-5, max_value=10**8).map(str),
        st.text(alphabet="0123456789-. x", max_size=9),
    ),
)
def test_the_gate_matches_an_independent_model(name: str, text: str) -> None:
    """Each whole-number setting is accepted exactly when the model accepts it."""
    expression = _validation()[SETTING_NAMES.index(name)]
    assert evaluate(expression, **_variables(**{name: text})) is _model_accepts(
        name, text
    ), "the gate must agree with the independent model"


@pytest.mark.parametrize(
    ("interval", "is_valid"),
    [
        ("5min", True),
        ("30s", True),
        ("1h", True),
        ("0min", False),
        ("5", False),
        ("5 min", False),
        ("1d", False),
    ],
)
def test_the_interval_takes_whole_seconds_minutes_or_hours(
    interval: str, is_valid: bool
) -> None:
    """The timer interval is a plain systemd span the unit can carry verbatim."""
    expression = _validation()[0]
    assert (
        evaluate(expression, agent_tools_codegraph_liveness_interval=interval)
        is is_valid
    ), "the interval gate must accept exactly whole s, min or h"
