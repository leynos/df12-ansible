"""A restart the forwarding guard is owed survives the run that owed it.

The host is built by ``system_forwarding_host_fixtures``. A marker beside the
guard script records that a managed file was replaced and the running unit has
not yet been restarted and verified.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

    from system_forwarding_host_fixtures import Host

ON = {"system_ipv4_forwarding": True}
DECLINED = {**ON, "system_ipv4_forwarding_guard": False}
STAGED = {**ON, "system_ipv4_forwarding_apply": False}


def _marker(host: Host) -> Path:
    """Return the restart marker's path in the host's tree."""
    return host.root / "libexec/restart-pending"


def _restarts(calls: list[str]) -> int:
    """How many times the run restarted the unit."""
    return len([call for call in calls if "('state', 'restarted')" in call])


def _dry_run(host: Host) -> None:
    """Run the enabling role in check mode."""
    result = host.harness.check(host.variables(**ON))
    assert result.is_successful(), result


def _change_the_script(host: Host) -> None:
    """Give the role a new guard script, and nothing else new."""
    roles = host.root / "ansible_collections/dev_env_rocky_tests/role_harness/roles"
    script = roles / "forward_fixture/files/forward_guard.py"
    script.write_text(
        script.read_text(encoding="utf-8") + "\n# newer\n", encoding="utf-8"
    )


def _record_the_prediction(host: Host) -> Path:
    """Have every run, dry ones included, write down the restart decision."""
    roles = host.root / "ansible_collections/dev_env_rocky_tests/role_harness/roles"
    entry = roles / "forward_fixture/tasks/main.yml"
    record = host.root / "restart-due"
    entry.write_text(
        entry.read_text(encoding="utf-8")
        + "\n- name: Record the restart decision\n"
        + "  ansible.builtin.copy:\n"
        + '    content: "{{ system_ipv4_forwarding_restart_due | bool }}"\n'
        + f"    dest: {record}\n"
        + '    mode: "0644"\n'
        + "  check_mode: false\n",
        encoding="utf-8",
    )
    return record


def test_a_staged_guard_is_started_by_the_next_applying_run(host: Host) -> None:
    """Files written without apply still restart the unguarded watcher."""
    host.converge(**DECLINED)
    assert not (host.root / "table").exists(), "forwarding starts unguarded"
    assert host.converge(**STAGED) == [], "nothing is applied yet"
    assert _marker(host).exists(), "the restart is owed"

    calls = host.converge(**ON)

    assert _restarts(calls) == 1, calls
    assert (host.root / "table").exists(), "the guard must be loaded"
    assert not _marker(host).exists(), "the restart was made"
    assert _restarts(host.converge(**ON)) == 0, "a second run restarts nothing"


def test_a_run_interrupted_before_the_restart_still_restarts(host: Host) -> None:
    """A new script is in place, but the run died before the restart."""
    host.converge(**ON)
    _change_the_script(host)
    # Reading the control fails between writing the files and restarting.
    (host.root / "ip_forward").unlink()
    (host.root / "ip_forward").mkdir()
    assert _restarts(host.converge(succeeds=False, **ON)) == 0, "no restart yet"
    (host.root / "ip_forward").rmdir()
    (host.root / "ip_forward").write_text("1\n", encoding="ascii")

    calls = host.converge(**ON)

    assert _restarts(calls) == 1, calls
    assert not _marker(host).exists(), "the restart was made"


def test_a_failed_restart_is_made_once_by_a_later_run(host: Host) -> None:
    """The marker stays through a failure and goes after the repair."""
    (host.root / "bad-rules").touch()
    host.converge(succeeds=False, **ON)
    assert _marker(host).exists(), "nothing was verified"
    (host.root / "bad-rules").unlink()

    assert _restarts(host.converge(**ON)) == 1, "restarted once"
    assert not _marker(host).exists(), "verified, so nothing is owed"


def test_check_mode_predicts_the_restart_and_leaves_the_marker_alone(
    host: Host,
) -> None:
    """A dry run neither writes nor removes the marker."""
    due = _record_the_prediction(host)
    host.converge(**ON)
    _dry_run(host)
    assert due.read_text(encoding="utf-8") == "False", "nothing is owed"
    _change_the_script(host)

    _dry_run(host)

    assert due.read_text(encoding="utf-8") == "True", "the change needs a restart"
    assert not _marker(host).exists(), "check mode writes no marker"
    host.converge(**STAGED)
    _dry_run(host)
    assert due.read_text(encoding="utf-8") == "True", "the restart is still owed"
    assert _marker(host).exists(), "check mode removes no marker"


def test_switching_forwarding_off_clears_an_owed_restart(host: Host) -> None:
    """Nothing is left to restart once the unit is gone."""
    host.converge(**ON)
    _change_the_script(host)
    host.converge(**STAGED)

    host.converge(system_ipv4_forwarding=False)

    assert not _marker(host).exists(), "the marker goes with the guard"


def test_declining_the_guard_clears_an_owed_restart(host: Host) -> None:
    """The declined unit is restarted and nothing more is owed."""
    host.converge(**ON)
    host.converge(**{**DECLINED, "system_ipv4_forwarding_apply": False})

    assert _restarts(host.converge(**DECLINED)) == 1, "the new unit starts"
    assert not _marker(host).exists(), "the restart was made"
