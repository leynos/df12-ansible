"""The managed ``tsc`` command must run the compiler Bun installed.

The role once linked ``~/.local/bin/tsc`` to ``~/.local/bin/tsgo``, which
nothing creates: Bun publishes ``tsgo`` in its own global bin directory. These
tests run the whole role, with the real ``bun_global`` module and the Molecule
scenario's fake Bun, so no package is downloaded, and then execute ``tsc``.
"""

from __future__ import annotations

import shutil
import subprocess
import typing as typ

import pytest
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path

_COLLECTIONS: typ.Final = REPO_ROOT / "ansible/ansible_collections"
_FAKE_BUN: typ.Final = (
    _COLLECTIONS
    / "df12/workstation/roles/node_packages/molecule/rocky10/files/fake-bun.py"
)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return a home with the pinned Bun runtime and no ``~/.local/bin``.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.

    Returns
    -------
    Path
        The home directory the role is pointed at.
    """
    path = tmp_path / "owner"
    bun = path / ".bun/bin/bun"
    bun.parent.mkdir(parents=True)
    shutil.copyfile(_FAKE_BUN, bun)
    bun.chmod(0o755)
    return path


def _harness(
    tmp_path: Path, home: Path, extra_env: dict[str, str] | None = None
) -> RoleHarness:
    """Return a harness for the production role, run as the owner of *home*."""
    return RoleHarness(
        tmp_path / "runner",
        "df12.workstation.node_packages",
        config=RoleHarnessConfig(
            collections_path=_COLLECTIONS,
            # bun_global places packages under the process's own home.
            extra_envvars={
                "ANSIBLE_JINJA2_NATIVE": "True",
                "HOME": str(home),
                **(extra_env or {}),
            },
        ),
    )


def _variables(home: Path) -> dict[str, object]:
    """Return the facts and switches for one run of the role."""
    return {
        "ansible_env": {"HOME": str(home)},
        "ansible_architecture": "x86_64",
        "node_packages_install_lody": False,
    }


def _tsc_version(home: Path) -> str:
    """Run the managed ``tsc --version`` and return what it printed."""
    completed = subprocess.run(
        [str(home / ".local/bin/tsc"), "--version"],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


@pytest.mark.parametrize("dangling", [False, True], ids=("absent", "dangling"))
def test_tsc_runs_the_installed_compiler(
    tmp_path: Path, home: Path, *, dangling: bool
) -> None:
    """``tsc --version`` works without a ``~/.local/bin/tsgo``, and stays put.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    dangling : bool
        Start from the broken link that earlier releases left behind.
    """
    if dangling:
        local_bin = home / ".local/bin"
        local_bin.mkdir(parents=True)
        (local_bin / "tsc").symlink_to(local_bin / "tsgo")

    _harness(tmp_path, home).idempotence(_variables(home))

    assert not (home / ".local/bin/tsgo").exists(), "nothing should create it"
    version = _tsc_version(home)
    assert version == "Version 7.0.0-fake", version


def test_an_inherited_bun_bin_directory_does_not_move_the_commands(
    tmp_path: Path, home: Path
) -> None:
    """``BUN_INSTALL_BIN`` in the environment leaves the managed links working.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    elsewhere = tmp_path / "bun-bin"

    _harness(tmp_path, home, {"BUN_INSTALL_BIN": str(elsewhere)}).idempotence(
        _variables(home)
    )

    assert not elsewhere.exists(), "commands belong in ~/.bun/bin"
    version = _tsc_version(home)
    assert version == "Version 7.0.0-fake", version


def test_check_mode_previews_the_repaired_link_without_writing_it(
    tmp_path: Path, home: Path
) -> None:
    """Check mode reports the change and leaves the old link in place.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role reads.
    """
    harness = _harness(tmp_path, home)
    harness.idempotence(_variables(home))
    tsc = home / ".local/bin/tsc"
    old_target = home / ".local/bin/tsgo"
    tsc.unlink()
    tsc.symlink_to(old_target)

    result = harness.check(_variables(home))

    assert result.is_successful(), result
    assert result.changed_count == 1, result
    assert tsc.readlink() == old_target, "check mode must not write"
