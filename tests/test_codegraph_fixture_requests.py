"""Contracts for the CodeGraph fixture's request handling and allocation.

The engine stand-in answers fixture requests and can drive itself past a memory
ceiling on one armed request. These tests pin the two behaviours the OOM
recovery experiment depends on: a re-index that fails keeps the text already
published on the connection, and the one-shot allocation consumes its marker,
touches every page of every retained chunk, and ends at the cap with a
distinctive status when the kernel does not kill it first.

Run with::

    uv run pytest tests/test_codegraph_fixture_requests.py
"""

from __future__ import annotations

import pathlib
import time
import typing as typ
import weakref
from collections import UserList

import pytest
from codegraph_fixture_modules import load_fixture_module


class _TrackedChunks(UserList[bytearray]):
    """A chunk list the lifetime check can weakly reference."""


class _CapReachedError(Exception):
    """Carry the fixture's cap exit status out of the allocation loop."""

    def __init__(self, status: int) -> None:
        """Store the status the fixture would have exited with."""
        super().__init__(status)
        self.status = status


def test_allocate_trigger_is_inert_without_an_armed_marker(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An allocate request without the marker must not allocate or exit.

    The marker is the one-shot arm, so a stray request after a restart cannot
    drive the engine into its ceiling again. The test passes when the helper
    reports it was not armed and records nothing.
    """
    requests = load_fixture_module("codegraph_fixture_requests")
    monkeypatch.setattr(requests, "OOM_TRIGGER_MARKER", tmp_path / "not-armed")

    def refuse_allocation(_deadline: float) -> tuple[list[bytearray], int]:
        """Fail the test if an unarmed request allocates anything."""
        pytest.fail("an unarmed allocate request must not allocate")

    def refuse_exit(_status: int) -> None:
        """Fail the test if an unarmed request ends the process."""
        pytest.fail("an unarmed allocate request must not exit the process")

    records: list[dict[str, object]] = []
    monkeypatch.setattr(requests, "_allocate_until", refuse_allocation)
    monkeypatch.setattr(requests.os, "_exit", refuse_exit)

    armed = requests._exhaust_memory(
        tmp_path / "events.jsonl",
        lambda _path, event: records.append(event),
    )

    assert armed is False, "an unarmed allocate request must return to its caller"
    assert not records, f"an unarmed request must record no allocation: {records!r}"


def test_allocate_trigger_consumes_the_marker_and_exits_at_the_cap(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An armed trigger is one-shot, page-touched, and bounded.

    Reaching the cap is a failed experiment, so it must end the process with a
    distinctive status rather than hang the gate. The test shrinks the chunk
    and cap, replaces `os._exit` with an exception, and checks the marker was
    consumed before the allocation and both fixture events were recorded.
    """
    requests = load_fixture_module("codegraph_fixture_requests")
    marker = tmp_path / "armed"
    marker.write_text("", encoding="utf-8")
    records: list[dict[str, object]] = []
    allocated: dict[str, object] = {}
    chunk_refs: list[weakref.ref[_TrackedChunks]] = []
    real_allocate = requests._allocate_until

    def spy_allocate(deadline: float) -> tuple[list[bytearray], int]:
        """Wrap the real allocation and hold only a weak reference to it."""
        allocated["marker_present"] = marker.exists()
        chunks, total = real_allocate(deadline)
        tracked = _TrackedChunks(chunks)
        chunk_refs.append(weakref.ref(tracked))
        allocated["touched"] = all(chunk[::4096] == b"\x01" for chunk in tracked)
        return typ.cast("list[bytearray]", tracked), total

    def exit_after_lifetime_check(status: int) -> None:
        """Require the caller to keep the allocation alive until exit."""
        assert chunk_refs and chunk_refs[0]() is not None, (
            "the allocation must stay alive until the process exits"
        )
        raise _CapReachedError(status)

    monkeypatch.setattr(requests, "OOM_TRIGGER_MARKER", marker)
    monkeypatch.setattr(requests, "OOM_CHUNK_BYTES", 4096)
    monkeypatch.setattr(requests, "OOM_CAP_BYTES", 8192)
    monkeypatch.setattr(requests, "_allocate_until", spy_allocate)
    monkeypatch.setattr(requests.os, "_exit", exit_after_lifetime_check)

    with pytest.raises(_CapReachedError) as raised:
        requests._exhaust_memory(
            tmp_path / "events.jsonl",
            lambda _path, event: records.append(event),
        )

    assert raised.value.status == requests.OOM_CAP_EXIT_STATUS, (
        "the cap must exit with the distinctive fixture status"
    )
    assert not marker.exists(), "the trigger must be consumed before it allocates"
    assert allocated["marker_present"] is False, (
        "the allocation must start only after the marker is consumed"
    )
    assert allocated["touched"] is True, (
        "the armed trigger must touch every page of every chunk"
    )
    assert [record["event"] for record in records] == ["oom-trigger", "oom-cap"], (
        f"the trigger and the cap must both be recorded: {records!r}"
    )
    assert records[-1]["bytes"] == 8192, (
        f"the cap record must carry the bounded allocation: {records[-1]!r}"
    )


@pytest.mark.parametrize(
    ("chunk_bytes", "pages"),
    [(4096, 1), (8192, 2)],
    ids=["one-page", "two-pages"],
)
def test_allocation_retains_page_touched_chunks_until_the_cap(
    monkeypatch: pytest.MonkeyPatch, chunk_bytes: int, pages: int
) -> None:
    """The allocation primitive, not just its bookkeeping, must do the work.

    A helper that only recorded bytes and exited would pass the event-based
    test above while allocating nothing. This drives the primitive directly
    with a one-page and a two-page chunk and requires every page of every
    retained chunk to be written, which is what lets the kernel charge them
    to the cgroup. The two-page case catches an allocator that touches only
    the first page.
    """
    requests = load_fixture_module("codegraph_fixture_requests")
    monkeypatch.setattr(requests, "OOM_CHUNK_BYTES", chunk_bytes)
    monkeypatch.setattr(requests, "OOM_CAP_BYTES", 2 * chunk_bytes)

    chunks, allocated = requests._allocate_until(time.monotonic() + 60)

    assert allocated == 2 * chunk_bytes, (
        f"the cap must bound the allocation: {allocated}"
    )
    # Two iterations must retain two chunks: an allocator that replaced its
    # single chunk on each pass would return the same bytes with one chunk.
    assert [len(chunk) for chunk in chunks] == [chunk_bytes, chunk_bytes], (
        f"every chunk must be retained at its requested size: {chunks!r}"
    )
    assert all(chunk[::4096] == b"\x01" * pages for chunk in chunks), (
        f"every page of every chunk must be touched; expected {pages} per chunk"
    )


def test_a_failed_reindex_keeps_the_text_published_on_the_connection(
    tmp_path: pathlib.Path,
) -> None:
    """A later failed index must not discard what the connection already indexed.

    The engine fixture answers several requests on one connection. Removing the
    tracked file between two index requests must leave the earlier text
    queryable; only a successful re-index replaces it.
    """
    requests = load_fixture_module("codegraph_fixture_requests")
    source = tmp_path / "tracked.txt"
    source.write_text("alpha", encoding="utf-8")
    event_path = tmp_path / "events.jsonl"
    workspace_context = (str(tmp_path), event_path)
    observer_fails = {"value": False}

    def start_observer(
        _descriptor: int, _directory: pathlib.Path, _event_path: pathlib.Path
    ) -> None:
        """Fail the observer when the test asks for a read-but-unwatched index."""
        if observer_fails["value"]:
            msg = "observer unavailable"
            raise OSError(msg)

    callbacks = (
        lambda _path, _event: None,
        lambda _event_path, _directory: 7,
        start_observer,
    )

    result, indexed = requests._dispatch_request(
        {"method": "fixture/index"}, workspace_context, callbacks, None
    )
    assert result == {"indexed": "alpha"} and indexed == "alpha", result

    source.unlink()
    result, indexed = requests._dispatch_request(
        {"method": "fixture/index"}, workspace_context, callbacks, indexed
    )
    assert "error" in result, f"the failed re-index must report its error: {result!r}"
    assert indexed == "alpha", "a failed re-index must keep the previous text"

    # A read that succeeds but cannot be watched still returns an error, so
    # its text must not replace what the connection already published.
    source.write_text("beta", encoding="utf-8")
    observer_fails["value"] = True
    result, indexed = requests._dispatch_request(
        {"method": "fixture/index"}, workspace_context, callbacks, indexed
    )
    assert "error" in result and indexed == "alpha", (
        f"a read-but-unwatched index must not be published: {result!r} {indexed!r}"
    )

    observer_fails["value"] = False
    result, indexed = requests._dispatch_request(
        {"method": "fixture/index"}, workspace_context, callbacks, indexed
    )
    assert result == {"indexed": "beta"} and indexed == "beta", result

    query, _ = requests._dispatch_request(
        {"method": "fixture/query", "params": {"term": "beta"}},
        workspace_context,
        callbacks,
        indexed,
    )
    assert query == {"matches": ["beta"]}, (
        f"a successful re-index must replace the published text: {query!r}"
    )


def test_cli_rejects_a_request_without_an_id(
    tmp_path: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A request the engine would ignore must fail at the client instead.

    The engine skips any JSON value without an `id`, so a client sending one
    would dispatch nothing and still exit successfully. The CLI must reject it
    with argparse's usage error.
    """
    requests = load_fixture_module("codegraph_fixture_requests")

    with pytest.raises(SystemExit) as raised:
        requests.main([
            "--socket",
            str(tmp_path / "no.sock"),
            "--workspace",
            str(tmp_path),
            "--no-replies",
            "--request",
            "{}",
        ])

    assert raised.value.code == 2, "argparse usage errors exit 2"
    assert "must be a JSON object with an 'id'" in capsys.readouterr().err, (
        "the usage error must name the missing id"
    )


def test_cli_rejects_malformed_json(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Malformed request JSON must be reported as a usage error, not a traceback."""
    requests = load_fixture_module("codegraph_fixture_requests")

    with pytest.raises(SystemExit) as raised:
        requests.main([
            "--socket",
            str(tmp_path / "no.sock"),
            "--workspace",
            str(tmp_path),
            "--request",
            "not-json",
        ])

    assert raised.value.code == 2, "argparse usage errors exit 2"
    assert "--request is not valid JSON" in capsys.readouterr().err, (
        "the usage error must name the malformed request"
    )
