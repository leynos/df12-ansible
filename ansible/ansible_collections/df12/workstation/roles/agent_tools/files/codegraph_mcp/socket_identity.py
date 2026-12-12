"""Filesystem identity checks for the engine socket and its directory.

The engine runs as its own UID and publishes its socket through a runtime
directory restricted to the shared group. These checks prove both before the
client connects, because a socket left behind by any other account would share
that account's inotify quota.
"""

from __future__ import annotations

import stat
import typing as typ

from .common import (
    CATEGORY_DAEMON_UNAVAILABLE,
    CATEGORY_ENGINE_OWNER,
    CATEGORY_SOCKET_UNVERIFIED,
    ENGINE_GROUP,
    ENGINE_UNIT,
    ENGINE_USER,
    _fail_before_connection,
    _group_access_error,
    _lacks_engine_group,
)

if typ.TYPE_CHECKING:
    import os
    import pathlib


def _check_runtime_directory(
    path: pathlib.Path, engine_uid: int, group_gid: int
) -> None:
    """Require the socket's parent to be an engine-owned, group-reachable dir.

    Raises
    ------
    _fail_before_connection
        If the parent is not a directory owned by the engine UID with the
        shared group, through ``_fail_before_connection``.
    """
    directory = path.parent
    try:
        metadata = directory.lstat()
    except OSError as error:
        raise _fail_before_connection(
            CATEGORY_DAEMON_UNAVAILABLE,
            f"engine runtime directory {str(directory)!r} is unavailable "
            f"({error}); check that {ENGINE_UNIT} is installed and running.",
        ) from error
    _require_directory_owned_by(metadata, directory, engine_uid)
    _require_shared_group(metadata, directory, group_gid)


def _require_directory_owned_by(
    metadata: os.stat_result, directory: pathlib.Path, engine_uid: int
) -> None:
    """Require *directory* to be a directory owned by the engine UID.

    Raises
    ------
    _fail_before_connection
        If it is not a directory, or another account owns it.
    """
    if not stat.S_ISDIR(metadata.st_mode):
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"engine runtime path {str(directory)!r} is not a directory.",
        )
    if metadata.st_uid != engine_uid:
        raise _fail_before_connection(
            CATEGORY_ENGINE_OWNER,
            f"engine runtime directory {str(directory)!r} is owned by uid "
            f"{metadata.st_uid}, not by {ENGINE_USER!r} (uid {engine_uid}); "
            "refusing a socket directory the engine does not own.",
        )


def _require_shared_group(
    metadata: os.stat_result, directory: pathlib.Path, group_gid: int
) -> None:
    """Require *directory* to carry the shared group the client reaches it by.

    Raises
    ------
    _fail_before_connection
        If the directory's group is not the shared group.
    """
    if metadata.st_gid == group_gid:
        return
    raise _fail_before_connection(
        CATEGORY_ENGINE_OWNER,
        f"engine runtime directory {str(directory)!r} has group gid "
        f"{metadata.st_gid}, not {ENGINE_GROUP!r} (gid {group_gid}); the "
        "client cannot reach the socket without the shared group.",
    )


def _check_socket_file(path: pathlib.Path, engine_uid: int, group_gid: int) -> None:
    """Require an engine-owned Unix socket at the fixed runtime path.

    Raises the same refusals as :func:`_check_runtime_directory` and
    :func:`_require_socket_owned_by`: a missing, invalid or foreign-owned
    directory or socket, or a client outside the shared group.
    """
    _check_runtime_directory(path, engine_uid, group_gid)
    _require_socket_owned_by(_socket_metadata(path, group_gid), path, engine_uid)


def _socket_metadata(path: pathlib.Path, group_gid: int) -> os.stat_result:
    """Return the socket's own metadata without following a planted link.

    Parameters
    ----------
    path : pathlib.Path
        Fixed engine socket path.
    group_gid : int
        Resolved GID of the shared group, used to tell a missing group from a
        policy denial when the inspection is refused.

    Returns
    -------
    os.stat_result
        Metadata of the path itself, never of a link's target.

    Raises
    ------
    _fail_before_connection
        If the socket is missing or cannot be inspected.
    _group_access_error
        If the refusal is ``EACCES`` and this session is outside the shared
        group, which a new login session can fix.
    """
    try:
        return path.lstat()
    except FileNotFoundError as error:
        raise _fail_before_connection(
            CATEGORY_DAEMON_UNAVAILABLE,
            f"engine socket {str(path)!r} is missing; check the system service "
            f"{ENGINE_UNIT}.",
        ) from error
    except OSError as error:
        # SELinux reports a denied ``search`` with the same ``EACCES`` a
        # missing group produces, so the errno alone cannot choose the
        # remedy. Only point at the group when this session is really outside
        # it -- the same split ``managed_engine`` makes at ``connect``.
        if _lacks_engine_group(error, group_gid):
            raise _group_access_error(path, error) from error
        raise _fail_before_connection(
            CATEGORY_DAEMON_UNAVAILABLE,
            f"cannot inspect engine socket {str(path)!r}: {error}.",
        ) from error


def _require_socket_owned_by(
    metadata: os.stat_result, path: pathlib.Path, engine_uid: int
) -> None:
    """Require *path* to be a Unix socket owned by the engine UID.

    Raises
    ------
    _fail_before_connection
        If the path is not a socket, or another account owns it.
    """
    if not stat.S_ISSOCK(metadata.st_mode):
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"path {str(path)!r} is not a Unix socket.",
        )
    if metadata.st_uid != engine_uid:
        raise _fail_before_connection(
            CATEGORY_ENGINE_OWNER,
            f"engine socket {str(path)!r} is owned by uid {metadata.st_uid}, not "
            f"by {ENGINE_USER!r} (uid {engine_uid}); an engine started by another "
            "user would restore the shared inotify quota this split removes.",
        )
