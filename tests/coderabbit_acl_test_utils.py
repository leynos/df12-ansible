"""POSIX ACL and restricted-``PATH`` helpers for role tests.

The CodeRabbit CLI role's security tests need real POSIX ACLs and a ``PATH``
that hides one tool without breaking Ansible. Keeping both here lets the ACL
suites share them and stay inside the module-size ceiling.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest


def require_acl_tools() -> tuple[str, str]:
    """Return the ACL tool paths, failing in CI when they are unavailable.

    A skipped ACL test proves nothing, so CI must install the `acl` package
    rather than let the suite narrow silently.

    Returns
    -------
    tuple[str, str]
        The ``setfacl`` and ``getfacl`` paths.
    """
    setfacl = shutil.which("setfacl")
    getfacl = shutil.which("getfacl")
    if setfacl is None or getfacl is None:
        message = "POSIX ACL tools are not installed on this host"
        if os.environ.get("CI"):
            pytest.fail(f"{message}; the CI workflow must install the acl package")
        pytest.skip(message)
    return setfacl, getfacl


def _mirror_executables(source: Path, target: Path, hidden: str) -> None:
    """Symlink every executable in *source* into *target* except *hidden*."""
    for entry in os.scandir(source):
        if entry.name == hidden or entry.is_dir():
            continue
        if not os.access(entry.path, os.X_OK):
            continue
        link = target / entry.name
        if not os.path.lexists(link):
            link.symlink_to(Path(entry.path).resolve())


def path_without_a_tool(tmp_path: Path, hidden: str) -> str:
    """Return a PATH that resolves every current tool except *hidden*.

    The role still installs the CLI before it probes, so the restricted PATH
    has to carry the tools the installer and Ansible use. Mirroring the live
    PATH keeps that set complete on any host and leaves only *hidden* out.

    Returns
    -------
    str
        A ``PATH`` value whose directories resolve every current tool except
        *hidden*.
    """
    assert shutil.which(hidden) is not None, (  # ruff: ignore[assert] - test helper precondition
        f"{hidden} must be installed"
    )
    bin_dir = tmp_path / "restricted-bin"
    bin_dir.mkdir()
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if directory and Path(directory).is_dir():
            _mirror_executables(Path(directory), bin_dir, hidden)
    assert not os.path.lexists(bin_dir / hidden), (  # ruff: ignore[assert] - test helper invariant
        f"the restricted PATH must not resolve {hidden}"
    )
    return str(bin_dir)
