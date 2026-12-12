#!/usr/bin/env python3
"""Read the user-namespace facts that decide whether `podman mount` is permitted.

Podman refuses `podman mount` to a rootless caller that has not entered
`podman unshare`, unless its storage driver is VFS. Two facts therefore decide
whether the connection plugin's mount fast path can work here, and both are
measured rather than inferred:

* whether this process has entered a container user namespace, which is the
  state `podman unshare` produces; and
* whether the namespace `podman unshare` hands a command differs from the one
  this process is already in, which is the evidence that entering would change
  anything at all.

Only booleans are retained. A raw `uid_map` line names host account
identifiers, so a record that kept the lines would identify the runner's
accounts without informing any decision taken here.

An unreadable fact is reported as ``None``, never as ``False``. A namespace
that cannot be inspected is not evidence that the fast path is unavailable, so
a caller must not disable a working mount path on silence.
"""

from __future__ import annotations

import dataclasses

# ruff: ignore[suspicious-subprocess-import] - Podman is the subject of this
# measurement, not a way to reach something else.
import subprocess
import typing as typ
from pathlib import Path

__all__ = [
    "IDENTITY_SPEC",
    "PODMAN",
    "NamespaceState",
    "namespace_state",
    "unshared",
]

# The identity mapping a process in the initial user namespace reports, as the
# three field values rather than as one string. The kernel pads `uid_map`
# columns to line them up, so `0          0 4294967295` is what a file read
# yields; comparing raw text would never match and every process would read as
# having entered a namespace. The values are compared as tokens instead.
IDENTITY_SPEC: typ.Final = ("0", "0", "4294967295")
PODMAN: typ.Final = "podman"
UID_MAP: typ.Final = "uid_map"
# The namespace probe is corroborating evidence, so it is bounded: a runtime
# that will not answer leaves the fact unstated rather than holding the step.
UNSHARE_TIMEOUT_SECONDS: typ.Final = 30


def _is_initial(mapping: str) -> bool:
    """Report whether *mapping* is the initial user namespace's identity mapping.

    Returns
    -------
    bool
        ``True`` for the single identity range the initial namespace reports.
        Whitespace is insignificant: the kernel aligns the columns, so the same
        mapping reads differently depending on the field widths involved.
    """
    return tuple(mapping.split()) == IDENTITY_SPEC


@dataclasses.dataclass(frozen=True, slots=True)
class NamespaceState:
    """The user-namespace facts the mount fast path depends on.

    Attributes
    ----------
    user_namespace_entered
        Whether this process has entered a container user namespace, as
        `podman unshare` arranges, which is the complement of running in the
        initial user namespace. Inside one, `podman mount` is permitted and a
        caller must leave the plugin's default alone. ``None`` when the
        process's own mapping could not be read.
    unshare_differs
        Whether the namespace `podman unshare` produces differs from the one
        this process is already in. ``None`` when that could not be observed.
    """

    user_namespace_entered: bool | None
    unshare_differs: bool | None


def _read_mapping(proc_root: Path) -> str | None:
    """Read this process's own ``uid_map``, or ``None`` when it cannot be read.

    Returns
    -------
    str or None
        The raw mapping text, unstripped. ``None`` when the file is unreadable,
        which is an unobserved fact rather than an initial namespace.
    """
    try:
        return (proc_root / "self" / UID_MAP).read_text(encoding="utf-8")
    except OSError:
        return None


def unshared(proc_root: Path = Path("/proc")) -> bool | None:
    """Report whether this process has entered a container user namespace.

    Parameters
    ----------
    proc_root
        The ``/proc`` filesystem to read. A caller supplies its own so the
        probe is testable.

    Returns
    -------
    bool or None
        ``True`` when the process is mapped into a namespace other than the
        initial one, which is the state `podman unshare` produces; ``False``
        when it is mapped as the initial namespace, where `podman mount` is
        refused rootless. ``None`` when the mapping cannot be inspected: a
        caller then cannot show the fast path to be unavailable, so it must
        keep the plugin's default.
    """
    mapping = _read_mapping(proc_root)
    return None if mapping is None else not _is_initial(mapping)


def _unshare_mapping() -> str | None:
    """Return the `uid_map` `podman unshare` hands a command, or ``None``.

    Returns
    -------
    str or None
        The mapping observed inside `podman unshare`, or ``None`` when Podman
        cannot be run or does not answer in time. A failure here is recorded as
        an unobserved fact rather than raised: this probe corroborates the
        process's own mapping, and a runtime that will not answer it must not
        fail the measurement.
    """
    try:
        # ruff: ignore[subprocess-without-shell-equals-true] - a fixed argv runs
        # the container runtime, and never a caller's string.
        completed = subprocess.run(
            [PODMAN, "unshare", "cat", f"/proc/self/{UID_MAP}"],
            capture_output=True,
            text=True,
            check=True,
            timeout=UNSHARE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    mapping = completed.stdout.strip()
    return mapping or None


def namespace_state(proc_root: Path = Path("/proc")) -> NamespaceState:
    """Read this process's user-namespace state.

    Parameters
    ----------
    proc_root
        The ``/proc`` filesystem to read. A caller supplies its own so the
        probe is testable.

    Returns
    -------
    NamespaceState
        The two facts. The second is ``None`` whenever either the process's own
        mapping or the `podman unshare` one is unavailable, because it compares
        the two and cannot be stated without both.
    """
    # The mapping is read once and both facts derived from it. A second read
    # could fail on its own, and the failure would escape as an uncaught
    # exception rather than the unstated result this probe promises.
    mapping = _read_mapping(proc_root)
    if mapping is None:
        return NamespaceState(user_namespace_entered=None, unshare_differs=None)
    projected = _unshare_mapping()
    return NamespaceState(
        user_namespace_entered=not _is_initial(mapping),
        unshare_differs=(
            None if projected is None else projected.split() != mapping.split()
        ),
    )
