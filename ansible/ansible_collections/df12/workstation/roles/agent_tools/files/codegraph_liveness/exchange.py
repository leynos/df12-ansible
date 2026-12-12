"""The MCP exchange the liveness check makes with the CodeGraph engine.

A client's first exchange with the engine is a ``cg_attach`` frame naming its
workspace, then an MCP ``initialize`` request. :func:`probe_once` makes exactly
that exchange against a fixed probe workspace, so a passing probe means a real
agent session would have started too.

Failures are reported as a closed vocabulary of categories, never as free-form
error text, because they are logged as the reason for a restart.
"""

from __future__ import annotations

import json
import socket
import time

SOCKET_UNAVAILABLE = "socket-unavailable"
INITIALIZE_TIMEOUT = "initialize-timeout"
DISCONNECTED = "disconnected"
INVALID_RESPONSE = "invalid-response"

# A healthy `initialize` reply is a few hundred bytes. The cap bounds what a
# misbehaving engine can make the root-run check buffer, and applies to every
# line: one that ends inside the read that crossed the cap is still rejected.
MAX_RESPONSE_BYTES = 1 << 20
INITIALIZE_ID = 1
# Internal only: a line that is neither the reply nor a failure, such as a
# notification sent before it. It is never logged.
UNRELATED = "unrelated"


def _initialize_frames(workspace: str) -> bytes:
    """Encode the attach frame and ``initialize`` request a client sends first.

    Returns
    -------
    bytes
        Both frames, each JSON-encoded on its own newline-terminated line.
    """
    attach = {"cg_attach": {"workspace": workspace}}
    initialize = {
        "jsonrpc": "2.0",
        "id": INITIALIZE_ID,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "codegraph-engine-liveness", "version": "1"},
        },
    }
    return b"".join(
        json.dumps(frame).encode() + b"\n" for frame in (attach, initialize)
    )


def _classify_line(line: bytes) -> str | None:
    """Classify one received line from the engine.

    Returns
    -------
    str | None
        ``None`` for a successful ``initialize`` result, :data:`UNRELATED` for
        any other message, or a failure category. A line longer than
        :data:`MAX_RESPONSE_BYTES` is an invalid response whatever it holds.
    """
    if len(line) > MAX_RESPONSE_BYTES:
        return INVALID_RESPONSE
    try:
        message = json.loads(line)
    # Nesting too deep for the decoder raises RecursionError, which is not a
    # ValueError; a line under the cap can still trigger it.
    except (ValueError, RecursionError):
        return INVALID_RESPONSE
    if not isinstance(message, dict) or message.get("id") != INITIALIZE_ID:
        return UNRELATED
    return None if isinstance(message.get("result"), dict) else INVALID_RESPONSE


def _await_initialize(connection: socket.socket, deadline: float) -> str | None:
    """Read until the ``initialize`` reply, a failure, or the deadline.

    Returns
    -------
    str | None
        ``None`` once the engine answers ``initialize``, else a category.
    """
    buffer = b""
    while (remaining := deadline - time.monotonic()) > 0:
        chunk = _receive(connection, remaining)
        if isinstance(chunk, str):
            return chunk
        *lines, buffer = (buffer + chunk).split(b"\n")
        verdict = _first_verdict(lines)
        if verdict != UNRELATED:
            return verdict
        if len(buffer) > MAX_RESPONSE_BYTES:
            return INVALID_RESPONSE
    return INITIALIZE_TIMEOUT


def _receive(connection: socket.socket, remaining: float) -> bytes | str:
    """Receive the next chunk within ``remaining`` seconds.

    Returns
    -------
    bytes | str
        The non-empty chunk, or the failure category that ended the read.
    """
    connection.settimeout(remaining)
    try:
        chunk = connection.recv(65536)
    except TimeoutError:
        return INITIALIZE_TIMEOUT
    except OSError:
        return DISCONNECTED
    return chunk or DISCONNECTED


def _first_verdict(lines: list[bytes]) -> str | None:
    """Return the first decisive verdict among complete lines.

    Returns
    -------
    str | None
        ``None`` or a failure category from the first line that decides the
        probe, or :data:`UNRELATED` when no line does.
    """
    verdicts = (_classify_line(line) for line in lines if line)
    return next((v for v in verdicts if v != UNRELATED), UNRELATED)


def probe_once(socket_path: str, workspace: str, timeout: float) -> str | None:
    """Attach the probe workspace and wait for one ``initialize`` reply.

    Parameters
    ----------
    socket_path : str
        The engine's Unix socket.
    workspace : str
        The probe workspace the attach frame names.
    timeout : float
        Seconds allowed for the whole exchange, connection included.

    Returns
    -------
    str | None
        ``None`` when the engine answered, otherwise a failure category.
    """
    deadline = time.monotonic() + timeout
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        try:
            connection.connect(socket_path)
        except TimeoutError:
            return INITIALIZE_TIMEOUT
        except OSError:
            return SOCKET_UNAVAILABLE
        try:
            connection.sendall(_initialize_frames(workspace))
        except TimeoutError:
            return INITIALIZE_TIMEOUT
        except OSError:
            return DISCONNECTED
        return _await_initialize(connection, deadline)
