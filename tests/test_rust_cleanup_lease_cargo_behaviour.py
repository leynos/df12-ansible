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

import dataclasses
import os
import shutil
from pathlib import Path

import pytest
import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from rust_cleanup_cargo_shim_support import SHIM_MARKER

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/rust_cleanup"
FIXTURE_FILES = (
    "tasks/lease_cargo.yml",
    "templates/cargo-lease-shim.sh.j2",
    "defaults/main.yml",
    "vars/main.yml",
)
_STAND_IN = "#!/bin/sh\necho stand-in rustup\n"
_FIXTURE_MAIN = [
    {
        "ansible.builtin.set_fact": {
            "rust_cleanup_install_is_current": "{{ fixture_install_is_current }}"
        }
    },
    {"ansible.builtin.import_tasks": "lease_cargo.yml"},
]


@dataclasses.dataclass(frozen=True, slots=True)
class Home:
    """A temporary home with a stand-in rustup and a role harness.

    Attributes
    ----------
    root : pathlib.Path
        The home directory the role runs against.
    harness : RoleHarness
        Harness that runs the fixture role.
    """

    root: Path
    harness: RoleHarness

    @property
    def rustup(self) -> Path:
        """Default rustup path."""
        return self.root / ".cargo/bin/rustup"

    @property
    def cargo(self) -> Path:
        """Default Cargo entry path."""
        return self.root / ".cargo/bin/cargo"

    @property
    def launcher(self) -> Path:
        """Default launcher path."""
        return self.root / ".local/bin/rust-cleanup-lease"

    def variables(self, **overrides: object) -> dict[str, object]:
        """Return the role variables for one run.

        Parameters
        ----------
        **overrides
            Variables that replace the defaults used by these tests.

        Returns
        -------
        dict[str, object]
            Home, switch and install state, plus any overrides.
        """
        return {
            "rust_cleanup_home": str(self.root),
            "rust_cleanup_lease_cargo": True,
            "fixture_install_is_current": True,
            **overrides,
        }


def _write_executable(path: Path, text: str = _STAND_IN) -> None:
    """Write an executable stand-in script."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def _build_role(collections: Path) -> None:
    """Copy the production lease files into a disposable collection role."""
    role = collections / "dev_env_rocky_tests/role_harness/roles/lease_fixture"
    for name in FIXTURE_FILES:
        destination = role / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROLE_DIR / name, destination)
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump(_FIXTURE_MAIN), encoding="utf-8"
    )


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
    collections = tmp_path / "ansible_collections"
    _build_role(collections)
    root = tmp_path / "home"
    harness = RoleHarness(
        tmp_path / "runner",
        "dev_env_rocky_tests.role_harness.lease_fixture",
        config=RoleHarnessConfig(collections_path=collections, repo_root=tmp_path),
    )
    prepared = Home(root=root, harness=harness)
    _write_executable(prepared.rustup)
    _write_executable(prepared.launcher)
    prepared.cargo.symlink_to("rustup")
    return prepared


def _is_shim(path: Path) -> bool:
    """Say whether ``path`` is a regular file carrying the shim marker."""
    return (
        path.is_file()
        and not path.is_symlink()
        and SHIM_MARKER in path.read_text(encoding="utf-8")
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
    assert _is_shim(home.cargo), "enabling must install the shim"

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
    _write_executable(custom)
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
    _write_executable(wrapper)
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
    assert not _is_shim(home.cargo), "the copy must be untouched"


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
    assert _is_shim(home.cargo), "the shim must replace the hard link"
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
    assert _is_shim(home.cargo), "the shim must replace the proxy link"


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
    assert _is_shim(home.cargo), "the shim must be in place"
    assert os.access(home.cargo, os.X_OK), "the shim must be executable"
