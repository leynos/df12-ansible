# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Describe the releases on a host and say which of them can run.

A release is one commit built for one Python version, in its own directory.
The public links in the user's `bin` directory go through one `current` link.
This module only reads; `release_layout` decides and changes.
"""

from __future__ import annotations

import dataclasses as dc
import os
import re
import tomllib
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PACKAGE = "buildlimits"
CURRENT = "current"
PREVIOUS = "previous"
# Only directories with these names are ever removed by this module.
RELEASE_NAME = re.compile(r"^[0-9a-f]{40}-py\d+\.\d+(\.\d+)?(\+\d+)?$")


@dc.dataclass(frozen=True, slots=True)
class Wanted:
    """The build the role asks for.

    Attributes
    ----------
    repository : str
        The Git repository URL.
    rev : str
        The full commit.
    python : str
        The Python version of the tool environment.
    required : tuple[str, ...]
        Console scripts the role cannot do without.
    """

    repository: str
    rev: str
    python: str
    required: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        """The release directory name: the same commit on another Python differs.

        Returns
        -------
        str
            Commit and Python version.
        """
        return f"{self.rev}-py{self.python}"


@dc.dataclass(frozen=True, slots=True)
class Layout:
    """Where the releases, the public links and the older install live.

    Attributes
    ----------
    releases : Path
        The directory holding one directory per release.
    bin_dir : Path
        The directory of public links.
    legacy : Path | None
        The tool environment an earlier role made with `uv tool install`.
    """

    releases: Path
    bin_dir: Path
    legacy: Path | None = None

    def tool_dir(self, name: str) -> Path:
        """Return the uv tool directory of the release called *name*.

        Returns
        -------
        Path
            The release's `UV_TOOL_DIR`.
        """
        return self.releases / name / "tools"

    def scripts_dir(self, name: str) -> Path:
        """Return the console script directory of the release called *name*.

        Returns
        -------
        Path
            The environment's `bin` directory.
        """
        return self.tool_dir(name) / PACKAGE / "bin"

    def link_target(self, script: str) -> Path:
        """Return what the public link for *script* points at.

        Returns
        -------
        Path
            A path through `current`.
        """
        return self.releases / CURRENT / "tools" / PACKAGE / "bin" / script

    def pointed_release(self, pointer: str) -> str | None:
        """Return the release the `current` or `previous` link names.

        Returns
        -------
        str | None
            The directory name, or None without the link.
        """
        try:
            return (self.releases / pointer).readlink().name
        except FileNotFoundError:
            return None

    def release_of(self, path: Path) -> str | None:
        """Return the release that *path* resolves into, if any.

        Returns
        -------
        str | None
            The directory name.
        """
        resolved = Path(os.path.realpath(path))
        root = Path(os.path.realpath(self.releases))
        if not resolved.is_relative_to(root):
            return None
        return resolved.relative_to(root).parts[0]

    def is_legacy(self, path: Path) -> bool:
        """Report whether *path* resolves into the older tool environment.

        Returns
        -------
        bool
            True when it does.
        """
        if self.legacy is None:
            return False
        resolved = Path(os.path.realpath(path))
        return resolved.is_relative_to(os.path.realpath(self.legacy))

    def public_links(self) -> dict[str, Path]:
        """Return the links in the bin directory that this layout owns.

        Returns
        -------
        dict[str, Path]
            Each script name and its link.
        """
        if not self.bin_dir.is_dir():
            return {}
        return {
            link.name: link
            for link in sorted(self.bin_dir.iterdir())
            if link.is_symlink()
            and (self.release_of(link) is not None or self.is_legacy(link))
        }

    def led_into(self) -> set[str]:
        """Return the releases that `current` or a public link leads into.

        Returns
        -------
        set[str]
            Their directory names.
        """
        paths = [*self.public_links().values(), self.releases / CURRENT]
        return {
            name
            for path in paths
            if path.is_symlink() and (name := self.release_of(path)) is not None
        }


def read_receipt(environment: Path) -> dict[str, typ.Any] | None:
    """Return the `[tool]` table of a tool environment's uv receipt.

    A missing receipt means no install completed. Any other read error is
    raised, because it is not evidence about the install.

    Returns
    -------
    dict[str, Any] | None
        The table, or None when there is no complete receipt.
    """
    try:
        text = (environment / "uv-receipt.toml").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        return tomllib.loads(text).get("tool")
    except tomllib.TOMLDecodeError:
        return None


def receipt(layout: Layout, name: str) -> dict[str, typ.Any] | None:
    """Return the receipt table of the release called *name*.

    Returns
    -------
    dict[str, Any] | None
        As `read_receipt`.
    """
    return read_receipt(layout.tool_dir(name) / PACKAGE)


def scripts(layout: Layout, name: str) -> tuple[str, ...]:
    """Return the console scripts a release provides, from its receipt.

    Returns
    -------
    tuple[str, ...]
        Their names.
    """
    entries = (receipt(layout, name) or {}).get("entrypoints", [])
    return tuple(entry["name"] for entry in entries)


def damage(layout: Layout, name: str, required: cabc.Iterable[str] = ()) -> str | None:
    """Say why a release cannot run, or return None when it can.

    Returns
    -------
    str | None
        The first fault found.
    """
    if receipt(layout, name) is None:
        return "it has no complete uv receipt"
    folder = layout.scripts_dir(name)
    for script in sorted({*scripts(layout, name), *required}):
        path = folder / script
        if not (path.is_file() and os.access(path, os.X_OK)):
            return f"{script} is missing or not executable"
    interpreter = folder / "python"
    if interpreter.is_symlink() and not interpreter.exists():
        return "its interpreter is gone"
    return None


def names_build(tool: dict[str, typ.Any] | None, wanted: Wanted) -> bool:
    """Report whether a receipt table names the wanted build.

    Returns
    -------
    bool
        True when repository, commit and Python all agree.
    """
    tool = tool or {}
    sources = [item.get("git") for item in tool.get("requirements", [])]
    return f"{wanted.repository}?rev={wanted.rev}" in sources and (
        tool.get("python") == wanted.python
    )


def usable(layout: Layout, name: str, wanted: Wanted) -> bool:
    """Report whether a release is intact and is the wanted build.

    Returns
    -------
    bool
        True when the release can be switched to without building.
    """
    return damage(layout, name, wanted.required) is None and names_build(
        receipt(layout, name), wanted
    )
