"""In-process contracts for the launcher's own refusal paths.

The end-to-end refusals in :mod:`test_codegraph_launcher_admission` drive the
installed launcher as a process, which cannot reproduce a denial that only an
LSM can raise or a peer UID other than the test account's. These tests import
the unsubstituted launcher modules and substitute the one seam each refusal
turns on, so the diagnostic itself is specified rather than the harness.

Run with::

    uv run pytest tests/test_codegraph_launcher_modules.py
"""

from __future__ import annotations

import errno
import importlib
import os
import pathlib
import pwd
import socket
import sys
import types

import pytest
from codegraph_launcher_test_installation import LAUNCHER_PATH

CATEGORY_DAEMON_UNAVAILABLE = "[codegraph-mcp-daemon-unavailable]"
CATEGORY_SOCKET_UNVERIFIED = "[codegraph-mcp-socket-unverified]"
CATEGORY_OUTSIDE_LODY_TREE = "[codegraph-mcp-outside-lody-tree]"
NO_CLIENT = "No CodeGraph client was started."


def _production_module(monkeypatch: pytest.MonkeyPatch, name: str) -> types.ModuleType:
    """Import one unsubstituted launcher module, isolated from other tests.

    The eviction is deliberately not recorded for restoration. ``delitem``
    would put the *previous* package and ``codegraph_mcp.common`` back at
    teardown while this test's submodules stayed cached, so the next test to
    load the launcher would hold one ``LauncherError`` class for the script and
    another inside ``socket_peer``, and its ``raises`` would never match. The
    fresh package imported here is the coherent set, so it is what must remain.
    """
    for cached in [key for key in sys.modules if key.startswith("codegraph_mcp")]:
        del sys.modules[cached]
    monkeypatch.syspath_prepend(str(LAUNCHER_PATH.parent))
    return importlib.import_module(f"codegraph_mcp.{name}")


def _refusing_socket(denial: OSError) -> types.SimpleNamespace:
    """Return a ``socket`` module stand-in whose ``connect`` raises *denial*.

    Parameters
    ----------
    denial : OSError
        Exception the stand-in connection raises in place of connecting.

    Returns
    -------
    types.SimpleNamespace
        Module-like object exposing only what the connect path uses.
    """

    class _DeniedConnection:
        """Record that a refused connection is still closed."""

        def __init__(self) -> None:
            """Start with the connection open."""
            self.closed = False

        def settimeout(self, _timeout: object) -> None:
            """Accept the timeout the launcher sets before connecting."""

        def connect(self, _address: str) -> None:
            """Raise the configured refusal."""
            raise denial

        def close(self) -> None:
            """Record the cleanup the error path must perform."""
            self.closed = True

    denied = _DeniedConnection()
    return types.SimpleNamespace(
        AF_UNIX=socket.AF_UNIX,
        SOCK_STREAM=socket.SOCK_STREAM,
        socket=lambda *_args: denied,
        connection=denied,
    )


def _open_refusing_connection(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, denial: OSError
) -> tuple[str, types.SimpleNamespace]:
    """Run the managed connect against *denial* and return its message.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Test directory holding the socket path's stand-in parent.
    monkeypatch : pytest.MonkeyPatch
        Patch handle for the connect path's seams.
    denial : OSError
        Refusal the stand-in ``connect`` raises.

    Returns
    -------
    tuple[str, types.SimpleNamespace]
        The refusal message and the socket stand-in, so a test can check that
        the connection was closed.
    """
    managed_engine = _production_module(monkeypatch, "managed_engine")
    socket_path = tmp_path / "cg-engine.sock"
    monkeypatch.setattr(managed_engine, "_socket_path", lambda: socket_path)
    monkeypatch.setattr(
        managed_engine, "_engine_identity", lambda: (os.getuid(), os.getgid())
    )
    monkeypatch.setattr(managed_engine, "_check_socket_file", lambda *_args: None)
    # Replace the module, not its attribute, so the stand-in is the only socket
    # the launcher can build and the real module stays untouched for other tests.
    stand_in = _refusing_socket(denial)
    monkeypatch.setattr(managed_engine, "socket", stand_in)
    with pytest.raises(managed_engine.LauncherError) as error:
        managed_engine._open_managed_connection()
    return str(error.value), stand_in


def test_a_policy_denial_at_connect_keeps_the_generic_diagnostic(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal this session's groups do not explain must stay generic.

    SELinux reports a denied ``connectto`` as ``EACCES``, the same errno a
    missing group produces, so the errno alone cannot choose the remedy. The
    test process already holds the shared group the launcher resolves, which is
    the position an operator of an enforcing host is in: a new login session
    would change nothing, so the message must keep the plain ``strerror`` and
    the unit to check instead of asking for one.
    """
    message, stand_in = _open_refusing_connection(
        tmp_path,
        monkeypatch,
        PermissionError(errno.EACCES, os.strerror(errno.EACCES)),
    )

    assert CATEGORY_DAEMON_UNAVAILABLE in message, message
    assert os.strerror(errno.EACCES) in message, (
        "the real strerror is the operator's only clue to a denial an ACL "
        "cannot explain"
    )
    assert "is not a member of group" not in message, (
        "the session already holds the group, so membership cannot be the cause"
    )
    assert NO_CLIENT in message, message
    assert stand_in.connection.closed, "a refused connection must be closed"


def test_other_errnos_keep_the_generic_diagnostic(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An errno that is not a permission denial never claims a missing group.

    ``connect`` can fail with a missing socket, a refused connection or a
    timeout. None of those is mended by joining a group, so the launcher must
    report the real error and the unit to check.
    """
    message, _stand_in = _open_refusing_connection(
        tmp_path,
        monkeypatch,
        ConnectionRefusedError(errno.ECONNREFUSED, os.strerror(errno.ECONNREFUSED)),
    )

    assert CATEGORY_DAEMON_UNAVAILABLE in message, message
    assert os.strerror(errno.ECONNREFUSED) in message, message
    assert "is not a member of group" not in message, message
    assert NO_CLIENT in message, message


def test_peer_under_another_uid_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A connected peer whose UID is not the engine's is refused.

    The socket file's owner is checked first, but a socket can be handed to
    another process after it is created, so the peer credentials are checked
    independently. The engine UID is set one above the test user's, so the
    peer at the other end of a socket pair is necessarily someone else.
    """
    socket_peer = _production_module(monkeypatch, "socket_peer")
    monkeypatch.setattr(
        socket_peer, "_engine_identity", lambda: (os.getuid() + 1, os.getgid())
    )
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    with left, right, pytest.raises(Exception, match="is not the engine user") as error:
        socket_peer._peer_credentials(left)
    assert CATEGORY_SOCKET_UNVERIFIED in str(error.value), str(error.value)


def test_socket_path_ignores_the_caller_environment(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The socket path cannot be redirected through ``XDG_RUNTIME_DIR``.

    The engine owns ``/run/codegraph``. A path derived from the caller's
    environment would let an agent point the client at a socket it controls.
    """
    socket_peer = _production_module(monkeypatch, "socket_peer")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "attacker"))
    assert socket_peer._socket_path() == pathlib.Path(
        "/run/codegraph/cg-engine.sock"
    ), "the fixed socket path must ignore XDG_RUNTIME_DIR"


def test_identity_query_ignores_the_caller_environment(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller cannot redirect the unit query through systemd's variables.

    The query is what binds the socket peer to the unit's ``MainPID`` and
    ``ControlGroup``, so the agent that launches the client must not be able
    to point ``systemctl`` at a bus it controls.
    """
    managed_engine = _production_module(monkeypatch, "managed_engine")
    for name in ("DBUS_SYSTEM_BUS_ADDRESS", "SYSTEMD_BUS_TIMEOUT", "XDG_RUNTIME_DIR"):
        monkeypatch.setenv(name, f"unix:path={tmp_path / 'attacker-bus'}")
    monkeypatch.setenv("PATH", str(tmp_path / "attacker-bin"))
    assert managed_engine._systemd_environment() == {
        "PATH": "/usr/bin:/bin",
        "LC_ALL": "C",
    }, "the systemctl query must not inherit any caller variable"


def test_missing_password_entry_is_a_diagnostic(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A UID with no password-database entry gets a stable refusal.

    Rootless containers often run an arbitrary UID. Without this the
    launcher would die with a ``KeyError`` traceback instead of a category.
    """
    lody_tree = _production_module(monkeypatch, "lody_tree")

    def no_entry(uid: int) -> pwd.struct_passwd:
        """Model a UID absent from the password database."""
        raise KeyError(uid)

    monkeypatch.setattr(lody_tree.pwd, "getpwuid", no_entry)
    with pytest.raises(Exception, match="no password database entry") as error:
        lody_tree._require_lody_subtree(tmp_path)
    assert CATEGORY_OUTSIDE_LODY_TREE in str(error.value), str(error.value)
    assert NO_CLIENT in str(error.value), str(error.value)


def test_a_policy_denial_inspecting_the_socket_keeps_the_generic_diagnostic(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A denial the session's own groups do not explain stays generic.

    SELinux reports a denied ``search`` as ``EACCES``, the errno a missing
    group also produces, so the socket's metadata check must confirm the
    session is outside the group before offering a new one. The test process
    holds the group the launcher resolves, so this refusal is one a new session
    could not mend.
    """
    socket_identity = _production_module(monkeypatch, "socket_identity")
    # Reuse the module instance the production code already holds; importing
    # ``common`` again would give the test a second class of the same name
    # that ``pytest.raises`` would never match.
    common = sys.modules["codegraph_mcp.common"]

    real_lstat = pathlib.Path.lstat
    socket_path = tmp_path / "cg-engine.sock"

    def _denied(path: pathlib.Path) -> os.stat_result:
        """Raise the policy denial for the socket path and nothing else."""
        # Patch the syscall, not the module helper: the handler under test is
        # inside ``_socket_metadata``, so replacing that helper would route the
        # denial around the very ``except`` this test specifies.
        if path == socket_path:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        return real_lstat(path)

    monkeypatch.setattr(pathlib.Path, "lstat", _denied)
    with pytest.raises(common.LauncherError) as error:
        socket_identity._check_socket_file(socket_path, os.getuid(), os.getgid())
    message = str(error.value)
    assert CATEGORY_DAEMON_UNAVAILABLE in message, message
    assert os.strerror(errno.EACCES) in message, message
    assert "is not a member of group" not in message, (
        "the session already holds the group, so membership cannot be the cause"
    )


def test_a_session_outside_the_shared_group_is_told_to_start_a_new_one(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session genuinely outside the group still gets the membership advice.

    This is the case the advice exists for: the role added the account to
    ``lody`` after the session started, so the process's group list does not
    carry it yet and only a new session can. The test passes a group this
    process does not hold, which is exactly what such a session looks like.
    """
    socket_identity = _production_module(monkeypatch, "socket_identity")
    common = sys.modules["codegraph_mcp.common"]
    missing_gid = _unheld_group_gid()

    real_lstat = pathlib.Path.lstat
    socket_path = tmp_path / "cg-engine.sock"

    def _denied(path: pathlib.Path) -> os.stat_result:
        """Raise the group refusal for the socket path and nothing else."""
        if path == socket_path:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        return real_lstat(path)

    monkeypatch.setattr(pathlib.Path, "lstat", _denied)
    with pytest.raises(common.LauncherError) as error:
        socket_identity._socket_metadata(socket_path, missing_gid)
    message = str(error.value)
    assert CATEGORY_DAEMON_UNAVAILABLE in message, message
    assert "is not a member of group" in message, (
        "a session outside the group must be told which group it lacks"
    )
    assert "new login session" in message, message


def _unheld_group_gid() -> int:
    """Return a group identifier the test process does not hold.

    Returns
    -------
    int
        One past the highest group this process holds, so it is outside the
        real and effective GIDs and every supplementary group. A process with
        no supplementary groups is normal, so the candidates are collected
        first rather than splatted into ``max``.
    """
    held = (os.getgid(), os.getegid(), *os.getgroups())
    return max(held) + 1
