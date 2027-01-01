# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Keep each build of the package in its own directory and switch between them.

A release is one commit built for one Python version. It is installed beside
the others and never changed while anything leads into it. The public links in
the user's `bin` directory go through one `current` link, so moving to another
release is a single rename: a process that starts before the rename runs the
old release, one that starts after it runs the new one, and neither finds a
file missing.

Which release is active is decided by where the links lead. A release that
merely exists, such as one kept after a rollback, is not active.
"""

from __future__ import annotations

import shutil
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.release_state import (
    CURRENT,
    PREVIOUS,
    RELEASE_NAME,
    Layout,
    Wanted,
    damage,
    names_build,
    read_receipt,
    receipt,
    scripts,
    usable,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


class ReleaseError(Exception):
    """The release cannot be switched to as it stands."""


def active_release(layout: Layout) -> str | None:
    """Return the one release every public link leads into, if there is one.

    Returns
    -------
    str | None
        None when there are no links or they lead to more than one install.
    """
    found = {layout.release_of(link) for link in layout.public_links().values()}
    return found.pop() if len(found) == 1 else None


def _runs_legacy(layout: Layout) -> bool:
    """Report whether every public link runs the older tool environment.

    Returns
    -------
    bool
        True when there are links and all of them lead into it.
    """
    links = layout.public_links().values()
    return bool(links) and all(map(layout.is_legacy, links))


def active_matches(layout: Layout, wanted: Wanted) -> bool:
    """Report whether the install that the links run is the wanted build.

    The recording opt-in depends on this: a release that is merely present,
    such as a newer one left behind by a rollback, says nothing about what the
    supervisor will run.

    Returns
    -------
    bool
        True when the one active release, or the older tool environment that
        every link still runs, names the wanted build.
    """
    if _runs_legacy(layout):
        return names_build(read_receipt(typ.cast("Path", layout.legacy)), wanted)
    name = active_release(layout)
    return name is not None and names_build(receipt(layout, name), wanted)


def is_current(layout: Layout, wanted: Wanted) -> bool:
    """Report whether the wanted build is active with every link in place.

    Returns
    -------
    bool
        True when nothing needs to change.
    """
    name = layout.pointed_release(CURRENT)
    if name is None or name != active_release(layout):
        return False
    if not usable(layout, name, wanted):
        return False
    links = {script: link.readlink() for script, link in layout.public_links().items()}
    names = {*scripts(layout, name), *wanted.required}
    return links == {script: layout.link_target(script) for script in names}


def choose(
    layout: Layout, wanted: Wanted, in_use: cabc.Callable[[Path], bool]
) -> tuple[str, bool]:
    """Choose the release directory to switch to and whether to build it.

    An intact matching release is used as it is. Otherwise the first name that
    is free, or that nothing leads into or runs from, is built afresh: a
    release in use is never rebuilt in place.

    Returns
    -------
    tuple[str, bool]
        The directory name and whether it needs building.
    """
    led_into = layout.led_into()
    suffix = 0
    free = None
    while True:
        name = f"{wanted.key}+{suffix}" if suffix else wanted.key
        if not (layout.releases / name).exists():
            return free or name, True
        if usable(layout, name, wanted):
            return name, False
        if free is None and not (name in led_into or in_use(layout.releases / name)):
            free = name
        suffix += 1


def remove(path: Path) -> None:
    """Remove one install directory, without following links out of it."""
    shutil.rmtree(path)


def discard(layout: Layout, name: str) -> bool:
    """Remove a release directory ahead of building it again.

    Returns
    -------
    bool
        True when there was something to remove.
    """
    path = layout.releases / name
    if not path.exists():
        return False
    shutil.rmtree(path)
    return True


def point(link: Path, target: str | Path) -> None:
    """Make *link* a symlink to *target* in one rename."""
    staged = link.with_name(f".{link.name}.switching")
    staged.unlink(missing_ok=True)
    staged.symlink_to(target)
    staged.replace(link)


def switch(layout: Layout, wanted: Wanted, name: str) -> None:
    """Make the release called *name* the active one.

    `previous` is recorded first, then `current` moves, then any public link
    that does not yet go through `current` is replaced. Every step is one
    rename, so an interruption leaves each link running a whole release.

    Raises
    ------
    ReleaseError
        If the release is not intact and matching.
    """
    if not usable(layout, name, wanted):
        fault = damage(layout, name, wanted.required) or "it is another build"
        msg = f"cannot switch to {name}: {fault}"
        raise ReleaseError(msg)
    old = layout.pointed_release(CURRENT)
    if old not in {None, name} and damage(layout, old) is None:
        point(layout.releases / PREVIOUS, old)
    point(layout.releases / CURRENT, name)
    layout.bin_dir.mkdir(parents=True, exist_ok=True)
    names = {*scripts(layout, name), *wanted.required}
    for script in sorted(names):
        link = layout.bin_dir / script
        target = layout.link_target(script)
        if not link.is_symlink() or link.readlink() != target:
            point(link, target)
    # A script the new release does not provide would be left dangling.
    for script, link in layout.public_links().items():
        if script not in names:
            link.unlink()


def retirable(layout: Layout, in_use: cabc.Callable[[Path], bool]) -> list[Path]:
    """List the installs that can be removed.

    The current and previous releases stay, as does anything a public link
    leads into or a process runs from. Nothing is listed until a switch has
    happened.

    Returns
    -------
    list[Path]
        Directories safe to remove.
    """
    if layout.pointed_release(CURRENT) is None:
        return []
    keep = layout.led_into() | {layout.pointed_release(PREVIOUS)}
    found = [
        path
        for path in sorted(layout.releases.iterdir())
        if _is_unused_release(path, keep, in_use)
    ]
    legacy = layout.legacy
    if legacy is not None and _is_unused_legacy(layout, legacy, in_use):
        found.append(legacy)
    return found


def _is_unused_release(
    path: Path, keep: set[str | None], in_use: cabc.Callable[[Path], bool]
) -> bool:
    """Report whether *path* is a release of ours that nothing holds on to.

    Returns
    -------
    bool
        True when it may be removed.
    """
    if path.is_symlink() or not RELEASE_NAME.match(path.name):
        return False
    return path.name not in keep and not in_use(path)


def _is_unused_legacy(
    layout: Layout, legacy: Path, in_use: cabc.Callable[[Path], bool]
) -> bool:
    """Report whether the older environment exists and nothing uses it.

    Returns
    -------
    bool
        True when it may be removed.
    """
    if not legacy.is_dir():
        return False
    links = layout.public_links().values()
    return not (any(map(layout.is_legacy, links)) or in_use(legacy))
