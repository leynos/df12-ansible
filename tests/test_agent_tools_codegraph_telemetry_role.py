"""Contract tests for the role's CodeGraph telemetry sampler wiring.

``tasks/codegraph_telemetry.yml`` installs the sampler, the shared emitter
package and the alert rules, renders the service and timer, and retires the
timer on hand-off; ``codegraph_engine.yml`` announces provisioning restarts.
These tests pin that wiring without a systemd host: the rendered ``ExecStart``
is parsed by the sampler's own command line, and the installed package lists
are compared with the source tree. Molecule's ``rocky10-codegraph-daemon``
scenario proves the units on real systemd.

Run with::

    make test
"""

from __future__ import annotations

import shlex
import typing as typ

import pytest
from codegraph_daemon_expression_utils import daemon_tasks
from codegraph_engine_unit_render import render
from codegraph_telemetry_support import FILES_DIR, telemetry_module
from conftest import REPO_ROOT
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
TELEMETRY_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_telemetry.yml")
EMITTER_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_telemetry_emitter.yml")
LAUNCHER_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_launcher.yml")
PACKAGE_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_telemetry_package.yml")
LIVENESS_TASKS = load_yaml_tasks(ROLE_DIR / "tasks/codegraph_liveness.yml")
DEFAULTS = load_yaml_mapping(ROLE_DIR / "defaults/main.yml")
CONSTANTS = load_yaml_mapping(ROLE_DIR / "vars/main.yml")
NODE_EXPORTER_DEFAULTS = load_yaml_mapping(
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/node_exporter/defaults/main.yml"
)
ENABLED = [
    "agent_tools_manage_codegraph_daemon | bool",
    "agent_tools_codegraph_telemetry_enabled | bool",
]
cli = telemetry_module("codegraph_sampler", "cli")


def _variables(**overrides: object) -> dict[str, object]:
    """Return the role's defaults and constants with ``overrides`` applied.

    Returns
    -------
    dict[str, object]
        The variables the telemetry tasks read.
    """
    facts = {"getent_passwd": {"owner": ["x", "1500", "1500", "", "/home/owner", "sh"]}}
    variables = {
        **DEFAULTS,
        **CONSTANTS,
        "agent_tools_user": "owner",
        "agent_tools_home": "/home/owner",
        "ansible_facts": facts,
        "agent_tools_codegraph_telemetry_mount_point": "/home/owner/.lody",
        **overrides,
    }
    # The telemetry constants reference one another, and the textfile directory
    # in turn references the exporter's variable; render only those, because
    # other defaults read facts a unit test does not have. Each pass resolves
    # one level of reference, and the chain is two levels deep.
    for _ in range(2):
        variables = {
            name: render(value, variables)
            if name.startswith("agent_tools_codegraph_telemetry")
            else value
            for name, value in variables.items()
        }
    return variables


def _content(task_name: str, **overrides: object) -> str:
    """Render one ``copy`` task's ``content`` with the role's variables.

    Returns
    -------
    str
        The rendered file body.
    """
    task = find_yaml_task(TELEMETRY_TASKS, task_name)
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


def test_the_package_lists_are_the_source_directories() -> None:
    """A module added to a package but not to the install list fails here."""
    for variable, package in (
        ("agent_tools_codegraph_telemetry_package_files", "codegraph_telemetry"),
        ("agent_tools_codegraph_sampler_package_files", "codegraph_sampler"),
    ):
        on_disk = {path.name for path in (FILES_DIR / package).glob("*.py")}
        listed = typ.cast("list[str]", CONSTANTS[variable])
        assert set(listed) == on_disk, (
            f"{variable} must list exactly the files of {package}"
        )
        assert len(listed) == len(set(listed)), f"{variable} must not repeat a file"


def test_the_emitter_package_is_installed_for_every_consumer() -> None:
    """The sampler and the liveness check each get their own copy."""
    copy = typ.cast(
        "dict[str, str]",
        find_yaml_task(
            PACKAGE_TASKS,
            "Install the telemetry emitter package under {{ agent_tools_telemetry_package_dest }}",
        )["ansible.builtin.copy"],
    )
    assert copy["src"] == "codegraph_telemetry/{{ item }}", (
        "every copy comes from the one source tree"
    )
    assert copy["dest"].startswith(
        "{{ agent_tools_telemetry_package_dest }}/codegraph_telemetry/"
    ), "each consumer's copy sits in a package directory beside its entry script"
    for tasks, name, destination in (
        (
            EMITTER_TASKS,
            "Install the CodeGraph telemetry emitter package beside the commands",
            "agent_tools_codegraph_telemetry_dir",
        ),
        (
            LAUNCHER_TASKS,
            "Install the telemetry emitter package for the managed CodeGraph launcher",
            "agent_tools_codegraph_launcher_path",
        ),
        (
            LIVENESS_TASKS,
            "Install the telemetry emitter package for the liveness check",
            "agent_tools_codegraph_liveness_dir",
        ),
    ):
        include = find_yaml_task(tasks, name)
        assert (
            include["ansible.builtin.include_tasks"]
            == "codegraph_telemetry_package.yml"
        ), (
            "expected include['ansible.builtin.include_tasks'] == 'codegraph_telemetry_package.yml'"
        )
        variables = typ.cast("dict[str, object]", include["vars"])
        assert destination in str(variables["agent_tools_telemetry_package_dest"]), (
            f"{name} must install into the consumer's own directory"
        )


def test_the_liveness_check_has_a_directory_for_its_emitter_copy() -> None:
    """The copy has somewhere to land before the include runs."""
    task = find_yaml_task(
        LIVENESS_TASKS, "Ensure the CodeGraph liveness check directories exist"
    )
    assert any(
        str(path).endswith("/codegraph_telemetry")
        for path in typ.cast("list[str]", task["loop"])
    ), "the liveness directories must include codegraph_telemetry"


def _textfile_dir(variables: dict[str, object]) -> object:
    """Render the sampler's textfile directory with ``variables`` defined.

    Returns
    -------
    object
        The directory the sampler would write to.
    """
    return render(CONSTANTS["agent_tools_codegraph_telemetry_textfile_dir"], variables)


def test_the_textfile_directory_defaults_to_the_node_exporter_roles() -> None:
    """Without an override the sampler writes where node_exporter reads."""
    assert _textfile_dir({}) == NODE_EXPORTER_DEFAULTS["node_exporter_textfile_dir"], (
        "the two roles must agree on the textfile-collector directory"
    )


def test_an_overridden_node_exporter_textfile_directory_moves_the_sampler() -> None:
    """One override moves both, so the metrics never silently vanish."""
    variables: dict[str, object] = {"node_exporter_textfile_dir": "/srv/metrics"}
    assert _textfile_dir(variables) == "/srv/metrics", (
        "the sampler must follow the exporter's directory"
    )
    rendered = _content("Install the CodeGraph telemetry sampler service", **variables)
    assert "ReadWritePaths=/srv/metrics" in str(rendered), (
        "the sandbox must permit the effective directory"
    )
    assert "--textfile /srv/metrics/codegraph.prom" in str(rendered), (
        "the sampler must publish into the effective directory"
    )


def test_the_textfile_name_ends_in_prom_for_the_collector() -> None:
    """The collector only reads ``*.prom``."""
    variables = _variables()
    assert str(variables["agent_tools_codegraph_telemetry_textfile"]).endswith(
        "/codegraph.prom"
    ), "the published file must be named codegraph.prom"


def test_the_rendered_service_command_line_parses() -> None:
    """The role and the sampler cannot drift apart on their options."""
    unit = _content("Install the CodeGraph telemetry sampler service")
    exec_start = _directives(unit)["ExecStart"]
    argv = shlex.split(exec_start)

    assert argv[:2] == ["/usr/bin/python3", "-I"], "the sampler runs isolated"
    options = cli.parse(argv[3:])
    assert options.engine_unit == "codegraph-engine.service", (
        "expected options.engine_unit == 'codegraph-engine.service'"
    )
    assert options.owner_uid == "1500", "the owner's UID is passed for launcher records"
    assert options.engine_user == "codegraph", "the engine user's watches are counted"
    assert options.lody_mount_point == "/home/owner/.lody", "the mount is observed"
    assert options.liveness_unit == "codegraph-engine-liveness.service", (
        "expected options.liveness_unit == 'codegraph-engine-liveness.service'"
    )
    assert str(options.textfile) == (
        "/var/lib/node_exporter/textfile_collector/codegraph.prom"
    ), "the textfile is in the collector directory"
    assert str(options.state_path) == "/var/lib/codegraph-telemetry/state.json", (
        "the state is in the service's StateDirectory"
    )


@pytest.mark.parametrize(
    ("directive", "value"),
    [
        ("Type", "oneshot"),
        ("NoNewPrivileges", "yes"),
        ("ProtectSystem", "strict"),
        ("ProtectHome", "yes"),
        ("PrivateTmp", "yes"),
        ("PrivateDevices", "yes"),
        ("PrivateNetwork", "yes"),
        ("RestrictAddressFamilies", "AF_UNIX"),
        ("CapabilityBoundingSet", "CAP_DAC_READ_SEARCH CAP_SYS_PTRACE"),
        ("StateDirectory", "codegraph-telemetry"),
        ("ReadWritePaths", "/var/lib/node_exporter/textfile_collector"),
        ("MemoryMax", "128M"),
        ("TasksMax", "32"),
        ("RuntimeMaxSec", "90"),
    ],
)
def test_the_sampler_service_is_hardened_and_bounded(
    directive: str, value: str
) -> None:
    """Observation must not widen the host's attack surface or its load."""
    assert (
        _directives(_content("Install the CodeGraph telemetry sampler service"))[
            directive
        ]
        == value
    ), f"{directive} must be {value}"


def test_the_sampler_cannot_restart_or_reconfigure_anything() -> None:
    """The unit never invokes a state-changing systemctl verb or the engine."""
    unit = _content("Install the CodeGraph telemetry sampler service")
    for verb in ("restart", "stop", "kill", "reload", "daemon-reload", "set-property"):
        assert f"systemctl {verb}" not in unit, f"the unit must not run {verb}"


def test_the_timer_interval_follows_the_setting() -> None:
    """The role's interval reaches the timer."""
    timer = _content(
        "Install the CodeGraph telemetry sampler timer",
        agent_tools_codegraph_telemetry_interval="2min",
    )
    assert _directives(timer)["OnUnitActiveSec"] == "2min", "the interval is rendered"
    assert _directives(timer)["Unit"] == "codegraph-telemetry-sampler.service", (
        "expected _directives(timer)['Unit'] == 'codegraph-telemetry-sampler.service'"
    )


@pytest.mark.parametrize(
    ("tasks", "task_name"),
    [
        (TELEMETRY_TASKS, "Verify CodeGraph telemetry settings"),
        (EMITTER_TASKS, "Ensure the CodeGraph telemetry emitter directories exist"),
        (EMITTER_TASKS, "Install the CodeGraph telemetry emit command"),
        (TELEMETRY_TASKS, "Ensure the CodeGraph telemetry sampler directories exist"),
        (TELEMETRY_TASKS, "Install the CodeGraph telemetry sampler command"),
        (TELEMETRY_TASKS, "Install the CodeGraph telemetry sampler package"),
        (TELEMETRY_TASKS, "Install the CodeGraph alert rules"),
        (TELEMETRY_TASKS, "Install the CodeGraph telemetry sampler service"),
        (TELEMETRY_TASKS, "Install the CodeGraph telemetry sampler timer"),
        (TELEMETRY_TASKS, "Reload system units for the CodeGraph telemetry sampler"),
        (TELEMETRY_TASKS, "Enable and start the CodeGraph telemetry sampler timer"),
    ],
)
def test_installation_runs_only_for_a_managed_enabled_engine(
    tasks: list[dict[str, object]], task_name: str
) -> None:
    """Each install step is gated on both the engine and the sampler."""
    conditions = typ.cast("list[str]", find_yaml_task(tasks, task_name)["when"])
    assert conditions[:2] == ENABLED, f"{task_name} must be gated on both settings"


def test_the_hand_off_branch_retires_the_timer() -> None:
    """Handing the engine off, or disabling telemetry, stops the timer."""
    task = find_yaml_task(
        TELEMETRY_TASKS, "Stop and disable the CodeGraph telemetry sampler timer"
    )
    systemd = typ.cast("dict[str, object]", task["ansible.builtin.systemd"])
    assert systemd["enabled"] is False, "expected systemd['enabled'] is False"
    assert systemd["state"] == "stopped", "expected systemd['state'] == 'stopped'"
    conditions = " ".join(str(c) for c in typ.cast("list[object]", task["when"]))
    assert "not (agent_tools_manage_codegraph_daemon | bool" in conditions, (
        "expected 'not (agent_tools_manage_codegraph_daemon | bool' in conditions"
    )
    assert "agent_tools_codegraph_telemetry_enabled" in conditions, (
        "expected 'agent_tools_codegraph_telemetry_enabled' in conditions"
    )


def test_the_sampler_is_installed_before_the_engine_restart() -> None:
    """The provisioning announcement needs the emit command to exist."""
    names = [task.get("name") for task in daemon_tasks()]
    include = names.index("Manage the CodeGraph telemetry sampler")
    assert include < names.index(
        "Record the provisioning-driven CodeGraph engine restart"
    ), (
        "expected include < names.index('Record the provisioning-driven CodeGraph engine restart')"
    )
    assert include < names.index("Check CodeGraph engine runtime state"), (
        "expected include < names.index('Check CodeGraph engine runtime state')"
    )


@pytest.mark.parametrize(
    ("announce", "act", "action"),
    [
        (
            "Record the provisioning-driven CodeGraph engine restart",
            "Restart changed CodeGraph engine service",
            "restart_action=restart",
        ),
        (
            "Record the provisioning-driven CodeGraph engine start",
            "Start stopped CodeGraph engine service",
            "restart_action=start",
        ),
    ],
)
def test_each_provisioning_restart_is_announced_just_before_it_happens(
    announce: str, act: str, action: str
) -> None:
    """The announcement precedes, mirrors and never blocks the engine action."""
    tasks = daemon_tasks()
    names = [task.get("name") for task in tasks]
    assert names.index(announce) + 1 == names.index(act), (
        "nothing may sit between the announcement and the action"
    )
    announcement = tasks[names.index(announce)]
    action_task = tasks[names.index(act)]
    command = typ.cast("dict[str, list[str]]", announcement["ansible.builtin.command"])
    assert action in command["argv"], "the announcement names the action taken"
    assert "restart_reason=provisioning" in command["argv"], (
        "expected 'restart_reason=provisioning' in command['argv']"
    )
    assert announcement["failed_when"] is False, "telemetry never fails provisioning"
    assert announcement["changed_when"] is False, (
        "expected announcement['changed_when'] is False"
    )
    announced_when = typ.cast("list[str]", announcement["when"])
    for condition in typ.cast("list[str]", action_task["when"]):
        assert condition in announced_when, (
            f"the announcement must share the action's condition {condition!r}"
        )
