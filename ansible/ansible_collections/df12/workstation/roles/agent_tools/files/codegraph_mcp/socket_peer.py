"""Unix-socket path and peer credentials for the resident engine.

The engine listens on one fixed socket path, so a client does not have to
discover it at run time. A path alone says nothing about who is listening,
though: any account able to create a file there could answer on it. The
launcher therefore connects first and only then asks the kernel who the peer
is — ``SO_PEERCRED`` for the PID and UID, and where the host supports it
``SO_PEERPIDFD``, which pins the identity to a file descriptor so the PID
cannot be recycled underneath the check. A peer whose UID is not the engine
user is refused before any request is sent, so a stray process cannot collect
one.

Reachability is the mirror-image question and is settled before this module
runs: ``codegraph_mcp.socket_identity`` proves that the socket's directory and
file belong to the engine user *and* the shared group, which is how a client
outside that group is refused. This module holds the peer-credential mechanism
only; ``codegraph_mcp.managed_engine`` decides when to connect, what to send,
and how to report a refusal, and is the only consumer of the helpers below.
"""

from __future__ import annotations

import contextlib
import grp
import os
import pathlib
import pwd
import select
import socket
import struct

from .common import (
    CATEGORY_CONNECTION_LOST,
    CATEGORY_ENGINE_OWNER,
    CATEGORY_SOCKET_UNVERIFIED,
    ENGINE_GROUP,
    ENGINE_SOCKET,
    ENGINE_UNIT,
    ENGINE_USER,
    UNSUPPORTED_PIDFD_ERRNOS,
    LauncherError,
    _fail_before_connection,
)

PEER_PIDFD_INHERITABLE = False
SOCKET_PEERPIDFD = getattr(socket, "SO_PEERPIDFD", 77)
PEER_CREDENTIALS = struct.Struct("3i")
DISCONNECT_POLL_FLAGS = select.POLLHUP | select.POLLERR | select.POLLNVAL


def _engine_identity() -> tuple[int, int]:
    """Return the engine user's UID and the shared group's GID.

    Reading the identity database lazily keeps the module importable on a host
    where the role has not run yet, so a launcher copy still reports its own
    diagnostic instead of failing on import.

    Returns
    -------
    tuple[int, int]
        Engine UID and shared group GID.

    Raises
    ------
    _fail_before_connection
        If the engine user or shared group is missing, through
        ``_fail_before_connection``.
    """
    try:
        engine = pwd.getpwnam(ENGINE_USER)
    except KeyError as error:
        raise _fail_before_connection(
            CATEGORY_ENGINE_OWNER,
            f"engine user {ENGINE_USER!r} does not exist; apply the agent_tools "
            f"role so {ENGINE_UNIT} has an identity to run as.",
        ) from error
    try:
        shared = grp.getgrnam(ENGINE_GROUP)
    except KeyError as error:
        raise _fail_before_connection(
            CATEGORY_ENGINE_OWNER,
            f"shared group {ENGINE_GROUP!r} does not exist; apply the agent_tools "
            "role so the client can reach the engine socket.",
        ) from error
    return engine.pw_uid, shared.gr_gid


def _socket_path() -> pathlib.Path:
    """Return the fixed resident-engine socket path.

    Returns
    -------
    pathlib.Path
        Absolute path of the engine socket, independent of the caller's
        environment.
    """
    return pathlib.Path(ENGINE_SOCKET)


def _close_pidfd(pidfd: int) -> None:
    """Close an untrusted peer descriptor without masking its diagnostic."""
    with contextlib.suppress(OSError):
        os.close(pidfd)


def _peer_pidfd(connection: socket.socket) -> int | None:
    """Pin the connected process when the kernel exposes SO_PEERPIDFD.

    Returns
    -------
    int | None
        Non-inheritable pidfd, or ``None`` when the kernel lacks support.

    """
    raw = _read_peer_pidfd(connection)
    if raw is None:
        return None
    pidfd = _decode_peer_pidfd(raw)
    _validate_peer_pidfd(pidfd)
    _protect_peer_pidfd(pidfd)
    return pidfd


def _read_peer_pidfd(connection: socket.socket) -> bytes | None:
    """Read SO_PEERPIDFD, treating unsupported kernels as an optional feature.

    Returns
    -------
    bytes | None
        Raw descriptor bytes, or ``None`` when the kernel lacks support.

    Raises
    ------
    _fail_before_connection
        If the kernel returns an unexpected pidfd error.
    """
    try:
        return connection.getsockopt(
            socket.SOL_SOCKET,
            SOCKET_PEERPIDFD,
            struct.calcsize("i"),
        )
    except OSError as error:
        if error.errno in UNSUPPORTED_PIDFD_ERRNOS:
            return None
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"the kernel could not pin the socket peer identity: {error}.",
        ) from error


def _decode_peer_pidfd(raw: bytes) -> int:
    """Decode a valid non-negative descriptor returned by the kernel.

    Returns
    -------
    int
        Decoded pidfd.

    Raises
    ------
    _fail_before_connection
        If the returned value has an invalid size or a negative descriptor.
    """
    if len(raw) != struct.calcsize("i"):
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            "the kernel returned an invalid SO_PEERPIDFD value.",
        )
    pidfd = struct.unpack("i", raw)[0]
    if pidfd < 0:
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"the kernel returned an invalid peer pidfd {pidfd}.",
        )
    return pidfd


def _validate_peer_pidfd(pidfd: int) -> None:
    """Require the descriptor to identify a live pidfd inode.

    Raises
    ------
    _fail_before_connection
        If the descriptor cannot be read or is not a pidfd inode.
    """
    try:
        os.fstat(pidfd)
        target = str(pathlib.Path(f"/proc/self/fd/{pidfd}").readlink())
    except OSError as error:
        _close_pidfd(pidfd)
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"the kernel returned an unusable peer pidfd {pidfd}: {error}.",
        ) from error
    if target != "anon_inode:[pidfd]":
        _close_pidfd(pidfd)
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"the kernel returned descriptor {pidfd} ({target!r}), not a pidfd.",
        )


def _protect_peer_pidfd(pidfd: int) -> None:
    """Prevent a verified pidfd from leaking into a child process.

    Raises
    ------
    _fail_before_connection
        If the descriptor cannot be marked non-inheritable.
    """
    try:
        os.set_inheritable(pidfd, PEER_PIDFD_INHERITABLE)
    except OSError as error:
        _close_pidfd(pidfd)
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"could not protect peer pidfd {pidfd} from inheritance: {error}.",
        ) from error


def _peer_credentials(connection: socket.socket) -> tuple[int, int]:
    """Return the connected process and user from Linux peer credentials.

    Returns
    -------
    tuple[int, int]
        The peer process ID and user ID.

    Raises
    ------
    _fail_before_connection
        If peer credentials are unavailable or belong to another UID, through
        ``_fail_before_connection``.
    """
    if not hasattr(socket, "SO_PEERCRED"):
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            "the platform cannot verify Unix peer credentials.",
        )
    try:
        raw = connection.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, PEER_CREDENTIALS.size
        )
    except OSError as error:
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"cannot read managed socket peer credentials: {error}.",
        ) from error
    pid, uid, _gid = PEER_CREDENTIALS.unpack(raw)
    engine_uid, _group_gid = _engine_identity()
    if pid <= 0 or uid != engine_uid:
        raise _fail_before_connection(
            CATEGORY_SOCKET_UNVERIFIED,
            f"socket peer pid={pid} uid={uid} is not the engine user "
            f"{ENGINE_USER!r} (uid {engine_uid}); an engine running under "
            "another account would share that account's inotify quota.",
        )
    return pid, uid


def _poll_for_disconnect(connection: socket.socket, *, timeout_ms: int = 0) -> None:
    """Reject a peer that closed before attach, with an optional bounded wait.

    Raises
    ------
    _connection_lost_error
        If the peer closed before workspace attachment.
    """
    flags = _socket_poll_flags(connection, timeout_ms)
    if flags is None:
        return
    if flags & DISCONNECT_POLL_FLAGS:
        raise _connection_lost_error()
    if flags & select.POLLIN:
        _reject_pre_attach_data(connection)


def _socket_poll_flags(connection: socket.socket, timeout_ms: int) -> int | None:
    """Return pending poll flags for the connected daemon, if any.

    Returns
    -------
    int | None
        Poll flags, or ``None`` when the socket has no pending events.
    """
    poller = select.poll()
    poller.register(
        connection.fileno(),
        select.POLLIN | DISCONNECT_POLL_FLAGS,
    )
    events = poller.poll(timeout_ms)
    return events[0][1] if events else None


def _reject_pre_attach_data(connection: socket.socket) -> None:
    """Reject a closed or chatty peer before sending the workspace frame.

    Raises
    ------
    _connection_lost_error
        If the socket closes while checking for unexpected data.
    _fail_before_connection
        If the daemon sends protocol data before the required attach frame.
    """
    try:
        data = connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
    except OSError as error:
        raise _connection_lost_error(error) from error
    if not data:
        raise _connection_lost_error()
    raise _fail_before_connection(
        CATEGORY_SOCKET_UNVERIFIED,
        "the socket sent data before the required workspace attach frame.",
    )


def _connection_lost_error(error: OSError | None = None) -> LauncherError:
    """Build the stable diagnostic for a daemon that vanished before attach.

    Returns
    -------
    LauncherError
        Stable connection-lost error with an optional operating-system detail.
    """
    detail = f": {error}" if error is not None else ""
    return LauncherError(
        CATEGORY_CONNECTION_LOST,
        f"the managed daemon {ENGINE_UNIT} disconnected before workspace "
        f"attachment{detail}; verify that the service remains active.",
    )
