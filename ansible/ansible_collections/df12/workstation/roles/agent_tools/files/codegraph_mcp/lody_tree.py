"""Admission of workspace roots the dedicated CodeGraph engine can read.

The engine runs as its own UID and reads repositories only through the shared
repository subtree, bound at the owner's original ``~/.lody/repos`` path.
These checks keep the launcher from registering a root the engine could not
read, which would otherwise index an empty tree without complaint.
"""

from __future__ import annotations

import dataclasses
import enum
import grp
import os
import pathlib
import pwd
import re
import stat
import typing as typ

from .common import (
    CATEGORY_OUTSIDE_LODY_TREE,
    CATEGORY_WORKSPACE_UNREADABLE,
    ENGINE_GROUP,
    _fail_before_connection,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Subtree of the owner's home that holds the bare repositories and linked
# worktrees the role provisions with group read. The engine runs as a different
# UID, so indexing anything else would hand it read access to material the role
# never made readable, for no inotify benefit.
LODY_REPOSITORY_SUBTREE = pathlib.Path(".lody") / "repos"
# Group read and search on the root, as `stat` reports them. With a POSIX ACL
# these bits show the ACL mask, which caps every named-group entry, so they are
# the bound on what the shared group can actually do.
GROUP_READ_SEARCH = stat.S_IRGRP | stat.S_IXGRP
_MOUNT_ESCAPE = re.compile(r"\\(040|011|012|134)")
_MOUNT_ESCAPES = {"040": " ", "011": "\t", "012": "\n", "134": "\\"}
_MOUNTINFO_MIN_FIELDS = 6
_MOUNTINFO_MIN_TRAILING_FIELDS = 3


def _owner_home() -> pathlib.Path:
    """Return the invoking account's home from the password database.

    ``HOME`` is caller-controlled: an agent that pointed it at a scratch
    directory could otherwise make any tree look like the managed Lody tree.

    Returns
    -------
    pathlib.Path
        The account's home directory as the password database records it.
    """
    return pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir)


def _lody_storage_root() -> pathlib.Path:
    """Return the Lody data directory under the invoking owner's home.

    The role bind-mounts the shared storage root onto ``~/.lody`` for the
    owner. The engine's separate mount namespace binds only its ``repos``
    child at the same workspace path.

    Returns
    -------
    pathlib.Path
        Canonical path of the owner's Lody data directory.
    """
    return (_owner_home() / ".lody").resolve()


def _require_lody_subtree(root: pathlib.Path) -> None:
    """Refuse a workspace root outside the Lody repository tree.

    The engine runs as its own UID with read access only to the storage root the
    role provisions. Accepting any other worktree would silently widen that
    grant to the owner's unrelated private material.

    Raises
    ------
    _fail_before_connection
        If *root* is not beneath ``<owner_home>/.lody/repos``, or the caller's
        UID has no password-database entry to locate that tree from.
    """
    try:
        subtree = _lody_storage_root() / LODY_REPOSITORY_SUBTREE.name
    except KeyError as error:
        raise _fail_before_connection(
            CATEGORY_OUTSIDE_LODY_TREE,
            f"uid {os.getuid()} has no password database entry, so the Lody "
            "repository tree cannot be located.",
        ) from error
    if root.is_relative_to(subtree):
        return
    raise _fail_before_connection(
        CATEGORY_OUTSIDE_LODY_TREE,
        f"workspace root {str(root)!r} is outside the Lody repository tree "
        f"{str(subtree)!r}; the engine reads only shared Lody repositories, "
        "so index a managed worktree under that tree.",
    )


def _traversed_ancestors(
    root: pathlib.Path, storage_root: pathlib.Path
) -> list[tuple[pathlib.Path, os.stat_result]]:
    """Return *root*'s ancestors from the bound repository root down.

    Returns
    -------
    list[tuple[pathlib.Path, os.stat_result]]
        Each directory between *storage_root* and *root*, nearest the bound
        repository root first, paired with its ``stat`` result.
    """
    below_root = (
        parent for parent in root.parents if parent.is_relative_to(storage_root)
    )
    return [(parent, parent.stat()) for parent in reversed(list(below_root))]


def _shared_group_can(
    metadata: os.stat_result, shared_gid: int, required_bits: int
) -> bool:
    """Return whether the shared group carries every bit in *required_bits*.

    A directory must also name the shared group: without it, those mode bits
    belong to the owner's private group and the engine falls through to the
    empty "other" bits. ``stat`` reports an ACL mask in the group bits, so the
    mask is what this reads.

    Returns
    -------
    bool
        True when *metadata* has the shared group and every required bit.
    """
    return metadata.st_gid == shared_gid and (
        metadata.st_mode & required_bits == required_bits
    )


def _require_traversable_ancestors(
    ancestors: list[tuple[pathlib.Path, os.stat_result]], shared_gid: int
) -> None:
    """Refuse any directory above *root* the engine could not search.

    Raises
    ------
    _fail_before_connection
        If a directory between the repository root and the workspace lacks
        the shared group or group search.
    """
    for ancestor, ancestor_metadata in ancestors:
        if _shared_group_can(ancestor_metadata, shared_gid, stat.S_IXGRP):
            continue
        raise _fail_before_connection(
            CATEGORY_WORKSPACE_UNREADABLE,
            f"directory {str(ancestor)!r} above the workspace root has group gid "
            f"{ancestor_metadata.st_gid} and mode "
            f"{stat.filemode(ancestor_metadata.st_mode)}; the engine reaches "
            f"the workspace through group {ENGINE_GROUP!r} (gid {shared_gid}), "
            "so every directory above it needs that group and group search. "
            "Restore the storage root's ownership and ACL as the migration "
            "guide describes.",
        )


def _require_engine_readable(root: pathlib.Path) -> None:
    """Refuse a worktree root the engine's group could not read.

    The repository root's default ACL is what keeps the rest of the tree
    readable, and this check covers the prefix the engine must traverse to
    reach *root*: the root itself plus every directory between it and the
    repository root. It catches the common breakages -- a worktree created before
    the migration, or one whose group or mask was tightened -- before the
    engine indexes an empty tree.

    Raises
    ------
    _fail_before_connection
        If the root's group is not the shared group or lacks group read and
        search, or if any directory above it lacks the shared group or group
        search.
    """
    try:
        metadata = root.stat()
        shared_gid = grp.getgrnam(ENGINE_GROUP).gr_gid
        ancestors = _traversed_ancestors(
            root, _lody_storage_root() / LODY_REPOSITORY_SUBTREE.name
        )
    except (OSError, KeyError) as error:
        raise _fail_before_connection(
            CATEGORY_WORKSPACE_UNREADABLE,
            f"cannot confirm that the engine can read {str(root)!r}: {error}.",
        ) from error
    _require_traversable_ancestors(ancestors, shared_gid)
    if _shared_group_can(metadata, shared_gid, GROUP_READ_SEARCH):
        return
    raise _fail_before_connection(
        CATEGORY_WORKSPACE_UNREADABLE,
        f"workspace root {str(root)!r} has group gid {metadata.st_gid} and mode "
        f"{stat.filemode(metadata.st_mode)}; the engine reads it through group "
        f"{ENGINE_GROUP!r} (gid {shared_gid}) and needs group read and search. "
        "Restore the storage root's ownership and ACL as the migration guide "
        "describes.",
    )


def _mount_record(line: str) -> tuple[str, bool] | None:
    """Decode one mountpoint and its per-mount read-only option.

    Returns
    -------
    tuple[str, bool] | None
        Decoded mountpoint and read-only status, or ``None`` for malformed data.
    """
    fields, separator, trailing = line.partition(" - ")
    left = fields.split()
    if not separator:
        return None
    if (
        len(left) < _MOUNTINFO_MIN_FIELDS
        or len(trailing.split()) < _MOUNTINFO_MIN_TRAILING_FIELDS
    ):
        return None
    encoded_path = left[4]
    if re.search(r"\\(?!040|011|012|134)", encoded_path):
        return None
    mountpoint = _MOUNT_ESCAPE.sub(
        lambda match: _MOUNT_ESCAPES[match.group(1)], encoded_path
    )
    options = left[5].split(",")
    return mountpoint, "ro" in options and "rw" not in options


class _PeerMountView(enum.Enum):
    """How an attested peer's mount table records the shared repository bind."""

    BOUND = enum.auto()
    ABSENT = enum.auto()
    AMBIGUOUS = enum.auto()
    UNREADABLE = enum.auto()


@dataclasses.dataclass(frozen=True, slots=True)
class _PeerMountDecision:
    """The bind decision for one authenticated peer and the reason for it."""

    view: _PeerMountView
    diagnostic: str | None = None

    @property
    def is_bound(self) -> bool:
        """Whether the peer exposes exactly one read-only repository bind."""
        return self.view is _PeerMountView.BOUND

    @property
    def view_error(self) -> str | None:
        """The diagnostic when the mount view could not prove the bind."""
        match self.view:
            case _PeerMountView.BOUND | _PeerMountView.ABSENT:
                return None
            case _:
                return self.diagnostic


def _read_utf8(path: pathlib.Path) -> str:
    """Read one mount table as UTF-8.

    Returns
    -------
    str
        The decoded mount table.
    """
    return path.read_text(encoding="utf-8")


def _read_peer_mountinfo(
    peer_pid: int, *, reader: cabc.Callable[[pathlib.Path], str] = _read_utf8
) -> tuple[list[str] | None, str | None]:
    """Read the attested peer's mount view, retaining environmental failures.

    Returns
    -------
    tuple[list[str] | None, str | None]
        Mount records or the reason they could not be read.
    """
    path = pathlib.Path(f"/proc/{peer_pid}/mountinfo")
    try:
        return reader(path).splitlines(), None
    except (OSError, UnicodeError) as error:
        return None, f"cannot read {path}: {error}"


def _peer_mount_decision(
    peer_pid: int, *, reader: cabc.Callable[[pathlib.Path], str] = _read_utf8
) -> _PeerMountDecision:
    """Classify the attested peer's repository bind and mount-view failures.

    Returns
    -------
    _PeerMountDecision
        The four-state view and any failure that prevented proving the bind.
    """
    try:
        target = str(_owner_home() / LODY_REPOSITORY_SUBTREE)
    except KeyError as error:
        return _PeerMountDecision(
            _PeerMountView.UNREADABLE, f"cannot locate the owner's home: {error}"
        )
    lines, read_error = _read_peer_mountinfo(peer_pid, reader=reader)
    if lines is None:
        return _PeerMountDecision(_PeerMountView.UNREADABLE, read_error)
    matches: list[bool] = []
    for line in lines:
        record = _mount_record(line)
        if record is None:
            return _PeerMountDecision(
                _PeerMountView.UNREADABLE, "mountinfo contains an invalid record"
            )
        mountpoint, is_read_only = record
        if mountpoint == target:
            matches.append(is_read_only)
    # Duplicate target entries do not identify which stacked mount is active.
    if len(matches) > 1:
        return _PeerMountDecision(
            _PeerMountView.AMBIGUOUS,
            f"mountinfo has multiple entries for {target!r}",
        )
    match matches:
        case [True]:
            return _PeerMountDecision(_PeerMountView.BOUND)
        case _:
            return _PeerMountDecision(_PeerMountView.ABSENT)


def _require_catalogue_access_for_peer(
    peer_pid: int, *, reader: cabc.Callable[[pathlib.Path], str] = _read_utf8
) -> None:
    """Require the legacy root grant unless the running peer has the repo bind.

    Raises
    ------
    _fail_before_connection
        If the peer has no verified bind and its catalogue root lacks the
        shared group's search grant.
    """
    decision = _peer_mount_decision(peer_pid, reader=reader)
    if decision.is_bound:
        return
    try:
        storage_root = _lody_storage_root()
        metadata = storage_root.stat()
        shared_gid = grp.getgrnam(ENGINE_GROUP).gr_gid
    except (OSError, KeyError) as error:
        raise _fail_before_connection(
            CATEGORY_WORKSPACE_UNREADABLE,
            f"cannot confirm catalogue access for the running engine: {error}.",
        ) from error
    if _shared_group_can(metadata, shared_gid, stat.S_IXGRP):
        return
    advice = (
        f"Inspect the running engine's mount namespace: {decision.view_error}."
        if decision.view_error
        else "Converge the role and restart the managed engine before attaching."
    )
    raise _fail_before_connection(
        CATEGORY_WORKSPACE_UNREADABLE,
        f"catalogue root {str(storage_root)!r} is private and the running "
        f"CodeGraph engine has no verified read-only repository bind. {advice}",
    )
