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

import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - starts a release's own command.
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.release_state import (
    CURRENT,
    PACKAGE,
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


# uv writes `#!<interpreter>` only while that line, with its newline, is this
# long at most and holds no space: `format_shebang` in
# crates/uv-install-wheel/src/wheel.rs of uv 0.11.21. Otherwise the script is a
# `/bin/sh` wrapper, and every compile starts a shell first.
SHEBANG_LIMIT = 127
# A command that imports the package and exits without asking the supervisor.
PROBE = ("build-limits-status", "--help")


KEEP_LEGACY = "keep-legacy"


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


def active_matches(layout: Layout, wanted: Wanted) -> bool:
    """Report whether the install that the links run is the wanted build.

    The recording opt-in depends on this: a release that is merely present,
    such as a newer one left behind by a rollback, says nothing about what the
    supervisor will run. The install may be a release, the legacy environment,
    or one in a releases directory configured earlier.

    Returns
    -------
    bool
        True when every link runs one environment whose receipt names the build.
    """
    found = layout.environments(wanted.required)
    environment = found.pop() if len(found) == 1 else None
    return environment is not None and names_build(read_receipt(environment), wanted)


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
    # `previous` is the way back, so its directory is as taken as a linked one.
    held = layout.led_into() | {layout.pointed_release(PREVIOUS)}
    suffix = 0
    free = None
    while True:
        name = f"{wanted.key}+{suffix}" if suffix else wanted.key
        if not (layout.releases / name).exists():
            return free or name, True
        if usable(layout, name, wanted):
            return name, False
        if free is None and not (name in held or in_use(layout.releases / name)):
            free = name
        suffix += 1


def remove(path: Path) -> None:
    """Remove one install directory, without following links out of it.

    The receipt goes first. A removal stopped part way through the tree then
    leaves something that is visibly incomplete, never a release that looks
    whole and cannot import its package. A link is removed as a link, and no
    receipt is reached through one.
    """
    if path.is_symlink():
        path.unlink()
        return
    for environment in (path / "tools" / PACKAGE, path):
        inside = path.resolve() / environment.relative_to(path)
        if environment.resolve() == inside:
            (environment / "uv-receipt.toml").unlink(missing_ok=True)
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
    remove(path)
    return True


def point(link: Path, target: str | Path) -> None:
    """Make *link* a symlink to *target* in one rename."""
    staged = link.with_name(f".{link.name}.switching")
    staged.unlink(missing_ok=True)
    staged.symlink_to(target)
    staged.replace(link)


def _leave_legacy_as_one(layout: Layout) -> None:
    """Take every command off the legacy environment without changing build.

    With the old commit kept as `previous`, the links first go through
    `current` to that release. The move to the new one is then the usual single
    rename, and no stop part way leaves commands on different builds. A run
    stopped among these links leaves `current` at the kept release, so the next
    one finishes them before `current` moves again.
    """
    kept = layout.pointed_release(PREVIOUS)
    if kept is None or layout.pointed_release(CURRENT) not in {None, kept}:
        return
    links = layout.public_links()
    if not any(map(layout.is_legacy, links.values())) or damage(layout, kept):
        return
    point(layout.releases / CURRENT, kept)
    for script in sorted(set(scripts(layout, kept)) & set(links)):
        point(links[script], layout.link_target(script))


def _script_names(layout: Layout, wanted: Wanted, name: str) -> set[str]:
    """Return the scripts to link, each a plain file name.

    A link is only ever made inside the bin directory.

    Returns
    -------
    set[str]
        The release's scripts and the required ones.

    Raises
    ------
    ReleaseError
        If a name would lead somewhere else.
    """
    names = {*scripts(layout, name), *wanted.required}
    if paths := sorted(n for n in names if n in {"", ".", ".."} or "/" in n):
        msg = f"cannot switch to {name}: not script names: {paths}"
        raise ReleaseError(msg)
    return names


def switch(layout: Layout, wanted: Wanted, name: str) -> None:
    """Make the release called *name* the active one.

    `previous` is recorded first, then `current` moves, then any public link
    that does not yet go through `current` is replaced. Every step is one
    rename, so an interruption leaves each link running a whole release.

    Raises
    ------
    ReleaseError
        If the release is not intact and matching, or does not start, or a
        script name is not a plain file name.
    """
    names = _script_names(layout, wanted, name)
    fault = damage(layout, name, wanted.required)
    if fault is None and not names_build(receipt(layout, name), wanted):
        fault = "it is another build"
    if fault := fault or start_fault(layout, name):
        msg = f"cannot switch to {name}: {fault}"
        raise ReleaseError(msg)
    _leave_legacy_as_one(layout)
    old = layout.pointed_release(CURRENT)
    if old not in {None, name} and damage(layout, old) is None:
        point(layout.releases / PREVIOUS, old)
    point(layout.releases / CURRENT, name)
    layout.bin_dir.mkdir(parents=True, exist_ok=True)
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
    # `release_legacy` marks the environment that alone holds its commit.
    if (layout.releases / KEEP_LEGACY).exists():
        legacy = None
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
    if path.is_symlink() or not RELEASE_NAME.fullmatch(path.name):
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
    links = layout.all_links().values()
    return not (any(map(layout.is_legacy, links)) or in_use(legacy))


def start_fault(layout: Layout, name: str) -> str | None:
    """Start one harmless command of a release.

    Returns
    -------
    str | None
        Why it does not start, or None when it does.
    """
    command = [str(layout.scripts_dir(name) / PROBE[0]), *PROBE[1:]]
    try:
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - the release's own script.
            command, check=False, capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{' '.join(PROBE)} did not run: {error}"
    if done.returncode == 0:
        return None
    said = done.stderr.strip()[-500:]
    return f"{' '.join(PROBE)} exited with {done.returncode}: {said}"


def shebang_warning(layout: Layout, name: str) -> str | None:
    """Say when the compiler adapter does not start its interpreter directly.

    Returns
    -------
    str | None
        The warning, or None when the script names the release's interpreter.
    """
    folder = layout.scripts_dir(name)
    script = folder / "build-limits-rustc"
    with script.open("rb") as stream:
        first = stream.readline().rstrip(b"\n")
    spellings = (str(folder), os.path.realpath(folder))
    direct = tuple(os.fsencode(f"#!{spelling}/python") for spelling in spellings)
    if first.startswith(direct):
        return None
    length = len(os.fsencode(f"#!{folder}/python\n"))
    return (
        f"{script} starts with {os.fsdecode(first)!r}, not the release's "
        f"interpreter, so every compile starts a shell first. uv writes the "
        f"interpreter line directly only up to {SHEBANG_LIMIT} characters and "
        f"without spaces; this one needs {length}. Set admission_releases_dir "
        "to a shorter path without spaces."
    )


def outside(layout: Layout, wanted: Wanted) -> list[Path]:
    """List the environments links run that this layout does not own.

    One is left behind when `admission_releases_dir` moves. It is reported and
    never removed.

    Returns
    -------
    list[Path]
        The environments, apart from releases and the legacy one.
    """
    return sorted(
        environment
        for environment in layout.environments(wanted.required)
        if environment is not None
        and environment != layout.legacy_environment()
        and layout.release_of(environment) is None
    )
