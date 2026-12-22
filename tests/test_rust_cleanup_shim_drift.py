"""The scheduled cleaner run reports a Cargo shim that has been replaced.

``rustup self update`` puts its own ``cargo`` proxy back over the lease shim,
after which builds run unleased and nothing else says so. With leasing on, the
service unit therefore checks the shim's marker line before each sweep and
writes one warning to the user journal when it is gone.
"""

from __future__ import annotations

import shlex
import subprocess
import typing as typ

import pytest
from rust_cleanup_cargo_shim_support import SHIM_MARKER
from rust_cleanup_role_support import render_template

if typ.TYPE_CHECKING:
    from pathlib import Path

_PREFIX = "rust-cleanup: WARNING: cargo lease shim replaced at "
_SUFFIX = ": builds run without a lease; rerun provisioning"


def _unit(cargo: Path, *, leasing: bool) -> str:
    """Render the service unit for a Cargo entry at ``cargo``."""
    return render_template(
        "rust-cleanup.service.j2",
        rust_cleanup_entrypoint="/home/test/.local/bin/rust-cleanup",
        rust_cleanup_manage_scan_roots=False,
        rust_cleanup_lease_cargo=leasing,
        rust_cleanup_cargo_shim_path=str(cargo),
        rust_cleanup_cargo_shim_marker=SHIM_MARKER,
    )


def _check_argv(unit: str) -> list[str]:
    """Return the drift check's argv as systemd would pass it."""
    (line,) = [line for line in unit.splitlines() if line.startswith("ExecStartPre=")]
    words = shlex.split(line.removeprefix("ExecStartPre=").removeprefix("-"))
    # systemd turns ``$$`` into ``$`` and ``%%`` into ``%``.
    return [word.replace("$$", "$").replace("%%", "%") for word in words]


def _run_check(cargo: Path) -> subprocess.CompletedProcess[str]:
    """Run the rendered check against ``cargo``."""
    return subprocess.run(
        _check_argv(_unit(cargo, leasing=True)),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture(params=["bin", "odd dir %h $HOME"], ids=["plain", "odd"])
def cargo(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    """Return a Cargo entry path, also one systemd would otherwise expand.

    Returns
    -------
    pathlib.Path
        Path of the entry inside an existing directory.
    """
    directory = tmp_path / str(request.param)
    directory.mkdir()
    return directory / "cargo"


def test_the_shim_in_place_is_silent(cargo: Path) -> None:
    """A marked shim writes nothing to the journal.

    Parameters
    ----------
    cargo : pathlib.Path
        Fixture: the Cargo entry.
    """
    cargo.write_text(f"#!/bin/sh\n{SHIM_MARKER}\n", encoding="utf-8")

    result = _run_check(cargo)

    assert (result.returncode, result.stdout, result.stderr) == (0, "", ""), (
        "a shim in place was reported"
    )


@pytest.mark.parametrize("replacement", ["proxy", "missing"])
def test_a_replaced_shim_is_reported_at_warning_priority(
    cargo: Path, replacement: str
) -> None:
    """A proxy put back, or no entry at all, is one warning and no failure.

    Parameters
    ----------
    cargo : pathlib.Path
        Fixture: the Cargo entry.
    replacement : str
        What stands where the shim was.
    """
    if replacement == "proxy":
        cargo.write_bytes(b"\x7fELF rustup proxy")

    result = _run_check(cargo)

    assert result.returncode == 0, "the warning must not fail the sweep"
    # ``<4>`` is the journal's warning priority.
    assert result.stdout == f"<4>{_PREFIX}{cargo}{_SUFFIX}\n", result.stdout
    assert not result.stderr, result.stderr


def test_without_leasing_the_unit_has_no_check(cargo: Path) -> None:
    """A host that never asked for the shim is not warned about it.

    Parameters
    ----------
    cargo : pathlib.Path
        Fixture: the Cargo entry.
    """
    unit = _unit(cargo, leasing=False)

    assert "ExecStartPre" not in unit, "the check was rendered with leasing off"
    assert "cargo" not in unit, "the unit mentions Cargo with leasing off"
