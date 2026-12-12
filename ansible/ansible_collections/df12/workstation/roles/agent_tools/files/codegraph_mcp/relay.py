"""Byte-exact stdio relay for an already verified managed connection."""

from __future__ import annotations

import contextlib
import dataclasses
import os
import signal
import socket
import sys
import threading

from .common import BROKEN_PIPE_MESSAGE, CATEGORY_CONNECTION_LOST


@dataclasses.dataclass(slots=True)
class _RelayContext:
    """Process-boundary state shared by signal handling and the relay."""

    stdin_fd: int
    stdout_fd: int
    active_socket: socket.socket | None = None
    received_signal: int | None = None


def _new_relay_context() -> _RelayContext:
    """Capture the stdio descriptors used by the command-line relay.

    Returns
    -------
    _RelayContext
        Process-local relay state initialized from standard input and output.
    """
    return _RelayContext(sys.stdin.fileno(), sys.stdout.fileno())


def _write_all(descriptor: int, data: bytes) -> None:
    """Write every byte to a raw file descriptor.

    Raises
    ------
    BrokenPipeError
        If the descriptor reports a successful zero-byte write.
    """
    view = memoryview(data)
    while view:
        written = os.write(descriptor, view)
        if written == 0:
            raise BrokenPipeError(BROKEN_PIPE_MESSAGE)
        view = view[written:]


def _send_stdin(
    context: _RelayContext,
    connection: socket.socket,
    stdin_finished: threading.Event,
    relay_error: list[OSError],
) -> None:
    """Forward raw stdin bytes and half-close the socket on EOF."""
    try:
        while context.received_signal is None:
            data = os.read(context.stdin_fd, 65536)
            if not data:
                stdin_finished.set()
                connection.shutdown(socket.SHUT_WR)
                return
            connection.sendall(data)
    except OSError as error:
        relay_error.append(error)
        with contextlib.suppress(OSError):
            connection.shutdown(socket.SHUT_RDWR)


def _connection_lost_status(message: str) -> int:
    """Report a relay failure on stderr and return its non-zero status.

    Returns
    -------
    int
        Non-zero connection-failure status.
    """
    print(f"{CATEGORY_CONNECTION_LOST} {message}", file=sys.stderr)
    return 1


def _socket_eof_status(
    context: _RelayContext,
    stdin_finished: threading.Event,
    relay_error: list[OSError],
) -> int:
    """Classify socket EOF as orderly shutdown or an unexpected disconnect.

    Returns
    -------
    int
        Relay status for a signal, orderly shutdown or lost connection.
    """
    if context.received_signal is not None:
        return 128 + context.received_signal
    if stdin_finished.is_set():
        return 0
    detail = str(relay_error[0]) if relay_error else "peer closed the socket"
    return _connection_lost_status(
        f"managed daemon disconnected before stdin reached EOF: {detail}."
    )


def _write_socket_response(context: _RelayContext, data: bytes) -> int | None:
    """Write one raw response chunk or return its terminal exit status.

    Returns
    -------
    int | None
        Terminal status for a closed output or ``None`` after a full write.
    """
    try:
        _write_all(context.stdout_fd, data)
    except BrokenPipeError:
        return 0
    except OSError as error:
        return _connection_lost_status(f"cannot write MCP stdout: {error}.")
    return None


def _receive_socket(
    context: _RelayContext,
    connection: socket.socket,
    stdin_finished: threading.Event,
    relay_error: list[OSError],
) -> int:
    """Drain raw engine bytes until EOF, a signal, or a transport failure.

    Returns
    -------
    int
        Relay status.
    """
    while context.received_signal is None:
        try:
            data = connection.recv(65536)
        except OSError as error:
            if context.received_signal is not None:
                return 128 + context.received_signal
            return _connection_lost_status(
                f"managed daemon connection failed: {error}."
            )
        if not data:
            return _socket_eof_status(context, stdin_finished, relay_error)
        terminal_status = _write_socket_response(context, data)
        if terminal_status is not None:
            return terminal_status
    return 128 + context.received_signal


def _relay(connection: socket.socket, context: _RelayContext | None = None) -> int:
    """Relay stdio and socket bytes without transforming MCP frames.

    Returns
    -------
    int
        Exit status, with zero on orderly stdin EOF and a non-zero status on
        an unexpected daemon disconnect.
    """
    selected_context = context or _new_relay_context()
    stdin_finished = threading.Event()
    relay_error: list[OSError] = []
    sender = threading.Thread(
        target=_send_stdin,
        args=(selected_context, connection, stdin_finished, relay_error),
        name="codegraph-stdin",
        daemon=True,
    )
    sender.start()
    return _receive_socket(selected_context, connection, stdin_finished, relay_error)


def _install_signal_handlers(context: _RelayContext) -> None:
    """Install handlers that shut down this command's relay context."""

    def handle_signal(signum: int, _frame: object) -> None:
        """Wake the relay or exit if termination precedes socket setup.

        Raises
        ------
        SystemExit
            If a termination signal arrives before the managed socket is set.
        """
        context.received_signal = signum
        if context.active_socket is None:
            raise SystemExit(128 + signum)
        with contextlib.suppress(OSError):
            context.active_socket.shutdown(socket.SHUT_RDWR)

    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, handle_signal)
