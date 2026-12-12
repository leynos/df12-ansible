"""Compatibility coverage for a deliberately downgraded admission package.

A package that predates the archive command provides six console scripts and
declares no entry point for the seventh. The install decision requires the
archive command only when the package declares it, or when recording is
selected, so the documented ``admission_cache_outcomes: ''`` downgrade
converges instead of reinstalling, writing a restart marker and restarting the
supervisor on every run. A package that declares it but has lost the executable
or its link stays in the repair path.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from admission_package_install import (
    install_vars,
    restart_marker,
    run,
    tools_root,
    uv_calls,
)

if typ.TYPE_CHECKING:
    from role_harness import RoleHarness

ENTRY_POINTS = "buildlimits-1.0.dist-info/entry_points.txt"
ARCHIVE = "build-limits-outcome-archive"


def _remove_pre_archive_package(tmp_path: Path) -> None:
    """Remove the archive script from the stand-in install and its declaration."""
    link = tmp_path / "home/.local/bin" / ARCHIVE
    target = link.resolve()
    link.unlink()
    target.unlink()
    entry_points = next((tools_root(tmp_path) / "buildlimits/lib").rglob(ENTRY_POINTS))
    lines = entry_points.read_text(encoding="utf-8").splitlines()
    entry_points.write_text(
        "\n".join(line for line in lines if not line.startswith(f"{ARCHIVE} =")) + "\n",
        encoding="utf-8",
    )


def test_a_package_without_the_archive_script_converges_when_recording_is_off(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A legacy package is current once it no longer declares the archive command."""
    variables = install_vars(tmp_path, admission_cache_outcomes="")
    first = run(install_harness, variables)
    assert first.is_successful(), first

    _remove_pre_archive_package(tmp_path)
    (tmp_path / "home/restart-notified").unlink()

    result = run(install_harness, variables)

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert len(uv_calls(tmp_path)) == 1, (
        "a package without the archive command must not reinstall forever"
    )
    assert not (tmp_path / "home/restart-notified").exists(), (
        "a converged downgrade must not restart the supervisor"
    )


def test_a_damaged_archive_link_is_repaired_while_recording_is_off(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The staging pass repairs a link whose package still declares the script."""
    variables = install_vars(tmp_path, admission_cache_outcomes="")
    first = run(install_harness, variables)
    assert first.is_successful(), first

    link = tmp_path / "home/.local/bin/build-limits-outcome-archive"
    link.unlink()

    result = run(install_harness, variables)

    assert result.is_successful(), result
    assert link.is_symlink(), "the staging pass must restore the archive link"
    assert len(uv_calls(tmp_path)) == 2, (
        "a damaged link into a package that provides it must reinstall"
    )


def test_a_missing_archive_executable_is_repaired_while_recording_is_off(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A declared script whose executable vanished is reinstalled."""
    variables = install_vars(tmp_path, admission_cache_outcomes="")
    first = run(install_harness, variables)
    assert first.is_successful(), first

    executable = tools_root(tmp_path) / "buildlimits/bin/build-limits-outcome-archive"
    executable.unlink()

    result = run(install_harness, variables)

    assert result.is_successful(), result
    assert executable.exists(), "the staging pass must restore the executable"
    assert len(uv_calls(tmp_path)) == 2, (
        "a declared script whose executable is gone must reinstall"
    )


def test_recording_mode_repairs_a_damaged_archive_link_on_the_adopted_pin(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A completed staged pass may repair its adopted pin while recording."""
    first = run(install_harness, install_vars(tmp_path, admission_cache_outcomes="off"))
    assert first.is_successful(), first
    restart_marker(tmp_path).unlink()

    link = tmp_path / "home/.local/bin/build-limits-outcome-archive"
    link.unlink()
    (tmp_path / "home/restart-notified").unlink()

    result = run(
        install_harness, install_vars(tmp_path, admission_cache_outcomes="record")
    )

    assert result.is_successful(), result
    assert link.is_symlink(), "recording mode must repair the adopted pin's link"
    assert len(uv_calls(tmp_path)) == 2, "a damaged link must reinstall the package"


def test_recording_mode_refuses_a_pin_that_was_not_staged(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A different pin still needs the recording-off staging pass."""
    first = run(install_harness, install_vars(tmp_path, admission_cache_outcomes="off"))
    assert first.is_successful(), first
    restart_marker(tmp_path).unlink()

    result = run(
        install_harness,
        install_vars(
            tmp_path,
            admission_cache_outcomes="record",
            admission_package_rev="0123456789abcdef0123456789abcdef01234567",
        ),
    )

    assert not result.is_successful(), result
    assert len(uv_calls(tmp_path)) == 1, "an unstaged pin must not be installed"
