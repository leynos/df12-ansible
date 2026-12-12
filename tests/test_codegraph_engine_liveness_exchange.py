"""The liveness check's MCP exchange, restart history and entry script.

:func:`codegraph_liveness.exchange.probe_once` is exercised against a scripted
engine on a real Unix socket, because the failure it exists to detect is a
process that accepts connections but never answers. The response cap has its
own module, ``tests/test_codegraph_engine_liveness_response_cap.py``. The
restart history file is checked against damaged, unreadable and unwritable
files, and the entry script against isolated mode.

Run with::

    make test
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import typing as typ

import pytest
from codegraph_liveness_support import ENTRY_SCRIPT, liveness_module, scripted_engine

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

budget = liveness_module("budget")
exchange = liveness_module("exchange")
policy = liveness_module("policy")

WORKSPACE = "/opt/codegraph/liveness-probe"
SHORT_TIMEOUT = 0.5
INITIALIZE_RESULT = {
    "jsonrpc": "2.0",
    "id": 1,
    "result": {"serverInfo": {"name": "codegraph"}},
}


def _send(connection: socket.socket, *messages: object) -> None:
    """Send each message as one newline-terminated JSON line."""
    for message in messages:
        connection.sendall(json.dumps(message).encode() + b"\n")


def _answer(connection: socket.socket, _frames: list[dict[str, object]]) -> None:
    """Answer like a healthy engine: a notification, then the reply."""
    _send(
        connection,
        {"jsonrpc": "2.0", "method": "notifications/message"},
        INITIALIZE_RESULT,
    )


def _stay_silent(connection: socket.socket, _frames: list[dict[str, object]]) -> None:
    """Hold the connection open without answering, as the wedged engine did."""
    connection.settimeout(SHORT_TIMEOUT * 4)
    while True:
        try:
            if not connection.recv(1):
                return
        except TimeoutError:
            return


def _hang_up(_connection: socket.socket, _frames: list[dict[str, object]]) -> None:
    """Close the connection after reading the client's frames."""


def _answer_with(
    *messages: object,
) -> cabc.Callable[[socket.socket, list[dict[str, object]]], None]:
    """Build a script that sends exactly ``messages``.

    Returns
    -------
    Callable
        The engine script.
    """

    def script(connection: socket.socket, _frames: list[dict[str, object]]) -> None:
        """Send the scripted messages."""
        _send(connection, *messages)

    return script


def test_a_healthy_engine_answers_the_attach_and_initialize_exchange() -> None:
    """The probe sends a client's first frames and accepts the reply."""
    with scripted_engine(_answer) as engine:
        assert exchange.probe_once(engine.path, WORKSPACE, SHORT_TIMEOUT * 4) is None, (
            "a healthy engine's reply must pass the probe"
        )
    attach, initialize = engine.frames
    assert attach == {"cg_attach": {"workspace": WORKSPACE}}, (
        "the first frame must attach the probe workspace"
    )
    assert initialize["method"] == "initialize", (
        "the second frame must be an initialize request"
    )
    assert initialize["id"] == 1, "the initialize request must carry the expected id"


@pytest.mark.parametrize(
    ("script", "category"),
    [
        (_stay_silent, exchange.INITIALIZE_TIMEOUT),
        (_hang_up, exchange.DISCONNECTED),
        (
            _answer_with({"jsonrpc": "2.0", "id": 1, "error": {"code": -1}}),
            exchange.INVALID_RESPONSE,
        ),
        (
            _answer_with({"jsonrpc": "2.0", "id": 1, "result": "ok"}),
            exchange.INVALID_RESPONSE,
        ),
    ],
    ids=["silent", "hung-up", "error-reply", "non-object-result"],
)
def test_an_engine_that_does_not_answer_properly_fails_the_probe(
    script: cabc.Callable[[socket.socket, list[dict[str, object]]], None], category: str
) -> None:
    """Each way of not answering maps to one fixed failure category."""
    with scripted_engine(script) as engine:
        assert exchange.probe_once(engine.path, WORKSPACE, SHORT_TIMEOUT) == category, (
            "each way of not answering must map to its category"
        )


def test_an_undecodable_line_fails_the_probe() -> None:
    """Bytes that are not JSON are an invalid response, not an answer."""

    def garble(connection: socket.socket, _frames: list[dict[str, object]]) -> None:
        """Send one line that is not JSON."""
        connection.sendall(b"not json\n")

    with scripted_engine(garble) as engine:
        assert (
            exchange.probe_once(engine.path, WORKSPACE, SHORT_TIMEOUT)
            == exchange.INVALID_RESPONSE
        ), "an undecodable line must be an invalid response"


def test_a_deeply_nested_line_fails_the_probe() -> None:
    """Nesting too deep to decode is an invalid response, not a crash.

    The line is far under the response cap, but decoding it exhausts the
    interpreter's recursion limit, which ``json`` reports as a
    ``RecursionError`` rather than a ``ValueError``.
    """

    def nest(connection: socket.socket, _frames: list[dict[str, object]]) -> None:
        """Send one line of 100,000 opening brackets."""
        connection.sendall(b"[" * 100_000 + b"\n")

    with scripted_engine(nest) as engine:
        assert (
            exchange.probe_once(engine.path, WORKSPACE, SHORT_TIMEOUT)
            == exchange.INVALID_RESPONSE
        ), "an undecodably deep line must be an invalid response"


def test_a_missing_socket_is_unavailable(tmp_path: pathlib.Path) -> None:
    """No listener at the path reports the socket, not a timeout."""
    missing = str(tmp_path / "absent.sock")
    assert (
        exchange.probe_once(missing, WORKSPACE, SHORT_TIMEOUT)
        == exchange.SOCKET_UNAVAILABLE
    ), "a missing socket must report the socket, not a timeout"


def test_the_probe_is_bounded_by_its_timeout() -> None:
    """A silent engine is abandoned at the deadline, not after it.

    The probe runs on its own thread so a hung probe fails the test instead of
    hanging it, and completion is awaited inside the ``with`` block, so the
    stand-in engine's teardown is not part of the measured window.
    """
    finished = threading.Event()
    verdicts: list[str | None] = []

    with scripted_engine(_stay_silent) as engine:

        def probe() -> None:
            """Probe the silent engine and record completion."""
            verdicts.append(exchange.probe_once(engine.path, WORKSPACE, SHORT_TIMEOUT))
            finished.set()

        threading.Thread(target=probe, daemon=True).start()
        assert finished.wait(SHORT_TIMEOUT * 4), "the probe outlived its timeout"
    assert verdicts == [exchange.INITIALIZE_TIMEOUT], (
        "a silent engine must time out the probe"
    )


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b"[]",
        b'{"restarts": "soon"}',
        b'{"other": []}',
        b"\xff\xfe",
        b'{"restarts": [1' + b"0" * 400 + b"]}",
        b'{"restarts": [1e400]}',
        b'{"restarts": [NaN]}',
        b'{"restarts": [-Infinity]}',
        b"[" * 100_000,
    ],
    ids=[
        "empty",
        "garbage",
        "list",
        "wrong-type",
        "wrong-key",
        "invalid-utf8",
        "oversized-integer",
        "infinite",
        "nan",
        "negative-infinite",
        "deeply-nested",
    ],
)
def test_a_damaged_history_is_reported_as_damaged(
    tmp_path: pathlib.Path, content: bytes
) -> None:
    """A file that does not hold a history yields no restarts and says why."""
    path = tmp_path / "restarts.json"
    path.write_bytes(content)
    assert budget.load_history(path) == policy.HistoryRead(
        [], policy.HistoryProblem.DAMAGED
    ), "a damaged history must read as empty and be named damaged"


def test_an_unreadable_history_is_reported_as_unreadable(
    tmp_path: pathlib.Path,
) -> None:
    """A path that cannot be read is a different problem from bad content."""
    assert budget.load_history(tmp_path) == policy.HistoryRead(
        [], policy.HistoryProblem.UNREADABLE
    ), "a history that cannot be read must be named unreadable"


def test_history_round_trips_and_ignores_non_numbers(tmp_path: pathlib.Path) -> None:
    """Saved stamps load back; stray non-numeric entries are dropped."""
    store = budget.FileHistory(tmp_path / "restarts.json")
    assert store.save([1.0, 2.5]), "a writable history must save"
    assert store.load() == policy.HistoryRead([1.0, 2.5], None), (
        "saved restarts must load back unchanged"
    )
    store.path.write_text('{"restarts": [3, "x", null, true, 4.5]}', encoding="utf-8")
    assert store.load() == policy.HistoryRead([3.0, 4.5], None), (
        "non-numeric entries must be dropped"
    )
    assert budget.load_history(tmp_path / "absent.json") == policy.HistoryRead(
        [], None
    ), "a missing history must read as empty, with no problem"


def test_an_unwritable_history_reports_failure(tmp_path: pathlib.Path) -> None:
    """A write that cannot land returns ``False`` instead of raising."""
    missing_directory = tmp_path / "absent" / "restarts.json"
    assert not budget.save_history(missing_directory, [1.0]), (
        "a history that cannot be written must report failure"
    )


def test_the_entry_script_finds_its_package_in_isolated_mode() -> None:
    """``python3 -I`` ignores the script directory; the script adds it itself."""
    completed = subprocess.run(
        [sys.executable, "-I", str(ENTRY_SCRIPT), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "--restart-window" in completed.stdout, (
        "the help text must come from the package the script imported"
    )
