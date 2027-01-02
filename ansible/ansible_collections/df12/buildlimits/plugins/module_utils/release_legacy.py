# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Keep the legacy environment's commit available for a rollback.

The first run of the side-by-side layout retires the environment an earlier
role made with `uv tool install`. When that run also moves the pin, no release
holds the old commit. The role therefore builds it as a release first, and this
records it as `previous`. Where it cannot, a marker stops the retirement.
"""

from __future__ import annotations

import dataclasses as dc
import re
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.release_layout import (
    KEEP_LEGACY,
    choose,
    point,
    start_fault,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.release_state import (
    PACKAGE,
    PREVIOUS,
    RELEASE_NAME,
    Layout,
    Wanted,
    read_receipt,
    usable,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


def legacy_build(layout: Layout) -> Wanted | None:
    """Return the build the legacy environment's receipt names.

    Returns
    -------
    Wanted | None
        None when the receipt does not name a Git commit and a Python version.
    """
    tool = (read_receipt(layout.legacy) if layout.legacy else None) or {}
    for item in tool.get("requirements", []):
        repository, _, rev = str(item.get("git", "")).partition("?rev=")
        python = str(tool.get("python", ""))
        if re.fullmatch(r"[0-9a-f]{40}", rev) and re.fullmatch(r"3\.\d+", python):
            return Wanted(repository, rev, python)
    return None


def needs_keeping(layout: Layout, wanted: Wanted) -> bool:
    """Report whether this move would leave the old commit without a release.

    Returns
    -------
    bool
        True while a link runs the legacy environment, nothing is recorded as
        previous, and the environment is not known to hold the wanted commit.
    """
    if layout.pointed_release(PREVIOUS) is not None:
        return False
    if not any(map(layout.is_legacy, layout.public_links().values())):
        return False
    build = legacy_build(layout)
    return build is None or build.rev != wanted.rev


def kept_release(layout: Layout, build: Wanted) -> str | None:
    """Return a release of *build* that is intact and starts.

    Returns
    -------
    str | None
        Its directory name.
    """
    if not layout.releases.is_dir():
        return None
    for path in sorted(layout.releases.iterdir()):
        name = path.name
        if not (RELEASE_NAME.fullmatch(name) and usable(layout, name, build)):
            continue
        if start_fault(layout, name) is None:
            return name
    return None


def plan(
    layout: Layout,
    wanted: Wanted,
    taken: str,
    in_use: cabc.Callable[[Path], bool],
) -> dict[str, typ.Any] | None:
    """Describe the release to build so that the old commit stays available.

    Parameters
    ----------
    layout : Layout
        The layout.
    wanted : Wanted
        The build being moved to.
    taken : str
        The release directory that build uses.
    in_use : Callable[[Path], bool]
        The process scan.

    Returns
    -------
    dict | None
        None when there is nothing to build.
    """
    build = legacy_build(layout) if needs_keeping(layout, wanted) else None
    if build is None:
        return None
    name, needs_build = choose(layout, build, in_use)
    if name == taken:
        name = f"{name}+1"
    return {
        **dc.asdict(build),
        "release": name,
        "build": needs_build,
        "tool_dir": str(layout.tool_dir(name)),
        "private_bin_dir": str(layout.releases / name / "bin"),
        "package": PACKAGE,
    }


def record(layout: Layout, wanted: Wanted, failure: str) -> str | None:
    """Record the old commit's release as previous, or hold on to the original.

    Parameters
    ----------
    layout : Layout
        The layout.
    wanted : Wanted
        The build being moved to.
    failure : str
        What building the old commit reported, when it failed.

    Returns
    -------
    str | None
        A warning when the old commit could not be kept as a release.
    """
    if not needs_keeping(layout, wanted):
        return None
    marker = layout.releases / KEEP_LEGACY
    build = legacy_build(layout)
    name = kept_release(layout, build) if build else None
    if name is not None:
        point(layout.releases / PREVIOUS, name)
        marker.unlink(missing_ok=True)
        return None
    layout.releases.mkdir(parents=True, exist_ok=True)
    marker.touch()
    # uv and git can echo the repository URL, credentials included.
    said = re.sub(r"(?<=://)[^/\s@]+@", "***@", failure).strip()[-500:]
    reason = (
        f"commit {build.rev} could not be built: {said}"
        if build
        else "its receipt names no commit to rebuild"
    )
    return (
        f"no release holds the commit installed in {layout.legacy}, because "
        f"{reason}. That environment is left in place and will not be retired; "
        "going back to it needs a build, or restoring its links by hand. "
        f"Remove it and {marker} once it is no longer wanted."
    )
