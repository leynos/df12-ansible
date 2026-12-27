"""Support for tests that run the rust_cleanup Cargo lease tasks.

``Home`` is a temporary home with a stand-in rustup and launcher, plus a
``RoleHarness`` that runs the production ``lease_cargo.yml`` and shim template
as a fixture role against it, with no container.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs the stand-ins.
from pathlib import Path

import yaml
from role_harness import RoleHarness, RoleHarnessConfig
from rust_cleanup_cargo_shim_support import SHIM_MARKER

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/rust_cleanup"
FIXTURE_FILES = (
    "tasks/lease_cargo.yml",
    "tasks/self_update_read.yml",
    "tasks/self_update_apply.yml",
    "files/read_auto_self_update.py",
    "tasks/shim_repair.yml",
    "templates/cargo-lease-shim.sh.j2",
    "templates/repair-cargo-shim.sh.j2",
    "defaults/main.yml",
    "vars/main.yml",
)
_STAND_IN = "#!/bin/sh\necho stand-in\n"
# The Molecule scenario copies the same file, so both test one behaviour.
_STAND_IN_RUSTUP = ROLE_DIR / "molecule/rocky10/files/stand-in-rustup.sh"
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
        """Default rustup path.

        Returns
        -------
        pathlib.Path
            ``.cargo/bin/rustup`` under the home.
        """
        return self.root / ".cargo/bin/rustup"

    @property
    def cargo(self) -> Path:
        """Default Cargo entry path.

        Returns
        -------
        pathlib.Path
            ``.cargo/bin/cargo`` under the home.
        """
        return self.root / ".cargo/bin/cargo"

    @property
    def launcher(self) -> Path:
        """Default launcher path.

        Returns
        -------
        pathlib.Path
            ``.local/bin/rust-cleanup-lease`` under the home.
        """
        return self.root / ".local/bin/rust-cleanup-lease"

    @property
    def libexec(self) -> Path:
        """Directory the role keeps the lease's own files in.

        Returns
        -------
        pathlib.Path
            ``.local/libexec/rust-cleanup`` under the home.
        """
        return self.root / ".local/libexec/rust-cleanup"

    @property
    def repair(self) -> Path:
        """The script the sweep runs to put the shim back.

        Returns
        -------
        pathlib.Path
            ``repair-cargo-shim`` in the lease directory.
        """
        return self.libexec / "repair-cargo-shim"

    @property
    def settings(self) -> Path:
        """Rustup's settings file.

        Returns
        -------
        pathlib.Path
            ``.rustup/settings.toml`` under the home.
        """
        return self.root / ".rustup/settings.toml"

    def self_update_mode(self) -> str | None:
        """Return the automatic self-update mode rustup has stored.

        Returns
        -------
        str or None
            The stored mode, or None where rustup has stored none.
        """
        if not self.settings.exists():
            return None
        for line in self.settings.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(" = ")
            if key == "auto_self_update":
                return value.strip('"')
        return None

    def run_rustup(self, *words: str, rustup_home: Path | None = None) -> None:
        """Run the stand-in rustup as an operator or a build would.

        Parameters
        ----------
        *words
            The command line after ``rustup``.
        rustup_home : pathlib.Path, optional
            ``RUSTUP_HOME`` for the run; rustup's default where None.
        """
        environment = {
            key: value
            for key, value in os.environ.items()
            if key not in {"CI", "RUSTUP_HOME"}
        }
        # ruff: ignore[subprocess-without-shell-equals-true] - the stand-in, no shell.
        subprocess.run(
            [self.rustup, *words],
            env={
                **environment,
                "HOME": str(self.root),
                **({"RUSTUP_HOME": str(rustup_home)} if rustup_home else {}),
            },
            capture_output=True,
            text=True,
            check=True,
        )

    def run_repair(self, path: Path | None = None) -> subprocess.CompletedProcess[str]:
        """Run the repair script as the sweep's service does.

        Parameters
        ----------
        path : pathlib.Path, optional
            Directory searched for commands before the usual ones.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The finished script; status 127 where the role installed none.
        """
        search = f"{path}:{os.environ['PATH']}" if path else os.environ["PATH"]
        # ruff: ignore[subprocess-without-shell-equals-true] - the role's script.
        return subprocess.run(
            ["/bin/sh", self.repair],
            env={**os.environ, "PATH": search},
            capture_output=True,
            text=True,
            check=False,
        )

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


def write_executable(path: Path, text: str = _STAND_IN) -> None:
    """Write an executable stand-in script."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def build_role(collections: Path) -> None:
    """Copy the production lease files into a disposable collection role."""
    role = collections / "dev_env_rocky_tests/role_harness/roles/lease_fixture"
    for name in FIXTURE_FILES:
        destination = role / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROLE_DIR / name, destination)
    (role / "tasks/main.yml").write_text(
        yaml.safe_dump(_FIXTURE_MAIN), encoding="utf-8"
    )


def build_home(base: Path) -> Home:
    """Return a home with rustup, a launcher and Cargo linked to rustup.

    Parameters
    ----------
    base : pathlib.Path
        Empty directory the home, runner and collection are created under.

    Returns
    -------
    Home
        The prepared home and its harness.
    """
    collections = base / "ansible_collections"
    build_role(collections)
    root = base / "home"
    harness = RoleHarness(
        base / "runner",
        "dev_env_rocky_tests.role_harness.lease_fixture",
        config=RoleHarnessConfig(collections_path=collections, repo_root=base),
    )
    prepared = Home(root=root, harness=harness)
    write_executable(prepared.rustup, _STAND_IN_RUSTUP.read_text(encoding="utf-8"))
    write_executable(prepared.launcher)
    prepared.cargo.symlink_to("rustup")
    return prepared


def is_shim(path: Path) -> bool:
    """Say whether ``path`` is a regular file carrying the shim marker.

    Parameters
    ----------
    path : pathlib.Path
        The Cargo entry to inspect.

    Returns
    -------
    bool
        True for a regular, non-link file whose text holds the marker line.
    """
    return (
        path.is_file()
        and not path.is_symlink()
        and SHIM_MARKER in path.read_text(encoding="utf-8")
    )
