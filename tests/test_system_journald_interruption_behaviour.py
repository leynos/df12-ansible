"""Exercise journald retry across interrupted writes and repairs.

The production tasks run through the role harness with test-only tasks that
mutate the drop-in after its probe and fail between the template and its
outcome record, before the handler. These cases prove
that the pending marker preserves the template's own change outcome across a
mode-only repair, a restore forced by another writer, and a completed no-op.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from role_harness import FailedRoleResult
from system_journald_fake_systemctl import (
    FakeSystemctlConfig,
    read_systemctl_calls,
    restart_calls,
    write_fake_systemctl,
)
from system_journald_role_support import (
    DROPIN_NAME,
    Case,
    expected_dropin,
    prepare_case,
    role_variables,
)

RESTART_STAMP = ".60-dev-env-retention.last-restart"
RETRY_MARKER = ".60-dev-env-retention.restart-pending"
DEFAULT_KEEP_FREE = "100G"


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


def test_an_interrupted_write_is_retried_when_the_content_matches(
    tmp_path: Path,
) -> None:
    """A destination changed after activation is reapplied and stamped."""
    case = prepare_case(tmp_path)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    dropin = case.directory / DROPIN_NAME

    # Another process changes the drop-in after the activation stamp.
    dropin.write_text("Stale operator values\n", encoding="utf-8")
    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(fail_restart=True),
    )
    interrupted = case.harness.converge(variables)

    assert isinstance(interrupted, FailedRoleResult), interrupted
    assert dropin.read_text(encoding="utf-8") == expected_dropin(
        "32G", DEFAULT_KEEP_FREE
    ), "the template must restore the managed values"
    stamp = case.directory / RESTART_STAMP
    assert stamp.stat().st_mtime < dropin.stat().st_mtime, (
        "the interrupted activation must leave the drop-in newer than the stamp"
    )

    # The content already matches, so only the stamp comparison can retry.
    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(),
    )
    retried = case.harness.converge(variables)

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 3, (
        "the next run must retry the activation despite matching content"
    )
    _assert_stamped(case)


def test_a_metadata_only_change_is_recovered_after_a_failed_restart(
    tmp_path: Path,
) -> None:
    """A mode repair does not update mtime, so the marker must drive the retry."""
    case = prepare_case(tmp_path)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    dropin = case.directory / DROPIN_NAME
    dropin.chmod(0o600)
    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(fail_restart=True),
    )

    failed = case.harness.converge(variables)

    assert isinstance(failed, FailedRoleResult), failed
    assert (dropin.stat().st_mode & 0o777) == 0o644, "the template must repair the mode"
    marker = case.directory / RETRY_MARKER
    assert marker.exists(), "the failed restart must leave its retry marker"

    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(),
    )
    retried = case.harness.converge(variables)

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 3, (
        "the next run must retry the restart from the marker"
    )
    _assert_stamped(case)


def test_an_older_timestamp_change_is_recovered_after_a_failed_restart(
    tmp_path: Path,
) -> None:
    """The retry marker covers a change whose timestamp is not newer."""
    case = prepare_case(tmp_path)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    dropin = case.directory / DROPIN_NAME
    stamp = case.directory / RESTART_STAMP
    old = stamp.stat().st_mtime - 60

    dropin.write_text("Stale operator values\n", encoding="utf-8")
    os.utime(dropin, (old, old))
    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(fail_restart=True),
    )
    failed = case.harness.converge(variables)

    assert isinstance(failed, FailedRoleResult), failed
    marker = case.directory / RETRY_MARKER
    assert marker.exists(), "the failed restart must leave its retry marker"

    # The template has restored the managed content; force the timestamp
    # behind the stamp to prove the marker, not mtime, drives the retry.
    old = stamp.stat().st_mtime - 60
    os.utime(dropin, (old, old))
    write_fake_systemctl(
        tmp_path / "fake-bin",
        case.calls,
        FakeSystemctlConfig(),
    )
    retried = case.harness.converge(variables)

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 3, (
        "the next run must retry from the marker despite the old timestamp"
    )
    _assert_stamped(case)


def test_an_interruption_after_the_write_is_retried_from_the_marker(
    tmp_path: Path,
) -> None:
    """The pre-write marker survives a stop before the handler starts."""
    case = prepare_case(tmp_path, interrupt=True)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    dropin = case.directory / DROPIN_NAME
    stamp = case.directory / RESTART_STAMP

    # Simulate a clock-adjusted change whose timestamp is not newer.
    dropin.write_text("Stale operator values\n", encoding="utf-8")
    old = stamp.stat().st_mtime - 60
    os.utime(dropin, (old, old))

    interrupted = case.harness.converge(
        variables | {"system_journald_test_interrupt": True}
    )

    assert isinstance(interrupted, FailedRoleResult), interrupted
    marker = case.directory / RETRY_MARKER
    assert marker.exists(), "the pre-write marker must survive the interruption"
    assert restart_calls(read_systemctl_calls(case.calls)) == [
        ["try-restart", "systemd-journald.service"]
    ], "the interrupted run must not reach the handler"

    # The template has restored the managed content; force its timestamp
    # behind the stamp so only the marker can drive the retry.
    old = stamp.stat().st_mtime - 60
    os.utime(dropin, (old, old))

    retried = case.harness.converge(
        variables | {"system_journald_test_interrupt": False}
    )

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 2, (
        "the next run must retry from the pre-write marker"
    )
    _assert_stamped(case)


def test_a_change_after_the_probe_is_still_retried(tmp_path: Path) -> None:
    """A write after a live probe leaves pending intent across the boundary."""
    case = prepare_case(tmp_path, interrupt=True)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    dropin = case.directory / DROPIN_NAME
    stamp = case.directory / RESTART_STAMP
    marker = case.directory / RETRY_MARKER

    # The injected mutation changes and applies the drop-in after its probe.
    interrupted = case.harness.converge(
        variables
        | {
            "system_journald_test_interrupt": True,
            "system_journald_test_mutate": True,
        }
    )

    assert isinstance(interrupted, FailedRoleResult), interrupted
    assert marker.read_text(encoding="utf-8").startswith("pending "), (
        "the interrupted write must keep its durable intent"
    )

    # The template restored the managed content; put the timestamp behind the
    # stamp so only the pending intent can drive the retry.
    old = stamp.stat().st_mtime - 60
    os.utime(dropin, (old, old))
    retried = case.harness.converge(
        variables
        | {
            "system_journald_test_interrupt": False,
            "system_journald_test_mutate": False,
        }
    )

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 2, (
        "the next run must retry the activation the restore owes"
    )
    _assert_stamped(case)


def test_an_interrupted_metadata_repair_is_retried(tmp_path: Path) -> None:
    """A mode-only repair leaves a durable outcome for the next run."""
    case = prepare_case(tmp_path, interrupt=True)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    dropin = case.directory / DROPIN_NAME
    dropin.chmod(0o600)

    failed = case.harness.converge(variables | {"system_journald_test_interrupt": True})

    assert isinstance(failed, FailedRoleResult), failed
    assert (dropin.stat().st_mode & 0o777) == 0o644, (
        "the run must have repaired the mode"
    )
    marker = case.directory / RETRY_MARKER
    assert marker.read_text(encoding="utf-8").startswith("pending "), (
        "the interrupted repair must keep its durable intent"
    )

    retried = case.harness.converge(
        variables | {"system_journald_test_interrupt": False}
    )

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 2, (
        "the next run must retry the activation the mode repair owes"
    )
    _assert_stamped(case)


def test_a_completed_noop_intent_does_not_restart_on_the_next_run(
    tmp_path: Path,
) -> None:
    """A marker left by a completed no-op must not restart journald."""
    case = prepare_case(tmp_path)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    restarts = len(restart_calls(read_systemctl_calls(case.calls)))
    dropin = case.directory / DROPIN_NAME
    marker = case.directory / RETRY_MARKER

    # Simulate the bare checksum a completed no-op leaves behind.
    checksum = hashlib.sha1(dropin.read_bytes(), usedforsecurity=False).hexdigest()
    marker.write_text(checksum, encoding="utf-8")

    second = case.harness.converge(variables)

    assert second.is_successful(), second
    assert len(restart_calls(read_systemctl_calls(case.calls))) == restarts, (
        "a no-op intent must not restart journald"
    )
    assert not marker.exists(), "the stale no-op intent must be cleared"


def test_an_interrupted_noop_intent_retries_once(tmp_path: Path) -> None:
    """An interrupted no-op schedules one activation, then clears."""
    case = prepare_case(tmp_path, interrupt=True, fail_after="intent")
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first

    interrupted = case.harness.converge(
        variables | {"system_journald_test_interrupt": True}
    )

    assert isinstance(interrupted, FailedRoleResult), interrupted
    marker = case.directory / RETRY_MARKER
    assert marker.read_text(encoding="utf-8").startswith("pending "), (
        "the interrupted no-op must leave pending intent"
    )

    retried = case.harness.converge(
        variables | {"system_journald_test_interrupt": False}
    )

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 2, (
        "an interrupted no-op must retry once because intent is pending"
    )
    _assert_stamped(case)


def test_pending_intent_is_preserved_while_replacing(tmp_path: Path) -> None:
    """Replacing a pending marker keeps durable intent across an interruption."""
    case = prepare_case(tmp_path, interrupt=True, fail_after="intent")
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    dropin = case.directory / DROPIN_NAME
    stamp = case.directory / RESTART_STAMP
    marker = case.directory / RETRY_MARKER
    marker.write_text("pending deadbeef", encoding="utf-8")
    old = stamp.stat().st_mtime - 60
    os.utime(dropin, (old, old))

    interrupted = case.harness.converge(
        variables | {"system_journald_test_interrupt": True}
    )

    assert isinstance(interrupted, FailedRoleResult), interrupted
    assert marker.read_text(encoding="utf-8").startswith("pending "), (
        "the replacement must preserve a durable pending intent"
    )

    retried = case.harness.converge(
        variables | {"system_journald_test_interrupt": False}
    )

    assert retried.is_successful(), retried
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 2, (
        "the next run must activate the preserved pending intent"
    )
    _assert_stamped(case)
