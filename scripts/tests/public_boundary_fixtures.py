"""Shared builders for the public-boundary guard's tests.

Every identifier here is synthetic. The guard's own sources and tests are
public-bound, so they must not name a real private identifier; the ``ZQX-``
prefix cannot occur in ordinary prose, which keeps clean text clean.
"""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import] - drives test repositories.
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

DENYLIST: typ.Final = """\
# A comment before any class is ignored.
# class: alpha
ZQX-ALPHA-[0-9]+
# class: beta
ZQX-BETA
"""
ALPHA: typ.Final = "ZQX-ALPHA-7"
BETA: typ.Final = "ZQX-BETA"
MANIFEST: typ.Final = "# public-bound\npub/**\nroot-public.txt\n"
PRIVATE_PATHS: typ.Final = "# private\npriv/**\nsite/\n"
SPLIT_PENDING: typ.Final = "# split later\npend/**\n"
EMPTY_ALLOWLIST: typ.Final = ""
CONTROL_FILES: typ.Final = {
    "site/public-manifest.txt": MANIFEST,
    "site/private-paths.txt": PRIVATE_PATHS,
    "site/split-pending.txt": SPLIT_PENDING,
    "site/private-denylist.txt": DENYLIST,
    "site/public-boundary-allow.toml": EMPTY_ALLOWLIST,
}


def run_git(repository: Path, *arguments: str) -> None:
    """Run one Git command in *repository*, failing the test on error."""
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell.
        ["git", *arguments],  # ruff: ignore[start-process-with-partial-path] - ambient git.
        check=True,
        capture_output=True,
        cwd=repository,
    )


def make_repository(
    root: Path, files: cabc.Mapping[str, str | bytes], *, with_control: bool = True
) -> Path:
    """Create a Git repository under *root* tracking *files* and the controls.

    Returns
    -------
    Path
        *root*, for chaining.
    """
    root.mkdir(parents=True, exist_ok=True)
    run_git(root, "init", "-q")
    everything: dict[str, str | bytes] = {}
    if with_control:
        everything.update(CONTROL_FILES)
    everything.update(files)
    for relative, content in everything.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    run_git(root, "add", "-A")
    return root


def control_arguments(root: Path) -> list[str]:
    """List the guard's file-selection arguments for a repository built here.

    Returns
    -------
    list[str]
        Flags pointing every control file at its copy under *root*.
    """
    return [
        "--repository",
        str(root),
        "--manifest",
        str(root / "site/public-manifest.txt"),
        "--private-paths",
        str(root / "site/private-paths.txt"),
        "--split-pending",
        str(root / "site/split-pending.txt"),
        "--patterns",
        str(root / "site/private-denylist.txt"),
        "--allowlist",
        str(root / "site/public-boundary-allow.toml"),
    ]
