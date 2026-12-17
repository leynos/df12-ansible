"""Contract tests for the system role's journald flush recovery surface."""

from __future__ import annotations

import typing as typ
from pathlib import Path

import jinja2
import yaml
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
EXPECTED_DEFAULTS = {
    "system_journald_flush_recovery": ("bool", True),
    "system_journald_flush_interval": ("str", "5min"),
    "system_journald_flush_max_runtime_size": ("str", "512M"),
    "system_journald_flush_oversize": ("str", "refuse"),
    "system_journald_flush_backoff_seconds": ("int", 3600),
}
SERVICE_VARIABLES = {
    "system_journald_flush_script_path": "/usr/local/libexec/df12-journald-flush-recovery",
    "system_journald_flush_max_runtime_size": "512M",
    "system_journald_flush_oversize": "refuse",
    "system_journald_flush_backoff_seconds": 3600,
}


def _render(name: str, **variables: object) -> str:
    """Render a template from the role with *variables*."""
    template = jinja2.Template(
        (ROLE_DIR / "templates" / name).read_text(encoding="utf-8"),
        keep_trailing_newline=True,
    )
    return template.render(**variables)


def test_flush_settings_are_declared_once_with_one_default() -> None:
    """Each public setting has the same type and default in both places."""
    defaults = yaml.safe_load((ROLE_DIR / "defaults/main.yml").read_text("utf-8"))
    specs = yaml.safe_load((ROLE_DIR / "meta/argument_specs.yml").read_text("utf-8"))
    options = typ.cast("dict[str, dict[str, object]]", specs["argument_specs"]["main"]["options"])
    for name, (option_type, default) in EXPECTED_DEFAULTS.items():
        assert defaults[name] == default, f"{name} must default to {default!r}"
        assert options[name]["type"] == option_type, f"{name} has the wrong type"
        assert options[name]["default"] == default, f"{name}: spec default differs"
    assert options["system_journald_flush_oversize"]["choices"] == ["refuse", "shed"], (
        "only the two policies the script knows are accepted"
    )


def test_the_recovery_is_on_by_default_and_declared_as_such() -> None:
    """The timer is part of what the role does to journald unless turned off."""
    defaults = yaml.safe_load((ROLE_DIR / "defaults/main.yml").read_text("utf-8"))
    assert defaults["system_journald_flush_recovery"] is True, (
        "the recovery repairs a failure of the retention policy the role sets"
    )


def test_internal_locations_are_overridable_vars_not_defaults() -> None:
    """Tests redirect the script, unit directory and owner through extra vars."""
    variables = yaml.safe_load((ROLE_DIR / "vars/main.yml").read_text("utf-8"))
    defaults = yaml.safe_load((ROLE_DIR / "defaults/main.yml").read_text("utf-8"))
    internal = {k for k in variables if k.startswith("system_journald_flush_")}
    assert internal == {
        "system_journald_flush_script_path",
        "system_journald_flush_unit_directory",
        "system_journald_flush_unit_name",
        "system_journald_flush_owner",
        "system_journald_flush_group",
    }, "the internal flush locations must live in vars"
    assert internal.isdisjoint(defaults), "no internal location may be public"


def test_the_service_runs_the_installed_script_with_the_settings() -> None:
    """The unit passes the operator's limits to the script as options."""
    text = _render("df12-journald-flush-recovery.service.j2", **SERVICE_VARIABLES)
    lines = text.splitlines()
    assert lines[0].startswith("# Managed by"), "the file says who owns it"
    assert (
        "ExecStart=/usr/local/libexec/df12-journald-flush-recovery"
        " --max-runtime-size 512M --oversize refuse --backoff-seconds 3600"
    ) in lines, "the limits reach the script"
    for expected in (
        "Type=oneshot",
        "StateDirectory=df12-journald-flush-recovery",
        "SyslogIdentifier=journald-flush-recovery",
        "After=systemd-journal-flush.service",
    ):
        assert expected in lines, f"the service must set {expected}"


def test_the_service_may_outlive_the_flush_it_waits_for() -> None:
    """The unit timeout exceeds the script's own flush timeout."""
    text = _render("df12-journald-flush-recovery.service.j2", **SERVICE_VARIABLES)
    assert "TimeoutStartSec=35min" in text.splitlines(), (
        "the script waits up to 30 minutes for a flush; the unit must wait longer"
    )


def test_the_timer_waits_after_boot_and_between_runs() -> None:
    """The first check follows the boot-time flush; later ones follow each run."""
    text = _render(
        "df12-journald-flush-recovery.timer.j2", system_journald_flush_interval="10min"
    )
    lines = text.splitlines()
    for expected in (
        "OnBootSec=10min",
        "OnUnitInactiveSec=10min",
        "WantedBy=timers.target",
    ):
        assert expected in lines, f"the timer must set {expected}"
    assert not any(line.startswith("Persistent=") for line in lines), (
        "a missed run needs no catching up: the next check is soon enough"
    )


def test_the_task_file_is_the_last_include_of_the_role() -> None:
    """Retention comes first; the recovery follows the rest of the repairs."""
    tasks = load_yaml_tasks(ROLE_DIR / "tasks/main.yml")
    include = tasks[-1]
    assert include.get("ansible.builtin.include_tasks") == "journald_flush_recovery.yml", (
        "the recovery timer is installed after the other repairs"
    )


def test_the_script_is_installed_executable_and_root_owned() -> None:
    """The role copies the script it ships, executable, with a validation step."""
    tasks = load_yaml_tasks(ROLE_DIR / "tasks/journald_flush_recovery.yml")
    copy = task_module(
        find_yaml_task(tasks, "Install the journald flush recovery script"),
        "ansible.builtin.copy",
    )
    assert copy["src"] == "journald_flush_recovery.py", "the shipped script is copied"
    assert copy["mode"] == "0755", "the script must be executable"
    assert copy["owner"] == "{{ system_journald_flush_owner }}", "root owns it"


def test_validation_runs_before_any_write() -> None:
    """A bad setting must fail before the role touches the host."""
    tasks = load_yaml_tasks(ROLE_DIR / "tasks/journald_flush_recovery.yml")
    names = [typ.cast("str", t.get("name", "")) for t in tasks]
    validate = [i for i, n in enumerate(names) if n.startswith("Validate")]
    writes = [i for i, n in enumerate(names) if n.startswith("Install")]
    assert validate, "there must be a validation task"
    assert not writes or max(validate) < min(writes), "validation precedes every write"
