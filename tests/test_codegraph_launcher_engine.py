"""Behavioural checks for the harmless CodeGraph engine stand-in.

Run with::

    uv run pytest tests/test_codegraph_launcher_engine.py
"""

from __future__ import annotations

import pathlib
import socket

import pytest
from codegraph_launcher_engine_utils import (
    start_stand_in_engine,
    stop_stand_in_engine,
)
from codegraph_launcher_test_utils import (
    create_launcher_harness,
    read_engine_events,
    wait_until,
)


@pytest.mark.parametrize(
    "attach_frame",
    [
        pytest.param(b"[]\n", id="top-level-array"),
        pytest.param(b'{"cg_attach": []}\n', id="non-object-cg-attach"),
    ],
)
def test_stand_in_records_malformed_attach_frames(
    tmp_path: pathlib.Path,
    attach_frame: bytes,
) -> None:
    """Malformed peer frames are rejected without killing the stand-in."""
    harness = create_launcher_harness(tmp_path / "fixture")
    engine = start_stand_in_engine(harness)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(str(harness.socket))
            client.sendall(attach_frame)

        assert wait_until(
            lambda: any(
                event["event"] == "invalid-attach"
                for event in read_engine_events(harness)
            )
        ), "Malformed attach frames must be recorded by the stand-in."
        assert engine.poll() is None, "Malformed input must not kill the engine."
    finally:
        stop_stand_in_engine(engine)


@pytest.mark.parametrize(
    "request_line",
    [
        pytest.param(b"[]\n", id="array"),
        pytest.param(b'"text"\n', id="string"),
        pytest.param(b"42\n", id="number"),
        pytest.param(b"null\n", id="null"),
    ],
)
def test_non_object_jsonrpc_requests_do_not_drop_the_connection(
    tmp_path: pathlib.Path,
    request_line: bytes,
) -> None:
    """Skip non-object messages and keep serving the next request."""
    harness = create_launcher_harness(tmp_path / "fixture")
    engine = start_stand_in_engine(harness)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(harness.socket))
            client.sendall(
                b'{"cg_attach":{"workspace":"/fixture"}}\n'
                + request_line
                + b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
            )
            with client.makefile("rb") as response_stream:
                response = response_stream.readline()

        assert response == b'{"jsonrpc":"2.0","id":1,"result":{"fixture":true}}\n', (
            "The stand-in must serve valid requests after ignoring non-object JSON."
        )
        assert engine.poll() is None, "A malformed request must not kill the engine."
    finally:
        stop_stand_in_engine(engine)


def test_stand_in_withholds_answers_while_the_harness_marker_exists(
    tmp_path: pathlib.Path,
) -> None:
    """Read the unresponsive marker from the isolated harness, not the host."""
    harness = create_launcher_harness(tmp_path / "fixture")
    (harness.root / "fixture-unresponsive").write_text("", encoding="utf-8")
    engine = start_stand_in_engine(harness)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            client.connect(str(harness.socket))
            client.sendall(
                b'{"cg_attach":{"workspace":"/fixture"}}\n'
                b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
            )
            with client.makefile("rb") as response_stream:
                with pytest.raises(TimeoutError):
                    response_stream.readline()

        assert engine.poll() is None, (
            "The unresponsive marker must not kill the stand-in."
        )
        assert any(
            event["event"] == "unresponsive" for event in read_engine_events(harness)
        ), "The stand-in must record that it withheld every answer."
    finally:
        stop_stand_in_engine(engine)
