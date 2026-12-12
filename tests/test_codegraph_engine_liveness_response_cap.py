"""The liveness probe's response cap, over real sockets and controlled reads.

A healthy ``initialize`` reply is a few hundred bytes, so the probe rejects any
line from the engine longer than ``exchange.MAX_RESPONSE_BYTES``, complete or
not. These tests shrink the cap to keep the payloads small. The real-socket
cases send each reply in one write; the controlled-read cases fix exactly
which read ends the line, which a real socket cannot guarantee.

Run with::

    make test
"""

from __future__ import annotations

import json
import time
import typing as typ

import pytest
from codegraph_liveness_support import liveness_module, scripted_engine

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import socket

exchange = liveness_module("exchange")

WORKSPACE = "/opt/codegraph/liveness-probe"
SHORT_TIMEOUT = 0.5
INITIALIZE_RESULT = {
    "jsonrpc": "2.0",
    "id": 1,
    "result": {"serverInfo": {"name": "codegraph"}},
}


def test_an_unbounded_reply_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """A reply that never ends its line cannot make the check buffer forever."""
    monkeypatch.setattr(exchange, "MAX_RESPONSE_BYTES", 1024)

    def flood(connection: socket.socket, _frames: list[dict[str, object]]) -> None:
        """Send more than the cap without a newline."""
        connection.sendall(b"x" * 4096)

    with scripted_engine(flood) as engine:
        assert (
            exchange.probe_once(engine.path, WORKSPACE, SHORT_TIMEOUT)
            == exchange.INVALID_RESPONSE
        ), "an unterminated flood must be cut off as invalid"


SMALL_CAP = 1024


def _reply_of_length(length: int) -> bytes:
    """Encode a valid ``initialize`` reply padded to exactly ``length`` bytes.

    Returns
    -------
    bytes
        The reply line, without its newline.
    """
    empty = {**INITIALIZE_RESULT, "result": {"pad": ""}}
    padding = length - len(json.dumps(empty).encode())
    reply = json.dumps({**INITIALIZE_RESULT, "result": {"pad": "x" * padding}})
    assert len(reply.encode()) == length, "the padded reply must be the length asked"
    return reply.encode()


@pytest.mark.parametrize(
    ("length", "category"),
    [
        (SMALL_CAP, None),
        (SMALL_CAP + 1, exchange.INVALID_RESPONSE),
        (SMALL_CAP * 4, exchange.INVALID_RESPONSE),
    ],
    ids=["at-cap", "one-over-cap", "far-over-cap"],
)
def test_a_complete_reply_over_the_cap_is_invalid(
    monkeypatch: pytest.MonkeyPatch, length: int, category: str | None
) -> None:
    """Over a real socket, a valid reply is accepted up to the cap only."""
    monkeypatch.setattr(exchange, "MAX_RESPONSE_BYTES", SMALL_CAP)
    script = _answer_with_bytes(_reply_of_length(length) + b"\n")

    with scripted_engine(script) as engine:
        assert exchange.probe_once(engine.path, WORKSPACE, SHORT_TIMEOUT) == category, (
            "a reply line must be judged by its length before its content"
        )


def _answer_with_bytes(
    payload: bytes,
) -> cabc.Callable[[socket.socket, list[dict[str, object]]], None]:
    """Build a script that sends ``payload`` verbatim.

    Returns
    -------
    Callable
        The engine script.
    """

    def script(connection: socket.socket, _frames: list[dict[str, object]]) -> None:
        """Send the payload."""
        connection.sendall(payload)

    return script


class _ScriptedReads:
    """A connection whose reads return fixed chunks, then end the stream."""

    def __init__(self, chunks: list[bytes]) -> None:
        """Hold ``chunks`` for successive reads."""
        self._chunks = list(chunks)

    def settimeout(self, _timeout: float) -> None:
        """Accept the per-read timeout; scripted reads never block."""

    def recv(self, _size: int) -> bytes:
        """Return the next chunk, or ``b""`` once they are spent.

        Returns
        -------
        bytes
            The next scripted chunk.
        """
        return self._chunks.pop(0) if self._chunks else b""


def _split_reads(length: int, first: int) -> list[bytes]:
    """Split a padded reply into a read of ``first`` bytes and a final one.

    Returns
    -------
    list[bytes]
        The two reads; only the final one carries the newline.
    """
    line = _reply_of_length(length) + b"\n"
    return [line[:first], line[first:]]


@pytest.mark.parametrize(
    ("chunks", "category"),
    [
        ([_reply_of_length(SMALL_CAP) + b"\n"], None),
        (_split_reads(SMALL_CAP, SMALL_CAP - 24), None),
        ([_reply_of_length(SMALL_CAP + 1) + b"\n"], exchange.INVALID_RESPONSE),
        (_split_reads(SMALL_CAP + 1, SMALL_CAP - 24), exchange.INVALID_RESPONSE),
    ],
    ids=[
        "at-cap-one-read",
        "at-cap-newline-in-final-read",
        "over-cap-one-read",
        "crosses-cap-in-final-read",
    ],
)
def test_the_cap_holds_whichever_read_ends_the_line(
    monkeypatch: pytest.MonkeyPatch, chunks: list[bytes], category: str | None
) -> None:
    """Controlled reads pin where each line ends relative to the cap.

    In the crossing case the first read stays under the cap, so only the
    complete-line check can reject the reply its final read completes.
    """
    monkeypatch.setattr(exchange, "MAX_RESPONSE_BYTES", SMALL_CAP)
    connection = typ.cast("socket.socket", _ScriptedReads(chunks))

    verdict = exchange._await_initialize(connection, time.monotonic() + SHORT_TIMEOUT)

    assert verdict == category, "the cap must apply to the line, not to each read"
