"""Verification of the socket peer against the engine's system unit."""

from __future__ import annotations

import dataclasses
import os
import pathlib
import select
import socket
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed systemctl query only.

from .common import (
    CATEGORY_DAEMON_UNAVAILABLE,
    CATEGORY_ENGINE_OWNER,
    CATEGORY_SOCKET_UNVERIFIED,
    ENGINE_UNIT,
    ENGINE_USER,
    LauncherError,
    _fail_before_connection,
    _group_access_error,
    _lacks_engine_group,
)
from .socket_identity import _check_socket_file
from .socket_peer import (
    _engine_identity,
    _peer_credentials,
    _peer_pidfd,
    _poll_for_disconnect,
    _socket_path,
)

SOCKET_TIMEOUT_SECONDS = 3
SYSTEMCTL_TIMEOUT_SECONDS = 3
SYSTEMCTL_PATH = pathlib.Path("/usr/bin/systemctl")
SYSTEMCTL_SHOW_ARGUMENTS = (
    "--system",
    "show",
    ENGINE_UNIT,
    "--property=LoadState,ActiveState,User,MainPID,ControlGroup",
)


@dataclasses.dataclass(frozen=True, slots=True)
class PeerIdentity:
    """Capture the process and cgroup values used to verify a socket peer.

    Attributes
    ----------
    peer_pid : int
        PID returned by the connected Unix socket.
    unit_pid : int
        MainPID reported by the system service manager.
    peer_group : str | None
        Cgroup observed before querying systemd.
    current_group : str | None
        Cgroup observed after querying systemd.
    control_group : str
        ControlGroup reported by the system service manager.
    pidfd : int | None
        Optional process descriptor pinned from the socket peer.
    """

    peer_pid: int
    unit_pid: int
    peer_group: str | None
    current_group: str | None
    control_group: str
    pidfd: int | None


def _systemd_environment() -> dict[str, str]:
    """Return the fixed environment for the read-only system-manager query.

    The caller is an agent process, and ``systemctl`` honours variables such as
    ``DBUS_SYSTEM_BUS_ADDRESS`` and ``SYSTEMD_*``. Inheriting them would let a
    caller redirect the one query that binds the socket peer to the unit's
    ``MainPID`` and ``ControlGroup``, so nothing is inherited.

    Returns
    -------
    dict[str, str]
        A fixed environment that does not inherit caller variables.
    """
    return {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}


def _systemd_properties() -> dict[str, str]:
    """Read one bounded snapshot of the managed system service identity.

    Returns
    -------
    dict[str, str]
        Parsed systemd unit properties.

    Raises
    ------
    _fail_before_connection
        If the system manager cannot provide a bounded property response, through
        ``_fail_before_connection``.
    """
    try:
        result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed systemctl query.
            [str(SYSTEMCTL_PATH), *SYSTEMCTL_SHOW_ARGUMENTS],
            capture_output=True,
            check=False,
            env=_systemd_environment(),
            text=True,
            timeout=SYSTEMCTL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise _fail_before_connection(
            CATEGORY_DAEMON_UNAVAILABLE,
            f"cannot query the managed system service {ENGINE_UNIT}: {error}.",
        ) from error
    if result.returncode != 0:
        detail = result.stderr.strip()[:240] or f"exit status {result.returncode}"
        raise _fail_before_connection(
            CATEGORY_DAEMON_UNAVAILABLE,
            f"cannot query the managed system service {ENGINE_UNIT}: {detail}.",
        )
    return {
        key: value
        for line in result.stdout.splitlines()
        if "=" in line
        for key, value in (line.split("=", 1),)
    }


def _unified_cgroup(pid: int) -> str | None:
    """Read one process's cgroup-v2 path from procfs.

    Returns
    -------
    str | None
        Unified cgroup path, or ``None`` if procfs has no such entry.
    """
    try:
        lines = (
            pathlib.Path(f"/proc/{pid}/cgroup").read_text(encoding="ascii").splitlines()
        )
    except OSError:
        return None
    for line in lines:
        if line.startswith("0::"):
            return line[3:]
    return None


def _pidfd_is_alive(pidfd: int | None) -> bool:
    """Check whether the pinned peer has exited.

    Returns
    -------
    bool
        Whether the peer is still alive; unsupported pidfds are treated as
        unverifiable only by the surrounding PID and cgroup checks.
    """
    if pidfd is None:
        return True
    poller = select.poll()
    poller.register(pidfd, select.POLLIN | select.POLLHUP | select.POLLERR)
    return not poller.poll(0)


def _peer_matches_managed_service(identity: PeerIdentity) -> bool:
    """Compare peer identity and cgroup snapshots with the active unit.

    Returns
    -------
    bool
        Whether the peer is still the unit's live main process.
    """
    return _peer_pid_matches_unit(identity) and _peer_group_matches_unit(identity)


def _peer_pid_matches_unit(identity: PeerIdentity) -> bool:
    """Require the socket peer PID to remain the unit's live main process.

    Returns
    -------
    bool
        Whether the socket peer PID matches the live unit PID.
    """
    return identity.peer_pid == identity.unit_pid and _pidfd_is_alive(identity.pidfd)


def _peer_group_matches_unit(identity: PeerIdentity) -> bool:
    """Require both procfs snapshots to match a non-root unit cgroup.

    Returns
    -------
    bool
        Whether both snapshots match the reported service cgroup.
    """
    if not identity.control_group.startswith("/") or identity.control_group == "/":
        return False
    return (
        identity.peer_group is not None
        and identity.current_group == identity.peer_group == identity.control_group
    )


def _require_active_unit(properties: dict[str, str]) -> None:
    """Reject a missing or inactive service before accepting its peer.

    Raises
    ------
    _fail_before_connection
        If systemd reports a missing, unloaded or inactive service.
    """
    if (
        properties.get("LoadState") == "loaded"
        and properties.get("ActiveState") == "active"
    ):
        return
    state = properties.get("ActiveState", "unknown")
    loaded = properties.get("LoadState", "unknown")
    raise _fail_before_connection(
        CATEGORY_DAEMON_UNAVAILABLE,
        f"{ENGINE_UNIT} is not loaded and active (LoadState={loaded}, "
        f"ActiveState={state}); restore the systemd-owned daemon before "
        "starting an agent.",
    )


def _require_engine_user(properties: dict[str, str]) -> None:
    """Reject a unit that systemd does not run as the dedicated engine user.

    The socket and peer checks prove who owns the running process. This check
    proves the unit definition itself still names that user, so a drop-in that
    moved the engine back onto another UID's inotify quota is refused even
    while an old process keeps the right owner.

    Raises
    ------
    _fail_before_connection
        If the unit's ``User=`` is not the dedicated engine user.
    """
    user = properties.get("User", "")
    if user == ENGINE_USER:
        return
    raise _fail_before_connection(
        CATEGORY_ENGINE_OWNER,
        f"{ENGINE_UNIT} runs as User={user!r}, not {ENGINE_USER!r}; the engine "
        "must keep its own UID so its inotify watches are not charged to an "
        "agent's account.",
    )


def _unit_main_pid(properties: dict[str, str]) -> int:
    """Parse the unit MainPID or return zero when systemd reports invalid data.

    Returns
    -------
    int
        Parsed process ID, or zero when the value is absent or malformed.
    """
    try:
        return int(properties.get("MainPID", ""))
    except ValueError:
        return 0


def _peer_identity(
    pid: int,
    pidfd: int | None,
    peer_group: str | None,
    properties: dict[str, str],
) -> PeerIdentity:
    """Capture unit and procfs values after the service-manager query.

    Returns
    -------
    PeerIdentity
        Identity snapshot used to compare the connected process with systemd.
    """
    return PeerIdentity(
        peer_pid=pid,
        unit_pid=_unit_main_pid(properties),
        peer_group=peer_group,
        current_group=_unified_cgroup(pid),
        control_group=properties.get("ControlGroup", ""),
        pidfd=pidfd,
    )


def _raise_unmanaged_peer(
    pid: int,
    identity: PeerIdentity,
    properties: dict[str, str],
) -> None:
    """Report the PID and cgroup evidence that rejected an unmanaged peer.

    Raises
    ------
    _fail_before_connection
        Always, with the socket-unverified diagnostic and process evidence.
    """
    raise _fail_before_connection(
        CATEGORY_SOCKET_UNVERIFIED,
        f"socket peer pid={pid} cgroup={identity.current_group!r} does not match "
        f"{ENGINE_UNIT} MainPID={properties.get('MainPID', '')!r} "
        f"ControlGroup={identity.control_group!r}; refusing an unmanaged or stale "
        "socket.",
    )


def _verify_managed_peer(
    connection: socket.socket, pid: int, pidfd: int | None
) -> None:
    """Require the connected socket peer to be the active unit's main process."""
    peer_group = _unified_cgroup(pid)
    properties = _systemd_properties()
    _require_active_unit(properties)
    _require_engine_user(properties)

    # systemctl returns a snapshot. Check the connection immediately after the
    # query so a daemon exit during that interval is reported as a disconnect,
    # before its vanished /proc entry can obscure the more useful cause.
    _poll_for_disconnect(connection, timeout_ms=0)
    # Compare snapshots across the manager query: a unit transition or PID
    # reuse during that query must not validate the earlier process identity.
    identity = _peer_identity(pid, pidfd, peer_group, properties)
    if not _peer_matches_managed_service(identity):
        _raise_unmanaged_peer(pid, identity, properties)


def _open_managed_connection() -> tuple[socket.socket, int | None, int]:
    """Connect exactly once and verify the unit that owns the accepted socket.

    Returns
    -------
    tuple[socket.socket, int | None, int]
        Verified connection, optional peer pidfd, and attested socket peer PID.

    Raises
    ------
    _fail_before_connection
        If the managed socket or service identity cannot be verified.
    _group_access_error
        If the socket refuses this session with ``EACCES`` and the session is
        outside the shared group, which a new login session can fix.
    LauncherError
        If a lower-level verification error must be propagated.
    OSError
        If closing the connection fails during error cleanup.
    """
    path = _socket_path()
    engine_uid, group_gid = _engine_identity()
    _check_socket_file(path, engine_uid, group_gid)
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(SOCKET_TIMEOUT_SECONDS)
    pidfd: int | None = None
    try:
        connection.connect(str(path))
        pid, _uid = _peer_credentials(connection)
        pidfd = _peer_pidfd(connection)
        # Reject an already-closed peer without delaying a normal launch; the
        # second non-blocking poll closes the race across the manager query.
        _poll_for_disconnect(connection)
        _verify_managed_peer(connection, pid, pidfd)
        connection.settimeout(None)
    except (OSError, LauncherError) as error:
        connection.close()
        if pidfd is not None:
            os.close(pidfd)
        if isinstance(error, LauncherError):
            raise
        if _lacks_engine_group(error, group_gid):
            raise _group_access_error(path, error) from error
        raise _fail_before_connection(
            CATEGORY_DAEMON_UNAVAILABLE,
            f"cannot connect to managed socket {str(path)!r}: {error}; check "
            f"{ENGINE_UNIT}.",
        ) from error
    return connection, pidfd, pid
