"""The lease shim stays in place while rustup installs and updates toolchains.

``rustup toolchain install`` and ``rustup update`` look for a newer rustup, and
even with none they put their own ``cargo`` proxy back. With leasing on, the
role therefore turns that automatic self-update off, and the sweep's service
puts the shim back after whatever still relinks, such as ``rustup self
update``. These tests run the production tasks and the installed repair script
against a stand-in rustup that relinks as rustup does.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest
from rust_cleanup_lease_cargo_support import Home, build_home, is_shim, write_executable

_RESTORED = "rust-cleanup: restored the cargo lease shim at "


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


def _converge(home: Home, *, leasing: bool = True) -> int:
    """Run the role, require success and return how many tasks changed."""
    result = home.harness.converge(home.variables(rust_cleanup_lease_cargo=leasing))
    assert result.is_successful(), result
    return result.changed_count


def _leftovers(home: Home) -> list[str]:
    """Return the names beside Cargo that neither rustup nor the role keeps."""
    return sorted(
        {path.name for path in home.cargo.parent.iterdir()} - {"cargo", "rustup"}
    )


@pytest.mark.parametrize(
    "words",
    [("toolchain", "install", "1.84.0"), ("update",)],
    ids=["toolchain-install", "update"],
)
def test_a_toolchain_change_leaves_the_shim_in_place(
    home: Home, words: tuple[str, ...]
) -> None:
    """With leasing on, rustup no longer relinks Cargo after its own work.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    words : tuple[str, ...]
        The rustup command an operator or a build runs.
    """
    _converge(home)

    home.run_rustup(*words)

    assert home.self_update_mode() == "disable", "the setting was not made"
    assert is_shim(home.cargo), "rustup put its proxy back"


def test_leasing_is_stable_once_converged(home: Home) -> None:
    """A second run and a dry run after it change nothing.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)

    assert _converge(home) == 0, "a second run changed something"
    dry = home.harness.check(home.variables())
    assert dry.is_successful(), dry
    assert dry.changed_count == 0, "a dry run reported a change"


def test_a_dry_run_does_not_touch_the_setting(home: Home) -> None:
    """Check mode reports the setting and writes neither it nor its record.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    result = home.harness.check(home.variables())

    assert result.is_successful(), result
    assert result.changed_count > 0, "the pending changes must be reported"
    assert home.self_update_mode() is None, "a dry run changed rustup's setting"
    assert not home.libexec.exists(), "a dry run wrote the role's files"


@pytest.mark.parametrize(
    ("before", "after"),
    [(None, "enable"), ("check-only", "check-only"), ("disable", "disable")],
    ids=["unset", "check-only", "already-disabled"],
)
def test_switching_off_puts_the_previous_setting_back(
    home: Home, before: str | None, after: str
) -> None:
    """The setting returns to what it was before the first leased run.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    before : str or None
        The mode stored before leasing was switched on.
    after : str
        The mode expected once it is off again.
    """
    if before is not None:
        home.run_rustup("set", "auto-self-update", before)
    _converge(home)
    _converge(home)

    _converge(home, leasing=False)

    assert home.self_update_mode() == after, "the previous setting was lost"
    assert _converge(home, leasing=False) == 0, "a second run changed something"


def test_switching_off_keeps_a_setting_the_operator_changed(home: Home) -> None:
    """The role puts back only over its own ``disable``.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)
    home.run_rustup("set", "auto-self-update", "check-only")

    _converge(home, leasing=False)

    assert home.self_update_mode() == "check-only", "the operator's mode was lost"


def test_the_repair_puts_the_shim_back_after_a_self_update(home: Home) -> None:
    """One line says so, rustup is untouched and nothing is left behind.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)
    shim = home.cargo.read_bytes()
    rustup = home.rustup.read_bytes()
    home.run_rustup("self", "update")
    assert not is_shim(home.cargo), "guard: the stand-in did not relink"

    result = home.run_repair()

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"<4>{_RESTORED}{home.cargo}: "), result.stdout
    assert result.stdout.count("\n") == 1, "exactly one line is logged"
    assert home.cargo.read_bytes() == shim, "the shim differs from the role's"
    assert stat.S_IMODE(home.cargo.stat().st_mode) == 0o755, "wrong mode"
    assert home.rustup.read_bytes() == rustup, "rustup was rewritten"
    assert not _leftovers(home), "a staged file was left"
    assert _converge(home) == 0, "a repaired host must need no provisioning"


@pytest.mark.parametrize(
    "entry", ["shim", "foreign-link", "rustup-copy", "dangling-link", "missing"]
)
def test_the_repair_touches_only_rustups_own_proxy(home: Home, entry: str) -> None:
    """Every other entry is left as it is, and nothing is said.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    entry : str
        What stands at the Cargo entry when the sweep starts.
    """
    _converge(home)
    wrapper = home.root / "opt/tool"
    write_executable(wrapper)
    if entry != "shim":
        home.cargo.unlink()
    match entry:
        case "foreign-link":
            home.cargo.symlink_to(wrapper)
        case "rustup-copy":
            home.cargo.write_bytes(home.rustup.read_bytes())
        case "dangling-link":
            home.cargo.symlink_to(home.root / "nowhere")
        case _:
            pass
    before = (home.cargo.lstat().st_ino,) if os.path.lexists(home.cargo) else ()

    result = home.run_repair()

    assert (result.returncode, result.stdout, result.stderr) == (0, "", ""), (
        "the repair spoke or failed"
    )
    after = (home.cargo.lstat().st_ino,) if os.path.lexists(home.cargo) else ()
    assert after == before, "the entry was replaced"


def test_repairs_at_the_same_moment_leave_one_shim(home: Home) -> None:
    """Concurrent repairs end with the shim, one log line and no staged file.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)
    home.run_rustup("self", "update")

    # One shell starts them together, so no handle outlives the test.
    script = (
        'for n in 1 2 3 4 5 6 7 8; do /bin/sh "$1" & pids="$pids $!"; done; '
        'for pid in $pids; do wait "$pid" || exit 1; done'
    )

    result = subprocess.run(
        ["/bin/sh", "-c", script, "repairs", home.repair],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )

    assert (result.returncode, result.stderr) == (0, ""), "a repair failed"
    assert result.stdout.count(_RESTORED) == 1, result.stdout
    assert is_shim(home.cargo), "no shim was left"
    assert not _leftovers(home), "a staged file was left"


def test_an_entry_replaced_while_the_shim_is_staged_is_kept(home: Home) -> None:
    """The identity check is the last act before the rename.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)
    home.run_rustup("self", "update")
    # A `cp` that lets another writer replace the entry once it has staged.
    tools = home.root / "tools"
    write_executable(
        tools / "cp",
        f'#!/bin/sh\n/bin/cp "$@"\nrm -f "{home.cargo}"\n'
        f'printf operator >"{home.cargo}"\n',
    )

    result = home.run_repair(tools)

    assert (result.returncode, result.stdout) == (0, ""), result.stderr
    assert home.cargo.read_text(encoding="utf-8") == "operator", "overwritten"
    assert not _leftovers(home), "a staged file was left"


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes a read-only directory")
def test_a_repair_that_cannot_write_leaves_the_proxy(home: Home) -> None:
    """A failed repair exits non-zero and leaves Cargo working.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)
    home.run_rustup("self", "update")
    directory = home.cargo.parent
    directory.chmod(0o555)

    try:
        result = home.run_repair()
    finally:
        directory.chmod(0o755)

    assert result.returncode != 0, "the failure was hidden"
    assert _RESTORED not in result.stdout, "a failed repair was reported as done"
    assert home.cargo.samefile(home.rustup), "Cargo no longer reaches rustup"


def test_switching_off_removes_the_repair(home: Home) -> None:
    """A repair cannot undo an operator who turned leasing off.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)
    script = home.repair.read_text(encoding="utf-8")

    _converge(home, leasing=False)

    assert not home.repair.exists(), "the repair script was left"
    assert not (home.libexec / "cargo-lease-shim").exists(), "the shim copy was left"
    stale = Path(home.root / "stale-repair")
    stale.write_text(script, encoding="utf-8")
    result = subprocess.run(
        ["/bin/sh", stale], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert home.cargo.readlink() == Path("rustup"), "a stale repair undid the switch"


def test_switching_off_restores_a_shim_the_repair_put_back(home: Home) -> None:
    """After a repair, switching off still restores rustup's own link.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with a stand-in rustup.
    """
    _converge(home)
    home.run_rustup("self", "update")
    home.run_repair()

    _converge(home, leasing=False)

    assert home.cargo.readlink() == Path("rustup"), "rustup's link is not back"
