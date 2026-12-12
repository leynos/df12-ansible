"""Observe one deployed path without following links or reading content.

This module answers one question per path -- does it exist, and what does
``lstat`` say it is? It reports what it observed, so a symlink or a dangling
link never satisfies a directory or regular-file check. It does not read or
hash content, take locks, or call the publication, cache, manifest, or
inventory helpers; content, mode, and provenance remain the province of the
Git fixture verifier. :mod:`skill_layout_matrix` applies these observations to
a validated request.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

MARKER_NAME = "SKILL.md"
"""Marker file whose ordinary-file type the layout check observes."""

DIRECTORY_FLAGS = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
"""Flags that open a probed directory without following a final symlink.

``O_PATH`` opens the directory itself as an anchor for descriptor-relative
lookups and needs only search permission on its parent components, so a
deployed skill directory that grants search but not read (mode ``0111``) still
has its marker classified instead of reported as an observation error.
``O_DIRECTORY`` rejects every non-directory, including the symlink itself that
``O_PATH|O_NOFOLLOW`` would otherwise return. The final component is the skill
directory; parent components, such as the group root, are still traversed,
because a symlinked agent root is an expected layout.

These flags are Linux-specific, which matches the Linux managed hosts this
collection provisions.
"""

type Observation = dict[str, object]


def _errno_name(error: OSError) -> str | None:
    """Return the symbolic errno name for an observation failure.

    Returns
    -------
    str or None
        A name such as ``EACCES``, or ``None`` when the error carries no errno.
    """
    if isinstance(error.errno, int):
        return errno.errorcode.get(error.errno, str(error.errno))
    return None


def _blank(
    path: str,
    *,
    state: str,
    reason: str | None = None,
    error: OSError | None = None,
) -> Observation:
    """Build an observation that records no entry type.

    Returns
    -------
    Observation
        The observation with ``type`` and link fields cleared.
    """
    return {
        "path": path,
        "state": state,
        "type": None,
        "islnk": False,
        "link_target": None,
        "reason": reason,
        "errno": _errno_name(error) if error is not None else None,
        "message": str(error) if error is not None else None,
    }


def _entry_type(mode: int) -> str:
    """Classify a ``lstat`` mode without following links.

    Returns
    -------
    str
        ``directory``, ``file``, ``symlink``, or ``other``.
    """
    if stat.S_ISDIR(mode):
        return "directory"
    if stat.S_ISREG(mode):
        return "file"
    if stat.S_ISLNK(mode):
        return "symlink"
    return "other"


def _failed(path: str, error: OSError) -> Observation:
    """Classify a failed probe as ``absent``, ``blocked``, or ``error``.

    A missing entry and a parent that is not a directory are facts about the
    layout, not observation failures; anything else is reported with its errno
    so a permission or link fault cannot masquerade as absence.

    Returns
    -------
    Observation
        The absent, blocked, or error observation for ``path``.
    """
    match error:
        case FileNotFoundError():
            return _blank(path, state="absent")
        case NotADirectoryError():
            return _blank(path, state="blocked")
        case _:
            return _blank(path, state="error", error=error)


def _present(path: str, mode: int, link_target: str | None = None) -> Observation:
    """Build a present observation, including a symlink's target.

    ``link_target`` lets a caller that already resolved the target relative to
    a directory descriptor supply it, instead of resolving the path again.

    Returns
    -------
    Observation
        The present entry's type, link status, and link target.
    """
    if stat.S_ISLNK(mode) and link_target is None:
        link_target = str(Path(path).readlink())
    entry_type = _entry_type(mode)
    return {
        "path": path,
        "state": "present",
        "type": entry_type,
        "islnk": entry_type == "symlink",
        "link_target": link_target,
        "reason": None,
        "errno": None,
        "message": None,
    }


def observe_path(path: str) -> Observation:
    """Observe one path without following its final path component.

    Parameters
    ----------
    path
        Absolute path to observe.

    Returns
    -------
    Observation
        ``state`` is ``present``, ``absent``, ``blocked``, or ``error``;
        ``blocked`` means a parent component is not a directory, and ``error``
        carries the symbolic errno name and message. ``type`` is ``directory``,
        ``file``, ``symlink``, or ``other`` for a present entry, and ``None``
        otherwise. A present symlink reports ``islnk`` and its ``link_target``.
    """
    try:
        metadata = Path(path).lstat()
    except OSError as error:
        return _failed(path, error)
    try:
        return _present(path, metadata.st_mode)
    except OSError as error:
        return _failed(path, error)


def _unobserved_reason(directory: Observation) -> str | None:
    """Explain why a marker must not be probed, or return ``None`` to probe.

    Returns
    -------
    str or None
        The skip reason, or ``None`` when the directory is a real directory.
    """
    if directory["state"] == "present" and directory["type"] == "directory":
        return None
    if directory["state"] == "absent":
        return "skill directory is absent"
    if directory["state"] != "present":
        return f"skill directory observation is {directory['state']}"
    if directory["type"] == "symlink":
        return "skill directory is a symlink; its target is not followed"
    return f"skill directory is a {directory['type']}, not a directory"


def _probe_marker_at(descriptor: int, marker_path: str) -> Observation:
    """Observe the marker relative to an open directory descriptor.

    Returns
    -------
    Observation
        The marker observation, or its classified probe failure.
    """
    try:
        metadata = os.lstat(MARKER_NAME, dir_fd=descriptor)
        link_target = (
            str(os.readlink(MARKER_NAME, dir_fd=descriptor))
            if stat.S_ISLNK(metadata.st_mode)
            else None
        )
    except OSError as error:
        return _failed(marker_path, error)
    return _present(marker_path, metadata.st_mode, link_target)


def _observe_marker_in(directory_path: str, marker_path: str) -> Observation:
    """Probe a marker through a descriptor for the directory just observed.

    Opening the directory itself with ``O_NOFOLLOW`` and ``O_DIRECTORY`` makes
    the descriptor the anchor for the marker probe. A directory replaced by a
    symlink between the directory probe and this one then fails with
    ``ENOTDIR``, as the kernel reports the conflict, rather than resolving
    another tree's marker and reporting it as installed.

    Returns
    -------
    Observation
        The marker observation, or its classified open or probe failure.
    """
    try:
        descriptor = os.open(directory_path, DIRECTORY_FLAGS)
    except OSError as error:
        # The directory was observed as a real directory moments ago, so
        # failing to open it again means the layout changed under the probe.
        # Report that as an observation error rather than reclassifying the
        # marker as absent or blocked.
        return _blank(marker_path, state="error", error=error)
    try:
        return _probe_marker_at(descriptor, marker_path)
    finally:
        os.close(descriptor)


def observe_marker(directory: Observation) -> Observation:
    """Probe a marker beneath a real directory, or record why it was skipped.

    The probe runs through a descriptor for the observed directory, so a
    directory replaced after its own probe cannot redirect it.

    Returns
    -------
    Observation
        The marker observation, or an ``unobserved`` entry with its reason.
    """
    directory_path = str(directory["path"])
    marker_path = str(Path(directory_path) / MARKER_NAME)
    reason = _unobserved_reason(directory)
    if reason is not None:
        return _blank(marker_path, state="unobserved", reason=reason)
    return _observe_marker_in(directory_path, marker_path)
