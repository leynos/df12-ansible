"""Exercise the system role's journald retention contract through real Ansible.

The production tasks, handler and template run through the repository role
harness. The role's internal drop-in directory, owner and group are redirected
through extra vars, and a logging fake ``systemctl`` earlier on ``PATH``
reports a configurable journald state. What this proves is what Molecule cannot
on an unprivileged developer host: the argument-spec boundary, the role's own
first-task gate, the exact bytes written for the default and a changed pair,
the handler's notification-versus-restart distinction, and zero-change reruns.

Molecule owns the root-owned paths, the persisted drop-in and the merged
configuration source precedence. This suite does not prove that a running
daemon consumes the values, that retention lasts three days, or that the
drop-in survives a reboot; those are operator checks documented in
``docs/users-guide.md``.

Run with::

    make test
"""

from __future__ import annotations

import os
import typing as typ
from pathlib import Path

import pytest
import yaml
from system_journald_fake_systemctl import (
    FakeSystemctlConfig,
    read_systemctl_calls,
    restart_calls,
)
from system_journald_role_support import (
    DROPIN_NAME,
    ROLE_DIR,
    expected_dropin,
    prepare_case,
    role_variables,
    started_task_names,
)

HANDLER_NAME = "Restart systemd-journald after a retention change"
RESTART_STAMP = ".60-dev-env-retention.last-restart"
RETRY_MARKER = ".60-dev-env-retention.restart-pending"


@pytest.fixture(scope="module")
def default_limits() -> dict[str, str]:
    """Return the production journald size defaults."""
    defaults = typ.cast(
        "dict[str, object]",
        yaml.safe_load((ROLE_DIR / "defaults/main.yml").read_text(encoding="utf-8")),
    )
    return {
        "max_use": typ.cast("str", defaults["system_journald_max_use"]),
        "keep_free": typ.cast("str", defaults["system_journald_keep_free"]),
    }


def _assert_persisted(directory: Path, max_use: str, keep_free: str) -> None:
    """Assert the managed drop-in's bytes and metadata."""
    dropin = directory / DROPIN_NAME
    assert dropin.read_text(encoding="utf-8") == expected_dropin(max_use, keep_free), (
        "the drop-in must hold exactly the managed [Journal] directives"
    )
    assert (directory.stat().st_mode & 0o777) == 0o755, (
        "the drop-in directory must be traversable"
    )
    assert (dropin.stat().st_mode & 0o777) == 0o644, (
        "the drop-in must be readable by the journal daemon"
    )
    assert dropin.stat().st_uid == os.getuid(), "the drop-in must be owned"
    assert dropin.stat().st_gid == os.getgid(), "the drop-in must be grouped"


def test_a_fresh_converge_writes_defaults_and_restarts_journald(
    tmp_path: Path, default_limits: dict[str, str]
) -> None:
    """The first run creates the drop-in, notifies the handler and restarts."""
    case = prepare_case(tmp_path)
    result = case.harness.converge(role_variables(case.directory))

    assert result.is_successful(), result
    assert result.changed_count == 5, (
        "the directory, drop-in, restart, stamp and marker removal must each change"
    )
    _assert_persisted(
        case.directory, default_limits["max_use"], default_limits["keep_free"]
    )
    stamp = case.directory / RESTART_STAMP
    assert stamp.exists(), "a successful restart must record the activation"
    assert stamp.stat().st_mtime >= (case.directory / DROPIN_NAME).stat().st_mtime, (
        "the stamp must not predate the drop-in it activates"
    )
    assert restart_calls(read_systemctl_calls(case.calls)) == [
        ["try-restart", "systemd-journald.service"]
    ], "an active journal daemon must restart once for the changed drop-in"
    assert HANDLER_NAME in started_task_names(case.events), (
        "the restart must run through the production handler"
    )


def test_an_unchanged_rerun_changes_nothing(tmp_path: Path) -> None:
    """Re-applying the same limits neither rewrites nor restarts."""
    case = prepare_case(tmp_path)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first
    before = (case.directory / DROPIN_NAME).read_bytes()

    second = case.harness.converge(variables)

    assert second.is_successful(), second
    assert second.changed_count == 0, "an unchanged host must report no change"
    assert not (case.directory / RETRY_MARKER).exists(), (
        "a no-op write must clear its pre-write marker"
    )
    assert (case.directory / DROPIN_NAME).read_bytes() == before, (
        "the persisted bytes must not change"
    )
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 1, (
        "the handler must not restart an unchanged journal daemon again"
    )


def test_a_changed_limit_rewrites_the_dropin_and_restarts_journald(
    tmp_path: Path,
) -> None:
    """A new value changes the drop-in and the handler applies it once more."""
    case = prepare_case(tmp_path)
    first = case.harness.converge(role_variables(case.directory))
    assert first.is_successful(), first

    second = case.harness.converge(
        role_variables(
            case.directory,
            system_journald_max_use="16G",
            system_journald_keep_free="50G",
        )
    )

    assert second.is_successful(), second
    assert second.changed_count == 4, (
        "the drop-in, restart, stamp and marker removal must change"
    )
    _assert_persisted(case.directory, "16G", "50G")
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 2, (
        "each changed drop-in must restart the daemon exactly once"
    )


def test_an_unchanged_run_with_apply_disabled_leaves_no_marker(
    tmp_path: Path,
) -> None:
    """A deferred no-op must not restart journald when apply returns."""
    case = prepare_case(tmp_path)
    variables = role_variables(case.directory)
    first = case.harness.converge(variables)
    assert first.is_successful(), first

    deferred = case.harness.converge(variables | {"system_journald_apply": False})

    assert deferred.is_successful(), deferred
    assert deferred.changed_count == 0, "an unchanged host must report no change"
    assert not (case.directory / RETRY_MARKER).exists(), (
        "an unchanged run must not leave a marker for a later apply"
    )

    resumed = case.harness.converge(variables)

    assert resumed.is_successful(), resumed
    assert resumed.changed_count == 0, "a resumed apply owes no change"
    assert len(restart_calls(read_systemctl_calls(case.calls))) == 1, (
        "a deferred no-op must not restart journald when apply returns"
    )


def test_an_inactive_journald_is_not_restarted(
    tmp_path: Path, default_limits: dict[str, str]
) -> None:
    """A stopped daemon is left stopped; it reads the drop-in when started."""
    case = prepare_case(tmp_path, FakeSystemctlConfig(active=False))
    result = case.harness.converge(role_variables(case.directory))

    assert result.is_successful(), result
    assert result.changed_count == 4, (
        "the directory, drop-in, stamp and marker removal must change"
    )
    _assert_persisted(
        case.directory, default_limits["max_use"], default_limits["keep_free"]
    )
    assert (case.directory / RESTART_STAMP).exists(), (
        "an inactive service needs no restart but must record the activation"
    )
    assert not restart_calls(read_systemctl_calls(case.calls)), (
        "an inactive journal daemon must not be started by the handler"
    )
    assert HANDLER_NAME in started_task_names(case.events), (
        "the handler must still be notified so it can inspect the service"
    )


def test_a_disabled_apply_flag_writes_without_restarting(
    tmp_path: Path, default_limits: dict[str, str]
) -> None:
    """Operators can defer the restart while still persisting the drop-in."""
    case = prepare_case(tmp_path)
    result = case.harness.converge(
        role_variables(case.directory, system_journald_apply=False)
    )

    assert result.is_successful(), result
    assert result.changed_count == 2, (
        "only the directory and drop-in may change without a restart"
    )
    _assert_persisted(
        case.directory, default_limits["max_use"], default_limits["keep_free"]
    )
    assert (case.directory / RETRY_MARKER).exists(), (
        "a deferred restart must leave its pending marker"
    )
    assert not (case.directory / RESTART_STAMP).exists(), (
        "a deferred restart must not record an activation"
    )
    assert not restart_calls(read_systemctl_calls(case.calls)), (
        "system_journald_apply false must suppress the restart"
    )


def test_check_mode_without_the_directory_plans_no_child_write(
    tmp_path: Path,
) -> None:
    """A predicted parent directory defers the template and its notification."""
    case = prepare_case(tmp_path)
    result = case.harness.check(role_variables(case.directory))

    assert result.is_successful(), result
    assert result.changed_count == 1, (
        "only the directory creation may be planned in check mode"
    )
    assert not case.directory.exists(), "check mode must not create the directory"
    assert not (case.directory / DROPIN_NAME).exists(), (
        "check mode must not write the drop-in"
    )
    assert not restart_calls(read_systemctl_calls(case.calls)), (
        "check mode must not restart the daemon"
    )
    assert HANDLER_NAME not in started_task_names(case.events), (
        "a skipped child write must not notify the handler"
    )


def test_check_mode_with_the_directory_present_notifies_without_restarting(
    tmp_path: Path,
) -> None:
    """An existing parent lets the template plan a change, but never applies it."""
    case = prepare_case(tmp_path)
    case.directory.mkdir()
    case.directory.chmod(0o755)
    result = case.harness.check(role_variables(case.directory))

    assert result.is_successful(), result
    assert result.changed_count == 1, "only the drop-in write may be planned"
    assert not (case.directory / DROPIN_NAME).exists(), (
        "check mode must not write the drop-in"
    )
    assert not restart_calls(read_systemctl_calls(case.calls)), (
        "check mode must not restart the daemon"
    )
    assert HANDLER_NAME in started_task_names(case.events), (
        "the changed template must still notify the handler in check mode"
    )


def test_check_mode_after_convergence_reports_no_change(tmp_path: Path) -> None:
    """A converged host is already at the desired state in check mode."""
    case = prepare_case(tmp_path)
    variables = role_variables(case.directory)
    converged = case.harness.converge(variables)
    assert converged.is_successful(), converged
    restarts_before = len(restart_calls(read_systemctl_calls(case.calls)))

    result = case.harness.check(variables)

    assert result.is_successful(), result
    assert result.changed_count == 0, "check mode must agree with the converged state"
    assert len(restart_calls(read_systemctl_calls(case.calls))) == restarts_before, (
        "check mode must not restart the daemon"
    )


def test_a_budget_exactly_twice_the_file_size_is_accepted(
    tmp_path: Path, default_limits: dict[str, str]
) -> None:
    """Equivalent units at the exact two-file floor are accepted."""
    case = prepare_case(tmp_path)
    result = case.harness.converge(
        role_variables(
            case.directory,
            system_journald_max_use="2048M",
            system_journald_max_file_size="1G",
        )
    )

    assert result.is_successful(), result
    _assert_persisted(case.directory, "2048M", default_limits["keep_free"])
