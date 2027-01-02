"""Build disposable release layouts for the admission release tests.

A release here is what uv leaves behind: a tool environment whose console
scripts print the release they belong to, and a receipt written last.
"""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs the fixture's own scripts.
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_layout as layouts,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

REPOSITORY = "https://example.invalid/buildlimits"
SCRIPTS = ("build-limits-rustc", "build-limits-rustdoc", "build-limits-status")
REVS = {"old": "1" * 40, "new": "2" * 40, "newest": "3" * 40}


def wanted(version: str, repository: str = REPOSITORY) -> layouts.Wanted:
    """Return the build called *version*.

    Returns
    -------
    layouts.Wanted
        The build, requiring every fixture script.
    """
    return layouts.Wanted(repository, REVS[version], "3.14", SCRIPTS)


def make_layout(root: Path) -> layouts.Layout:
    """Return an empty layout under *root*.

    Returns
    -------
    layouts.Layout
        The layout; no directory is created yet except the releases one.
    """
    (root / "releases").mkdir(parents=True)
    return layouts.Layout(
        root / "releases", root / "bin", root / "uv-tools/buildlimits"
    )


def write_environment(
    environment: Path, build: layouts.Wanted, scripts: tuple[str, ...] = SCRIPTS
) -> None:
    """Write a complete tool environment for *build*."""
    (environment / "bin").mkdir(parents=True, exist_ok=True)
    for script in scripts:
        path = environment / "bin" / script
        path.write_text(f"#!/bin/sh\necho {build.rev}\n", encoding="utf-8")
        path.chmod(0o755)
    entries = ", ".join(f'{{ name = "{script}" }}' for script in scripts)
    (environment / "uv-receipt.toml").write_text(
        "[tool]\n"
        f'requirements = [{{ git = "{build.repository}?rev={build.rev}" }}]\n'
        f'python = "{build.python}"\n'
        f"entrypoints = [{entries}]\n",
        encoding="utf-8",
    )


def idle(_: Path) -> bool:
    """Report that no process runs from anywhere.

    Returns
    -------
    bool
        Always False.
    """
    return False


def deploy(
    layout: layouts.Layout,
    build: layouts.Wanted,
    scripts: tuple[str, ...] = SCRIPTS,
) -> str:
    """Do what the role does to move to *build*.

    Returns
    -------
    str
        The release that became active.
    """
    name, needs_build = layouts.choose(layout, build, idle)
    if needs_build:
        layouts.discard(layout, name)
        write_environment(layout.tool_dir(name) / "buildlimits", build, scripts)
    layouts.switch(layout, build, name)
    return name


def install_legacy(layout: layouts.Layout, build: layouts.Wanted) -> None:
    """Link an old-style `uv tool install` of *build* into the bin directory."""
    legacy = typ.cast("Path", layout.legacy)
    write_environment(legacy, build)
    layout.bin_dir.mkdir(parents=True, exist_ok=True)
    for script in SCRIPTS:
        (layout.bin_dir / script).symlink_to(legacy / "bin" / script)


def runs(layout: layouts.Layout, script: str) -> str:
    """Run the public link for *script* and return the commit it reports.

    Returns
    -------
    str
        The commit printed by the script.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - a fixture path.
        [layout.bin_dir / script], check=True, capture_output=True, text=True
    ).stdout.strip()
