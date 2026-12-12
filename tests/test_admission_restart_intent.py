"""The obligation to restart the supervisor is recorded before state changes.

A restart handler is lost when activation is deferred or a run is interrupted,
so a changing run writes a marker that only a successful restart removes. The
marker is useless if it is written after the change it records: an interruption
between the two would leave a changed host and no obligation. These tests
interrupt the production tasks at the point of change and require the marker to
exist anyway, and require a converged run to leave none.
"""

from __future__ import annotations

import typing as typ

import pytest
from admission_package_install import (
    install_vars,
    restart_marker,
    run,
    units_vars,
)
from role_harness.runner_models import FailedRoleResult

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness import RoleHarness


def test_an_install_interrupted_before_it_completes_still_owes_a_restart(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The marker is written before `uv tool install` can replace anything."""
    variables = install_vars(tmp_path)
    (tmp_path / "home/.local/bin/fail-install").write_text("", encoding="utf-8")

    result = run(install_harness, variables)

    assert isinstance(result, FailedRoleResult), result
    assert restart_marker(tmp_path).exists(), (
        "an interrupted install must leave the restart obligation behind"
    )


def test_a_failed_template_preflight_changes_nothing_and_owes_nothing(
    tmp_path: Path, units_harness: RoleHarness
) -> None:
    """A render that fails before any write leaves the host as it was.

    The managed cache unit is rendered last, so an undefined variable in it fails
    the dry run of that template. No file may be replaced and no restart is owed:
    the invariant is that the marker and the replaced files appear together or
    not at all. A failure injected at a real write of a template needs privileges
    the tests lack (an immutable or read-only destination); the install path's
    interruption test covers a genuine failure after the preflight, and the
    contract test pins that every record precedes every write.
    """
    result = units_harness.converge(
        units_vars(tmp_path, admission_sccache_dir="{{ no_such_variable }}")
    )

    assert isinstance(result, FailedRoleResult), result
    assert not (tmp_path / "home/.config/buildlimits/supervisor.toml").exists(), (
        "the dry run must fail before the configuration is replaced"
    )
    assert not restart_marker(tmp_path).exists(), (
        "nothing was changed, so no restart is owed"
    )


def test_a_unit_write_interrupted_part_way_still_owes_a_restart(
    tmp_path: Path, units_write_fault_harness: RoleHarness
) -> None:
    """A failed task after the first replacement retains the restart marker."""
    result = units_write_fault_harness.converge(units_vars(tmp_path))

    assert isinstance(result, FailedRoleResult), result
    assert (tmp_path / "home/.config/buildlimits/supervisor.toml").exists(), (
        "the injected failure must occur after the configuration is written"
    )
    assert not (tmp_path / "home/.config/systemd/user/buildlimits.slice").exists(), (
        "the later unit write must not run after the injected failure"
    )
    assert restart_marker(tmp_path).exists(), (
        "the completed configuration write must leave a restart obligation"
    )


def test_a_fresh_render_owes_a_restart(
    tmp_path: Path, units_harness: RoleHarness
) -> None:
    """Writing the configuration and units for the first time owes a restart."""
    result = units_harness.converge(units_vars(tmp_path))

    assert result.is_successful(), result
    assert restart_marker(tmp_path).exists(), "new units need a supervisor restart"


def test_a_converged_render_owes_nothing(
    tmp_path: Path, units_harness: RoleHarness
) -> None:
    """A rerun that finds every file current writes no marker and changes nothing."""
    first = units_harness.converge(units_vars(tmp_path))
    assert first.is_successful(), first
    restart_marker(tmp_path).unlink()

    result = units_harness.converge(units_vars(tmp_path))

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert not restart_marker(tmp_path).exists(), (
        "nothing changed, so no restart is owed"
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("admission_nofile_limit", 40000),
        ("admission_slots", 3),
        ("admission_sccache_cache_size", "64G"),
    ],
)
def test_a_changed_setting_owes_a_restart_before_it_is_written(
    tmp_path: Path, units_harness: RoleHarness, name: str, value: object
) -> None:
    """A setting changed by a later run is recorded, whichever file it lands in."""
    first = units_harness.converge(units_vars(tmp_path))
    assert first.is_successful(), first
    restart_marker(tmp_path).unlink()

    result = units_harness.converge(units_vars(tmp_path, **{name: value}))

    assert result.is_successful(), result
    assert restart_marker(tmp_path).exists(), (
        "a changed setting must be recorded as owing a restart"
    )
