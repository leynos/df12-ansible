"""One marker names the shim, and reading rustup's mode writes nothing.

The role's own check and the service unit's warning must recognize the shim by
the same variable. Reading the self-update mode, in check mode or in a run with
nothing to change, must leave rustup's home and the role's record untouched.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from rust_cleanup_lease_cargo_support import Home, build_home
from rust_cleanup_role_support import render_template
from rust_cleanup_systemd_support import command_argvs

_OTHER_MARKER = "# another marker: only the variable carries it"


@pytest.fixture
def home(tmp_path: Path) -> Home:
    """Return a home with rustup, a launcher and Cargo linked to rustup.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory supplied by pytest.

    Returns
    -------
    Home
        The prepared home and its harness.
    """
    return build_home(tmp_path)


def test_the_role_knows_its_shim_by_the_marker_variable(home: Home) -> None:
    """With another marker the role still recognizes the shim it wrote.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    variables = home.variables(rust_cleanup_cargo_shim_marker=_OTHER_MARKER)
    first = home.harness.converge(variables)
    assert first.is_successful(), first

    second = home.harness.converge(variables)

    assert second.is_successful(), "the role's check does not use the variable"
    assert second.changed_count == 0, "a second run changed something"


def test_the_service_warns_by_the_marker_variable(tmp_path: Path) -> None:
    """The unit's check looks for whatever the variable holds.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Per-test directory.
    """
    cargo = str(tmp_path / "cargo")
    unit = render_template(
        "rust-cleanup.service.j2",
        rust_cleanup_entrypoint=str(tmp_path / "rust-cleanup"),
        rust_cleanup_manage_scan_roots=False,
        rust_cleanup_lease_cargo=True,
        rust_cleanup_cargo_shim_path=cargo,
        rust_cleanup_cargo_shim_marker=_OTHER_MARKER,
        rust_cleanup_shim_repair=str(tmp_path / "repair-cargo-shim"),
    )

    check = command_argvs(unit, "ExecStartPre")[-1]

    assert check[3:] == ["check", _OTHER_MARKER, cargo], (
        f"the service's check does not use the variable: {check!r}"
    )


def _snapshot(home: Home) -> dict[str, tuple[int, bytes]]:
    """Return mtime and content of rustup's home and the role's record."""
    rustup_home = home.settings.parent
    record = home.libexec / "auto-self-update.before"
    paths = [rustup_home, *sorted(rustup_home.rglob("*"))]
    paths += [record] if record.exists() else []
    return {
        str(path): (
            path.stat().st_mtime_ns,
            path.read_bytes() if path.is_file() else b"",
        )
        for path in paths
    }


@pytest.mark.parametrize(
    ("converged", "check"),
    [(False, True), (True, True), (True, False)],
    ids=["check-before-leasing", "check-when-converged", "run-with-nothing-to-change"],
)
def test_reading_the_mode_writes_nothing(
    home: Home, converged: bool, check: bool
) -> None:
    """Settings, record and rustup's home keep their bytes and mtimes.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    converged : bool
        Whether leasing is already in place.
    check : bool
        Whether the observed run is a check-mode run.
    """
    home.run_rustup("set", "auto-self-update", "check-only")
    if converged:
        first = home.harness.converge(home.variables())
        assert first.is_successful(), first
    before = _snapshot(home)

    run = home.harness.check if check else home.harness.converge
    result = run(home.variables())

    assert result.is_successful(), result
    assert _snapshot(home) == before, "something was written"
