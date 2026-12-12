"""Relay error-handling tests for the managed CodeGraph launcher.

Run with::

    uv run pytest tests/test_codegraph_launcher_relay.py
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import importlib.machinery
import importlib.util
import os
import pathlib
import signal
import socket
import struct
import sys
import types as types_mod
import typing as typ
import unittest.mock as mock  # ruff: ignore[manual-from-import] - module alias required by .rules/python-typing.md.

import pytest

LAUNCHER_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/codegraph-mcp"
)
CATEGORY_CONNECTION_LOST = "[codegraph-mcp-connection-lost]"
SIGNAL_SHUTDOWN_SOCKET_ERROR = "socket closed during signal shutdown"
STDOUT_ERROR_CASES = (
    "closed-client-pipe",
    "other-stdout-error",
)


@dataclasses.dataclass(frozen=True, slots=True)
class _StdoutErrorCase:
    """Expected status for one failure while writing relay output."""

    error: OSError
    expected_status: int
    should_report_failure: bool


STDOUT_ERRORS = (
    _StdoutErrorCase(BrokenPipeError(errno.EPIPE, "client closed stdout"), 0, False),
    _StdoutErrorCase(OSError(errno.EBADF, "invalid stdout descriptor"), 1, True),
)


class _LauncherModule(typ.Protocol):
    """Relay surface imported from the executable launcher."""

    sys: typ.Any
    LauncherError: type[BaseException]

    def main(self) -> int:
        """Run the launcher with monkeypatched connection boundaries."""

    def _peer_pidfd(self, connection: socket.socket) -> int | None:
        """Read and validate a Unix socket peer pidfd when available."""

    def _relay(self, connection: socket.socket) -> int:
        """Relay protocol bytes and return the client process status."""


def _launcher_module() -> _LauncherModule:
    """Load the isolated launcher module without retaining it in sys.modules."""
    loader = importlib.machinery.SourceFileLoader(
        "managed_codegraph_relay_test", str(LAUNCHER_PATH)
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None, (
        "The launcher must be importable for relay error testing."
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return typ.cast("_LauncherModule", module)


def test_peer_pidfd_rejects_and_closes_an_unrelated_descriptor() -> None:
    """A rejected descriptor returned by the kernel is closed immediately."""
    launcher = _launcher_module()
    read_fd, write_fd = os.pipe()

    class _SocketWithPipePidfd:
        """Return a live pipe descriptor as an invalid peer pidfd result."""

        def __init__(self) -> None:
            """Give the launcher a descriptor whose ownership it receives."""
            self.pidfd = os.dup(read_fd)

        def getsockopt(self, _level: int, _option: int, _length: int) -> bytes:
            """Expose the pipe descriptor as the option response."""
            return struct.pack("i", self.pidfd)

    fake_socket = _SocketWithPipePidfd()
    try:
        with pytest.raises(launcher.LauncherError, match="not a pidfd"):
            launcher._peer_pidfd(typ.cast("socket.socket", fake_socket))
        os.fstat(read_fd)
        with pytest.raises(OSError, match="Bad file descriptor") as error:
            os.fstat(fake_socket.pidfd)
        assert error.value.errno == errno.EBADF, (
            "The rejected peer descriptor should be closed with EBADF."
        )
    finally:
        with contextlib.suppress(OSError):
            os.close(fake_socket.pidfd)
        os.close(read_fd)
        os.close(write_fd)


@pytest.mark.parametrize(
    "case",
    STDOUT_ERRORS,
    ids=STDOUT_ERROR_CASES,
)
def test_relay_distinguishes_closed_stdout_from_write_errors(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    case: _StdoutErrorCase,
) -> None:
    """Only a closed client pipe is a successful relay shutdown."""
    launcher = _launcher_module()
    relay_module = importlib.import_module("codegraph_mcp.relay")
    input_fd, closed_write_fd = os.pipe()
    os.close(closed_write_fd)
    stdin = os.fdopen(input_fd, "rb")
    client, peer = socket.socketpair()

    def fail_stdout(_descriptor: int, _data: bytes) -> None:
        """Raise the parametrized error as if stdout rejected relay bytes."""
        raise case.error

    monkeypatch.setattr(launcher.sys, "stdin", stdin)
    monkeypatch.setattr(
        launcher.sys,
        "stdout",
        types_mod.SimpleNamespace(fileno=lambda: 1),
    )
    monkeypatch.setattr(relay_module, "_write_all", fail_stdout)
    peer.sendall(b"fixture response")
    try:
        assert launcher._relay(client) == case.expected_status, (
            "relay stdout failures must map to their documented process status"
        )
        stderr = capsys.readouterr().err
        assert (CATEGORY_CONNECTION_LOST in stderr) is case.should_report_failure, (
            stderr
        )
    finally:
        stdin.close()
        client.close()
        peer.close()


def test_signal_during_attach_send_returns_signal_status(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A signal arriving during attach must not look like a daemon failure."""
    launcher = _launcher_module()
    relay_context = types_mod.SimpleNamespace(
        active_socket=None,
        received_signal=None,
    )
    connection = mock.Mock()

    def signal_then_fail(_attach: bytes) -> None:
        """Simulate the signal handler closing the socket during sendall."""
        relay_context.received_signal = signal.SIGTERM
        raise BrokenPipeError(SIGNAL_SHUTDOWN_SOCKET_ERROR)

    connection.sendall.side_effect = signal_then_fail
    monkeypatch.setenv("CODEGRAPH_ENGINE", "1")
    monkeypatch.setattr(launcher.sys, "argv", ["codegraph-mcp"])
    monkeypatch.setattr(launcher, "_new_relay_context", lambda: relay_context)
    monkeypatch.setattr(launcher, "_install_signal_handlers", lambda _context: None)
    monkeypatch.setattr(launcher, "_parse_arguments", lambda _arguments: [])
    monkeypatch.setattr(
        launcher,
        "_resolve_workspace",
        lambda _arguments: pathlib.Path("/worktree"),
    )
    monkeypatch.setattr(launcher, "_enter_workspace", lambda _workspace: None)
    monkeypatch.setattr(launcher, "_require_engine_version", lambda: None)
    monkeypatch.setattr(
        launcher,
        "_open_managed_connection",
        lambda: (connection, None, 12345),
    )
    peer_pids: list[int] = []

    def record_peer(peer_pid: int) -> None:
        """Record the authenticated peer handed to the catalogue guard."""
        peer_pids.append(peer_pid)

    monkeypatch.setattr(launcher, "_require_catalogue_access_for_peer", record_peer)

    assert launcher.main() == 128 + signal.SIGTERM, (
        "The attach should exit with the received SIGTERM status."
    )
    assert peer_pids == [12345], (
        "the guard must inspect the PID authenticated from the socket peer"
    )
    assert not capsys.readouterr().err, (
        "A requested signal must not be reported as a lost daemon connection."
    )
    connection.close.assert_called_once()
    assert relay_context.active_socket is None, (
        "Signal shutdown must clear the relay's active socket."
    )
