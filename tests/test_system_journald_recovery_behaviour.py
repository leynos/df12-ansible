"""Exercise the system role's journald restart and recovery contract.

The production handler and its probes run through the repository role harness
with a logging fake ``systemctl`` that can fail a restart, stop the unit during
a restart, or return success without recovering a failed unit. The suite proves
that the drop-in stays newer than the last-restart stamp after each failure and
that a later run retries the restart or starts the failed unit. Molecule owns
the root-owned paths and the merged configuration source precedence; this suite
does not prove elapsed retention or reboot persistence.
"""

from __future__ import annotations

from pathlib import Path

from role_harness import FailedRoleResult
from system_journald_fake_systemctl import (
    FakeSystemctlConfig,
    read_systemctl_calls,
    restart_calls,
    start_calls,
    write_fake_systemctl,
)
from system_journald_role_support import (
    DROPIN_NAME,
    Case,
    prepare_case,
    role_variables,
)

RESTART_STAMP = ".60-dev-env-retention.last-restart"
RETRY_MARKER = ".60-dev-env-retention.restart-pending"
DEFAULT_KEEP_FREE = "100G"


def _fail_one_restart(case: Case, variables: dict[str, object]) -> Path:
    """Converge once, prove the restart failed, and return the retry path."""
    first = case.harness.converge(variables)
    marker = case.directory / RETRY_MARKER
    stamp = case.directory / RESTART_STAMP
    assert isinstance(first, FailedRoleResult), first
    assert marker.exists(), "a failed restart must leave its retry marker"
    assert not stamp.exists(), "a failed restart must not record an activation"
    assert restart_calls(read_systemctl_calls(case.calls)) == [
        ["try-restart", "systemd-journald.service"]
    ], "the first run must attempt the restart once"
    return marker


def _assert_stamped(case: Case) -> None:
    """Assert the activation is stamped and its retry marker is cleared."""
    stamp = case.directory / RESTART_STAMP
    dropin = case.directory / DROPIN_NAME
    marker = case.directory / RETRY_MARKER
    assert stamp.exists(), "a successful activation must record its stamp"
    assert stamp.stat().st_mtime >= dropin.stat().st_mtime, (
        "the stamp must not predate the drop-in it activates"
    )
    assert not marker.exists(), "a successful activation must clear its marker"


def test_a_failed_restart_is_retried_on_the_next_run(tmp_path: Path) -> None:
    """A restart failure that leaves the unit active is retried."""
    case = prepare_case(tmp_path, FakeSystemctlConfig(fail_restart=True))
    variables = role_variables(case.directory)
    _fail_one_restart(case, variables)

    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(active=True),
    )
    second = case.harness.converge(variables)

    assert second.is_successful(), second
    calls = read_systemctl_calls(case.calls)
    assert len(restart_calls(calls)) == 2, "the later run must retry the restart"
    assert not start_calls(calls), "an active unit must not be started"
    _assert_stamped(case)


def test_a_restart_that_leaves_the_unit_failed_is_started_on_the_next_run(
    tmp_path: Path,
) -> None:
    """A failed restart that stopped the unit is recovered by starting it."""
    case = prepare_case(
        tmp_path,
        FakeSystemctlConfig(fail_restart=True, fail_restart_stops_unit=True),
    )
    variables = role_variables(case.directory)
    _fail_one_restart(case, variables)

    second = case.harness.converge(variables)

    assert second.is_successful(), second
    calls = read_systemctl_calls(case.calls)
    assert start_calls(calls) == [["start", "systemd-journald.service"]], (
        "a unit left failed by the restart must be started, not restarted"
    )
    assert len(restart_calls(calls)) == 1, (
        "the later run must not try-restart a failed unit"
    )
    _assert_stamped(case)


def test_a_restart_that_leaves_the_unit_failed_keeps_the_stamp_behind(
    tmp_path: Path,
) -> None:
    """A fresh probe after the restart catches a unit that failed there."""
    case = prepare_case(tmp_path, FakeSystemctlConfig(restart_leaves_failed=True))
    variables = role_variables(case.directory)

    first = case.harness.converge(variables)

    stamp = case.directory / RESTART_STAMP
    assert isinstance(first, FailedRoleResult), first
    assert not stamp.exists(), "a failed post-restart probe must not stamp"
    assert restart_calls(read_systemctl_calls(case.calls)) == [
        ["try-restart", "systemd-journald.service"]
    ], "the first run must attempt the restart once"

    second = case.harness.converge(variables)

    assert second.is_successful(), second
    calls = read_systemctl_calls(case.calls)
    assert start_calls(calls) == [["start", "systemd-journald.service"]], (
        "the next run must start the unit the restart left failed"
    )
    _assert_stamped(case)


def test_an_unconfirmed_recovery_fails_the_run(tmp_path: Path) -> None:
    """A start that returns zero but leaves the unit failed is not success."""
    case = prepare_case(
        tmp_path,
        FakeSystemctlConfig(failed=True, start_leaves_failed=True),
    )
    variables = role_variables(case.directory)

    first = case.harness.converge(variables)

    stamp = case.directory / RESTART_STAMP
    assert isinstance(first, FailedRoleResult), first
    assert not stamp.exists(), "an unconfirmed recovery must not stamp"
    assert start_calls(read_systemctl_calls(case.calls)) == [
        ["start", "systemd-journald.service"]
    ], "the recovery must be attempted once"

    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(failed=True),
    )
    second = case.harness.converge(variables)

    assert second.is_successful(), second
    assert len(start_calls(read_systemctl_calls(case.calls))) == 2, (
        "the next run must retry the recovery start"
    )
    _assert_stamped(case)


def test_a_pre_existing_failed_journald_is_started(tmp_path: Path) -> None:
    """The service-start contract also recovers a failure older than the role."""
    case = prepare_case(tmp_path, FakeSystemctlConfig(failed=True))
    result = case.harness.converge(role_variables(case.directory))

    assert result.is_successful(), result
    calls = read_systemctl_calls(case.calls)
    assert start_calls(calls) == [["start", "systemd-journald.service"]], (
        "a failed unit must be started, not restarted"
    )
    assert not restart_calls(calls), "a failed unit must not use try-restart"
    _assert_stamped(case)


def _diagnostic_messages(events: list[dict[str, object]]) -> list[str]:
    """Return the messages from the unconfirmed-activation diagnostic."""
    messages: list[str] = []
    for event in events:
        if event.get("event") != "runner_on_ok":
            continue
        data = event.get("event_data")
        if not isinstance(data, dict):
            continue
        if data.get("task") != "Report an unconfirmed journald activation":
            continue
        result = data.get("res")
        if isinstance(result, dict):
            messages.append(str(result.get("msg", "")))
    return messages


def test_an_unsettled_restart_reports_the_observed_state(tmp_path: Path) -> None:
    """The diagnostic names the post-restart state, not the initial one."""
    case = prepare_case(tmp_path, FakeSystemctlConfig(restart_state="activating"))
    result = case.harness.converge(role_variables(case.directory))

    assert result.is_successful(), result
    assert (case.directory / RETRY_MARKER).exists(), (
        "an unconfirmed activation must keep its marker"
    )
    messages = _diagnostic_messages(case.events)
    assert messages, "the unconfirmed activation must be reported"
    assert "[system-journald-activation-unconfirmed]" in messages[-1], messages[-1]
    assert "activating" in messages[-1], messages[-1]
    assert "reported 'active'" not in messages[-1], messages[-1]
