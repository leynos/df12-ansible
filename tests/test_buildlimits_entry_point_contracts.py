"""Argument contracts for the standalone buildlimits entry points.

The client tasks and the admission credential preflight can be run without the
role's main entry point, so each carries its own argument specification. These
tests pin that they exist, that their declared defaults match the real ones,
and that the preflight sits before any installation.
"""

from __future__ import annotations

from test_buildlimits_roles import COLLECTION, _load


def test_the_clients_entry_point_declares_its_contract() -> None:
    """A caller can run the client tasks alone, so they carry a full argument spec."""
    specs = _load(COLLECTION / "roles/guildmaster/meta/argument_specs.yml")
    entries = specs["argument_specs"]
    assert set(entries) == {"main", "clients"}, entries.keys()
    defaults = _load(COLLECTION / "roles/guildmaster/defaults/main.yml")
    clients = entries["clients"]["options"]
    for name in (
        "guildmaster_clients",
        "guildmaster_activate",
        "guildmaster_client_manager_timeout",
        "guildmaster_drain_user_units",
        "guildmaster_drain_timeout",
    ):
        assert name in clients, name
        if name in defaults:
            assert clients[name].get("default") == defaults[name], name


def test_the_admission_preflight_declares_its_bounds() -> None:
    """The readiness bound and status paths are part of the role's contract."""
    specs = _load(COLLECTION / "roles/admission/meta/argument_specs.yml")
    defaults = _load(COLLECTION / "roles/admission/defaults/main.yml")
    options = specs["argument_specs"]["main"]["options"]
    for name in (
        "admission_manager_ready_retries",
        "admission_manager_ready_delay",
        "admission_manager_ready_timeout",
        "admission_proc_root",
        "admission_supervisor_status_path",
    ):
        assert name in options, name
        if name in defaults:
            assert options[name].get("default") == defaults[name], name
    tasks = _load(COLLECTION / "roles/admission/tasks/main.yml")
    names = [task["name"] for task in tasks]
    limits = names.index(
        "Check whether the user manager can grant the descriptor limit"
    )
    credentials = names.index("Require the user manager to hold the device group")
    install = names.index("Install the buildlimits package")
    assert limits < credentials < install, names
    preflight = tasks[credentials]
    assert preflight["when"] == [
        "admission_activate | bool",
        "admission_device_group | length > 0",
    ], preflight
