"""Run the rust_cleanup role's Cargo lease tasks against a temporary home.

The structural tests in ``test_rust_cleanup_lease_cargo_role.py`` pin what the
task file says. These tests run the production ``lease_cargo.yml`` and shim
template through ``RoleHarness`` and read back what the tasks did to the files:
which Cargo entries the role will replace, what it puts back when leasing is
switched off, and how a dry run treats a launcher the pinned install has not
provided yet. The role runs as the invoking user against a home under
``tmp_path``, so no container is needed.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from rust_cleanup_lease_cargo_support import Home, build_home, is_shim, write_executable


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


def test_leasing_switched_off_leaves_a_fresh_host_untouched(home: Home) -> None:
    """With the switch off, rustup's link stays and nothing is reported.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    before = home.cargo.lstat()

    result = home.harness.converge(home.variables(rust_cleanup_lease_cargo=False))

    assert result.is_successful(), result
    assert result.changed_count == 0, "a host that never leased must not change"
    assert home.cargo.readlink() == Path("rustup"), "the link must be the same"
    assert home.cargo.lstat().st_ino == before.st_ino, "the link was rewritten"
    assert not is_shim(home.cargo), "no shim may be written"
    assert not (home.root / ".local/libexec/rust-cleanup/rustup-proxy").exists(), (
        "no private proxy link is needed without the shim"
    )


def test_a_dry_run_reports_the_restore_and_keeps_the_shim(home: Home) -> None:
    """Check mode says the proxy would come back and leaves the shim in place.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    enabled = home.harness.converge(home.variables())
    assert enabled.is_successful(), enabled
    shim = home.cargo.read_bytes()

    result = home.harness.check(home.variables(rust_cleanup_lease_cargo=False))

    assert result.is_successful(), result
    # Six reports: disarming and removing the repair, rustup's self-update mode
    # and its record, the restore, and the private proxy directory.
    assert result.changed_count == 6, "the restore must be reported"
    assert is_shim(home.cargo), "a dry run must leave the shim in place"
    assert home.cargo.read_bytes() == shim, "a dry run must not rewrite it"
    assert not home.cargo.with_name("cargo.restore").is_symlink(), (
        "a dry run must not stage the restore"
    )


def test_switching_off_restores_the_default_relative_link(home: Home) -> None:
    """The default layout gets back the relative link rustup itself makes.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    enabled = home.harness.converge(home.variables())
    assert enabled.is_successful(), enabled
    assert is_shim(home.cargo), "enabling must install the shim"

    result = home.harness.converge(home.variables(rust_cleanup_lease_cargo=False))

    assert result.is_successful(), result
    assert home.cargo.is_symlink(), "the proxy must come back as a link"
    assert home.cargo.readlink() == Path("rustup"), "the default link stays relative"


def test_switching_off_restores_a_link_to_the_configured_rustup(
    home: Home,
) -> None:
    """A rustup outside the Cargo directory is where the restored link points.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    custom = home.root / "opt/rust/bin/rustup"
    write_executable(custom)
    cargo = home.root / "bin/cargo"
    cargo.parent.mkdir(parents=True)
    cargo.symlink_to(custom)
    layout = {
        "rust_cleanup_rustup": str(custom),
        "rust_cleanup_cargo_shim_path": str(cargo),
    }
    enabled = home.harness.converge(home.variables(**layout))
    assert enabled.is_successful(), enabled

    result = home.harness.converge(
        home.variables(rust_cleanup_lease_cargo=False, **layout)
    )

    assert result.is_successful(), result
    assert cargo.readlink() == custom, (
        "the restored link must name the configured rustup, not a sibling"
    )
    assert cargo.resolve() == custom.resolve(), "Cargo must reach rustup again"


def test_a_link_to_another_program_named_rustup_is_not_replaced(
    home: Home,
) -> None:
    """Only the configured rustup counts as the proxy, whatever the basename.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    wrapper = home.root / "opt/custom/rustup"
    write_executable(wrapper)
    home.cargo.unlink()
    home.cargo.symlink_to(wrapper)

    result = home.harness.converge(home.variables())

    assert not result.is_successful(), "an operator's wrapper must be refused"
    assert home.cargo.readlink() == wrapper, "the entry must be untouched"


def test_a_copy_of_rustup_is_not_replaced(home: Home) -> None:
    """A regular file that is not the same file as rustup is left alone.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    home.cargo.unlink()
    shutil.copy(home.rustup, home.cargo)

    result = home.harness.converge(home.variables())

    assert not result.is_successful(), "a copy is not the proxy"
    assert not is_shim(home.cargo), "the copy must be untouched"


def test_a_hard_link_of_rustup_is_replaced_without_rewriting_rustup(
    home: Home,
) -> None:
    """The proxy as a hard link is replaced by name; rustup stays as it was.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    home.cargo.unlink()
    os.link(home.rustup, home.cargo)
    before = home.rustup.read_text(encoding="utf-8")

    result = home.harness.converge(home.variables())

    assert result.is_successful(), result
    assert is_shim(home.cargo), "the shim must replace the hard link"
    assert home.rustup.read_text(encoding="utf-8") == before, "rustup is unchanged"
    assert home.rustup.stat().st_nlink == 1, "the link count must drop back to one"


def test_a_link_to_rustup_by_another_path_is_accepted(home: Home) -> None:
    """A link that resolves to the configured rustup is the proxy.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    alias = home.root / "alias/rustup-link"
    alias.parent.mkdir(parents=True)
    alias.symlink_to(home.rustup)
    home.cargo.unlink()
    home.cargo.symlink_to(alias)

    result = home.harness.converge(home.variables())

    assert result.is_successful(), result
    assert is_shim(home.cargo), "the shim must replace the proxy link"


def test_a_dry_run_before_the_first_install_does_not_demand_the_launcher(
    home: Home,
) -> None:
    """Check mode skips the launcher requirement while the install is pending.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    home.launcher.unlink()

    result = home.harness.check(home.variables(fixture_install_is_current=False))

    assert result.is_successful(), result


def test_a_dry_run_stays_strict_when_the_install_is_current(home: Home) -> None:
    """A launcher that should exist but does not still stops a dry run.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    home.launcher.unlink()

    result = home.harness.check(home.variables())

    assert not result.is_successful(), "a missing launcher must fail the check"


def test_a_real_run_without_the_launcher_fails_before_changing_anything(
    home: Home,
) -> None:
    """The requirement is strict outside check mode.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    home.launcher.unlink()

    result = home.harness.converge(home.variables(fixture_install_is_current=False))

    assert not result.is_successful(), "a real run needs the launcher"
    assert home.cargo.readlink() == Path("rustup"), "nothing may change first"


def test_the_fixture_runs_as_the_invoking_user(home: Home) -> None:
    """Guard: the fixture really exercises the role, not a no-op.

    Parameters
    ----------
    home : Home
        Fixture: a temporary home with rustup, a launcher and Cargo linked to
        rustup, plus the harness that runs the role against it.
    """
    result = home.harness.converge(home.variables())

    assert result.is_successful(), result
    assert is_shim(home.cargo), "the shim must be in place"
    assert os.access(home.cargo, os.X_OK), "the shim must be executable"
