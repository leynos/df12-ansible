"""Contract tests for the ``df12.buildlimits`` roles.

The Molecule scenarios exercise the roles on Rocky Linux 10. These tests pin
the invariants a scenario cannot cheaply show: every public variable has one
documented default, the package pins are well formed, and the only restart of
the pool follows a drain.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
COLLECTION = REPO_ROOT / "ansible/ansible_collections/df12/buildlimits"
# The two site wrappers, build_limits_host and build_limits_user, are private;
# tests/site/test_buildlimits_site_roles.py holds the contracts that read them.
ROLE_DIRS = (
    COLLECTION / "roles/guildmaster",
    COLLECTION / "roles/admission",
    COLLECTION / "roles/handover",
)
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _load(path: Path) -> typ.Any:  # ruff: ignore[any-type] - parsed YAML has no static shape.
    """Parse a YAML file from the collection.

    Returns
    -------
    Any
        The parsed document.
    """
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _tasks(role: str, name: str) -> list[dict[str, object]]:
    """Flatten a task file, descending into blocks.

    Returns
    -------
    list[dict[str, object]]
        Every task in document order.
    """
    pending = list(_load(COLLECTION / "roles" / role / "tasks" / name))
    tasks: list[dict[str, object]] = []
    while pending:
        task = pending.pop(0)
        tasks.append(task)
        pending[:0] = task.get("block", [])
    return tasks


def test_pressure_journal_acceptance_brackets_only_the_drained_fixture_stop() -> None:
    """Native final snapshots are checked before a new supervisor resets state."""
    verify = _load(COLLECTION / "roles/admission/molecule/rocky10/verify.yml")
    tasks = verify[0]["tasks"]
    names = [task["name"] for task in tasks]
    active = names.index("Verify trusted pressure records and live reclamation")
    stop = names.index(
        "Stop drained fixture services before changing the descriptor limit"
    )
    final = names.index("Verify the final trusted zero-retention journal snapshot")
    restart = names.index("Verify an overridden descriptor limit after quiet startup")
    install = tasks[
        names.index("Install the disposable pressure-journal acceptance helper")
    ]
    assert install["become"] is True and install["become_user"] == "root", (
        "only copying the helper into the disposable fixture requires root"
    )
    assert active < stop < final < restart, "query before reset, after real reclamation"
    for index, phase in ((active, "active"), (final, "stopped")):
        task = tasks[index]
        assert task["ansible.builtin.command"]["argv"][-1] == phase, (
            "both phases execute the installed-package journal acceptance helper"
        )
        assert "XDG_RUNTIME_DIR" in task["environment"], (
            "queries use the builder runtime"
        )
        assert task["changed_when"] is False, "acceptance queries are read-only"
        assert task["until"] == f"{task['register']}.rc == 0", (
            "asynchronous native delivery retries every required assertion"
        )
        assert task["retries"] == 10 and task["delay"] == 1, (
            "missing telemetry fails after a bounded wait instead of silently passing"
        )


@pytest.mark.parametrize("role_dir", ROLE_DIRS, ids=lambda path: path.name)
def test_argument_specs_match_the_defaults(role_dir: Path) -> None:
    """Each default is declared, and a declared default equals the real one."""
    defaults = _load(role_dir / "defaults/main.yml")
    specs = _load(role_dir / "meta/argument_specs.yml")
    options = specs["argument_specs"]["main"]["options"]
    assert set(defaults) <= set(options), set(defaults) - set(options)
    for name, option in options.items():
        if "default" in option:
            assert option["default"] == defaults.get(name, option["default"]), name


def test_every_package_pin_is_a_sha256() -> None:
    """Each platform's package names its file and a full SHA-256."""
    defaults = _load(COLLECTION / "roles/guildmaster/defaults/main.yml")
    packages = defaults["guildmaster_packages"]
    assert set(packages) == {"el10", "fc43"}, packages
    for platform, package in packages.items():
        assert SHA256.match(package["sha256"]), platform
        assert f".{platform}.x86_64.rpm" in package["file"], platform


def test_the_pool_restarts_only_after_draining() -> None:
    """A restart replaces the pool, so it must wait for the device's holders."""
    restarts = [
        (name, index)
        for name in ("main.yml", "activate.yml", "install.yml", "restart.yml")
        for index, task in enumerate(_tasks("guildmaster", name))
        if typ.cast(
            "dict[str, object]", task.get("ansible.builtin.systemd_service", {})
        ).get("state")
        == "restarted"
    ]
    assert [name for name, _ in restarts] == ["restart.yml"], restarts
    tasks = _tasks("guildmaster", "restart.yml")
    names = [str(task.get("name")) for task in tasks]
    drained = names.index("Wait until nothing holds the token device")
    restarted = names.index("Restart guildmaster on the drained pool")
    assert drained < restarted, names
    wait = tasks[drained]
    assert wait.get("until") == (
        "guildmaster_draining.holders_complete"
        " and guildmaster_draining.holders | length == 0"
    ), wait


def test_clients_never_join_the_daemon_group() -> None:
    """Only guild is granted; the guildmaster group can open /dev/cuse."""
    grants = [
        task["ansible.builtin.user"]
        for name in ("main.yml", "clients.yml")
        for task in _tasks("guildmaster", name)
        if "ansible.builtin.user" in task
    ]
    assert grants == [{"name": "{{ item }}", "groups": "guild", "append": True}], grants


def test_admission_defaults_recover_a_starved_cache() -> None:
    """The declared default leaves automatic starvation recovery in place."""
    defaults = _load(COLLECTION / "roles/admission/defaults/main.yml")
    assert defaults["admission_cache_recovery"] == "starved", (
        "the role must not default to manual recovery of a starved cache"
    )


def test_cache_start_waits_for_admission_readiness() -> None:
    """Provisioning cannot start the cache before previous work is accounted for."""
    tasks = _tasks("admission", "activate.yml")
    cache_services = [
        typ.cast("dict[str, object]", task["ansible.builtin.systemd_service"])
        for task in tasks
        if "ansible.builtin.systemd_service" in task
        and typ.cast("dict[str, object]", task["ansible.builtin.systemd_service"]).get(
            "name"
        )
        == "buildlimits-sccache.service"
    ]
    assert cache_services, "activation explicitly manages cache enablement"
    assert all(
        "started" not in str(task.get("state", "")) for task in cache_services
    ), "cache start belongs to the supervisor's ordered readiness transaction"
    template = COLLECTION / "roles/admission/templates"
    supervisor = (template / "buildlimits-supervisor.service.j2").read_text()
    cache = (template / "buildlimits-sccache.service.j2").read_text()
    assert "Type=notify" in supervisor, "startup reports accounted readiness"
    assert "Before=buildlimits-sccache.service" in supervisor, "cache waits for READY"
    assert "After=buildlimits-supervisor.service" in cache, "cache preserves ordering"


def test_changed_admission_services_restart_gracefully_not_forcefully() -> None:
    """A changed unit, setting or package restarts through `systemctl restart`."""
    handlers = _load(COLLECTION / "roles/admission/handlers/main.yml")
    assert not any(
        task.get("ansible.builtin.systemd_service", {}).get("state") == "restarted"
        for task in handlers
    ), "the module's restart is not the documented graceful restart command"
    assert not any(
        "stopped" in str(task.get("ansible.builtin.systemd_service", {}))
        for task in handlers
    ), "a handler must never stop the supervisor, which would cancel waiting builds"
    tasks = _load(COLLECTION / "roles/admission/tasks/activate.yml")
    names = [task["name"] for task in tasks]
    flush = names.index(
        "Apply pending service changes with a graceful supervisor restart"
    )
    assert flush > names.index("Require a stopped cache before starting admission"), (
        "the restart must not begin admission over a live cache"
    )
    assert flush < names.index("Enable and start the supervisor"), (
        "the restart must precede the explicit supervisor start"
    )


def test_unaccounted_startup_does_not_restart_forever() -> None:
    """Sticky startup accounting refusal preserves an explicit operator boundary."""
    template = (
        COLLECTION / "roles/admission/templates/buildlimits-supervisor.service.j2"
    )
    assert "RestartPreventExitStatus=2" in template.read_text(), (
        "unaccounted previous cache work requires explicit recovery before restart"
    )


def test_supervisor_stop_timeout_cannot_reclaim_unaccounted_tokens() -> None:
    """Systemd must not kill a supervisor while detached cache work retains tokens."""
    root = COLLECTION / "roles/admission"
    text = (root / "templates/buildlimits-supervisor.service.j2").read_text(
        encoding="utf-8"
    )
    assert "TimeoutStopSec=infinity" in text, (
        "a stop deadline cannot kill the token owner before drain accounting"
    )


def test_cache_must_be_stopped_before_starting_an_inactive_supervisor() -> None:
    """Provisioning refuses a live cache before an inactive supervisor starts."""
    tasks = _load(COLLECTION / "roles/admission/tasks/activate.yml")
    start = next(
        index
        for index, task in enumerate(tasks)
        if task["name"] == "Enable and start the supervisor"
    )
    guard = next(
        (
            task
            for task in tasks[:start]
            if task["name"] == "Require a stopped cache before starting admission"
        ),
        None,
    )
    assert guard is not None, "unsafe startup must be refused before service activation"
    assert guard["ansible.builtin.assert"]["that"] == [
        "admission_sccache_state.stdout in ['inactive', 'failed']"
    ], "the cache stop must be verified"
    assert guard["when"] == [
        "admission_cache_mode == 'sccache'",
        "admission_supervisor_state.stdout != 'active'",
    ], "already-active admission remains usable"
