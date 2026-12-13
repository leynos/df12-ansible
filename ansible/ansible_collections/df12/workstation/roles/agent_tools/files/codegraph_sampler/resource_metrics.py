"""Metric families for the engine's memory, watches and the Lody mount.

Every gauge is omitted when its reading was unavailable. A limit the cgroup
reports as unlimited is exposed as ``limit_set`` 0 and no byte value, so an
unset limit is never mistaken for a limit of zero. These series only observe
the limits the engine carries; they set none.
"""

from __future__ import annotations

import typing as typ

from . import cgroup_memory
from .exposition import Family, Meta, gauge, labelled

if typ.TYPE_CHECKING:
    from .inotify_watches import Reading
    from .resources import Readings


def memory_families(memory: cgroup_memory.Memory | None) -> list[Family]:
    """Build the engine memory families.

    Returns
    -------
    list[Family]
        Nothing when the cgroup could not be read.
    """
    if memory is None:
        return []
    families = [
        gauge(
            "codegraph_engine_memory_current_bytes",
            "Bytes of memory the engine's cgroup currently charges.",
            memory.current,
        )
    ]
    if memory.swap_current is not None:
        families.append(
            gauge(
                "codegraph_engine_memory_swap_current_bytes",
                "Bytes of swap the engine's cgroup currently uses.",
                memory.swap_current,
            )
        )
    families.extend(_limit_families(memory))
    if memory.events:
        families.append(
            labelled(
                Meta(
                    "codegraph_engine_memory_events_total",
                    "counter",
                    "Kernel memory.events counts for the engine's cgroup; "
                    "they restart when the cgroup is recreated.",
                ),
                "event",
                {
                    name: memory.events[name]
                    for name in cgroup_memory.EVENT_NAMES
                    if name in memory.events
                },
            )
        )
    return families


def _limit_families(memory: cgroup_memory.Memory) -> list[Family]:
    """Build the limit families the cgroup reported.

    Returns
    -------
    list[Family]
        Whether each limit is set, and the bytes of each limit that is.
    """
    known = [n for n in cgroup_memory.LIMIT_NAMES if n in memory.limits]
    if not known:
        return []
    families = [
        labelled(
            Meta(
                "codegraph_engine_memory_limit_set",
                "gauge",
                "1 when the engine's cgroup carries the named limit, 0 when unlimited.",
            ),
            "limit",
            {name: int(memory.limits[name] is not None) for name in known},
        )
    ]
    sizes = {
        name: value for name in known if (value := memory.limits[name]) is not None
    }
    if sizes:
        families.append(
            labelled(
                Meta(
                    "codegraph_engine_memory_limit_bytes",
                    "gauge",
                    "Bytes of each limit the engine's cgroup carries.",
                ),
                "limit",
                sizes,
            )
        )
    return families


def inotify_families(reading: Reading | None) -> list[Family]:
    """Build the engine user's inotify watch families.

    Returns
    -------
    list[Family]
        Nothing when the watches could not be counted at all.
    """
    if reading is None:
        return []
    return [
        gauge(
            "codegraph_inotify_user_watches",
            "inotify watches held by the engine user; a lower bound unless "
            "codegraph_inotify_scan_complete is 1.",
            reading.watches,
        ),
        gauge(
            "codegraph_inotify_user_watches_limit",
            "fs.inotify.max_user_watches, the per-user watch limit.",
            reading.limit,
        ),
        gauge(
            "codegraph_inotify_scan_complete",
            "1 when every descriptor of the engine user's processes was read.",
            int(reading.is_complete),
        ),
    ]


def storage_families(readings: Readings) -> list[Family]:
    """Build the Lody storage mount family.

    Returns
    -------
    list[Family]
        Nothing when the mount table could not be read.
    """
    if readings.is_lody_mounted is None:
        return []
    return [
        gauge(
            "codegraph_lody_storage_mounted",
            "1 when the owner's Lody directory is a mount point, 0 when it is not.",
            int(readings.is_lody_mounted),
        )
    ]


def families(readings: Readings) -> list[Family]:
    """Build every resource family.

    Returns
    -------
    list[Family]
        The families whose readings were available.
    """
    return [
        *memory_families(readings.memory),
        *inotify_families(readings.inotify),
        *storage_families(readings),
    ]
