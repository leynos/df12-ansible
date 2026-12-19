"""The sampler's bounded journal reader and its persisted state.

Run with::

    make test
"""

from __future__ import annotations

import json
import typing as typ

import pytest
from codegraph_telemetry_support import (
    Dynamic,
    FakeJournalProcess,
    HangingJournalProcess,
    telemetry_module,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

reader = telemetry_module("codegraph_sampler", "journal_reader")
IDS = ("bbb", "aaa")
state = telemetry_module("codegraph_sampler", "state")


def _lines(*entries: cabc.Mapping[str, object]) -> bytes:
    """Encode entries as journalctl's one-JSON-object-per-line output.

    Returns
    -------
    bytes
        The newline-terminated lines.
    """
    return b"".join(json.dumps(entry).encode() + b"\n" for entry in entries)


def _read(
    process: FakeJournalProcess | HangingJournalProcess, cursor: str | None = None
) -> Dynamic:
    """Read one batch from ``process``, capturing the argument vector.

    Returns
    -------
    Dynamic
        The batch.
    """
    return reader.read_batch(
        cursor, "codegraph-engine.service", IDS, lambda _argv: process
    )


def test_the_query_selects_our_records_and_systemds_for_the_engine() -> None:
    """Two OR-ed matches, a cursor when there is one, never a path or a shell."""
    argv = reader.build_argv("s=abc", "codegraph-engine.service", IDS)

    assert argv[:4] == ["journalctl", "--output=json", "--no-pager", "--quiet"], (
        "the reader asks for bounded JSON"
    )
    assert argv[4:6] == ["--after-cursor", "s=abc"], "the cursor follows the flags"
    assert argv[6:] == [
        "CODEGRAPH_SCHEMA=1",
        "+",
        "_PID=1",
        "UNIT=codegraph-engine.service",
        "MESSAGE_ID=aaa",
        "MESSAGE_ID=bbb",
    ], "the query is fixed apart from the cursor, unit and message IDs"
    assert "--after-cursor" not in reader.build_argv(None, "u.service", IDS), (
        "a first run reads from the start"
    )


def test_a_batch_carries_its_entries_and_the_last_cursor() -> None:
    """The cursor to persist is the last entry's."""
    batch = _read(FakeJournalProcess(_lines({"__CURSOR": "a"}, {"__CURSOR": "b"})))

    assert batch.is_available, "journalctl ran"
    assert [e["__CURSOR"] for e in batch.entries] == ["a", "b"], (
        "expected [e['__CURSOR'] for e in batch.entries] == ['a', 'b']"
    )
    assert (batch.cursor, batch.has_backlog, batch.malformed) == ("b", False, 0), (
        "expected (batch.cursor, batch.has_backlog, batch.malformed) == ('b', False, 0)"
    )


def test_an_empty_journal_is_available_and_keeps_no_cursor() -> None:
    """Nothing new is a healthy answer, distinct from an unreadable journal."""
    batch = _read(FakeJournalProcess(b""), cursor="s=old")
    assert (batch.is_available, batch.entries, batch.cursor) == (True, [], None), (
        "expected (batch.is_available, batch.entries, batch.cursor) == (True, [], None)"
    )


def test_garbage_lines_are_counted_and_skipped() -> None:
    """Non-JSON, non-object and oversized lines never stop the read."""
    huge = b"x" * (reader.MAX_LINE_BYTES + 10) + b"\n"
    output = b"not json\n[1,2]\n" + huge + _lines({"__CURSOR": "ok"})

    batch = _read(FakeJournalProcess(output))

    assert batch.malformed == 3, "all three bad lines are counted"
    assert batch.cursor == "ok", "the read continues past them"


def test_a_failed_journalctl_is_unavailable_and_discards_its_output() -> None:
    """A non-zero status must not advance the cursor with partial output."""
    batch = _read(FakeJournalProcess(_lines({"__CURSOR": "a"}), status=1))
    assert batch == reader.UNAVAILABLE, "nothing from a failed read is trusted"


def test_a_missing_journalctl_is_unavailable() -> None:
    """A host without the tool reports unavailable, not an error."""

    def opener(_argv: list[str]) -> object:
        """Fail to start the process as a missing tool would."""
        raise FileNotFoundError

    assert reader.read_batch(None, "u.service", IDS, opener) == reader.UNAVAILABLE, (
        "expected reader.read_batch(None, 'u.service', opener) == reader.UNAVAILABLE"
    )


def test_the_entry_bound_stops_the_read_and_reports_a_backlog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A flood is bounded, the process is stopped and the cursor still moves."""
    monkeypatch.setattr(reader, "MAX_ENTRIES", 3)
    process = FakeJournalProcess(_lines(*({"__CURSOR": str(n)} for n in range(10))))

    batch = _read(process)

    assert len(batch.entries) == 3, "no more than the bound is read"
    assert batch.has_backlog, "the rest is reported as pending"
    assert batch.cursor == "2", "the next run resumes after the last entry read"
    assert process.is_killed, "journalctl is stopped rather than drained"
    assert batch.is_available, "a bounded read is still a successful one"


def test_the_byte_bound_also_stops_the_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Many large entries are bounded by size as well as by count."""
    monkeypatch.setattr(reader, "MAX_BYTES", 100)
    entry = {"__CURSOR": "c", "pad": "x" * 60}

    batch = _read(FakeJournalProcess(_lines(entry, entry, entry, entry)))

    assert batch.has_backlog and len(batch.entries) < 4, "the byte bound applies"


def _oversized(cursor: str, pad_lines: int = 1) -> bytes:
    """Build one entry whose line exceeds the per-line bound, cursor first.

    Returns
    -------
    bytes
        A newline-terminated line of ``pad_lines`` bounds' worth of padding.
    """
    head = json.dumps({"__CURSOR": cursor, "pad": ""})[:-2].encode()
    return head + b"x" * (reader.MAX_LINE_BYTES * pad_lines) + b'"}\n'


def test_oversized_entries_still_advance_the_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run of oversized entries must not pin the cursor before them."""
    monkeypatch.setattr(reader, "MAX_ENTRIES", 2)

    batch = _read(FakeJournalProcess(_oversized("o1") + _oversized("o2")))

    assert (batch.entries, batch.malformed) == ([], 2), "both are discarded"
    assert batch.cursor == "o2", "the cursor moves past the discarded entries"
    assert batch.has_backlog, "the bound was reached"


def test_an_oversized_entry_before_a_valid_one_does_not_hide_it() -> None:
    """The valid record after an oversized prefix is read, and wins the cursor."""
    output = _oversized("o1") + _lines({"__CURSOR": "ok"})

    batch = _read(FakeJournalProcess(output))

    assert [e["__CURSOR"] for e in batch.entries] == ["ok"], "the valid entry is kept"
    assert batch.cursor == "ok", "the later entry's cursor is the one persisted"


def test_draining_an_oversized_entry_is_charged_to_the_byte_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Discarded bytes count, so oversized floods cannot exceed the budget."""
    monkeypatch.setattr(reader, "MAX_BYTES", 2 * reader.MAX_LINE_BYTES)
    process = FakeJournalProcess(_oversized("o1", pad_lines=6) + _oversized("o2"))

    batch = _read(process)

    assert process.counter.consumed <= reader.MAX_BYTES + reader.MAX_LINE_BYTES, (
        "no more than the budget and one chunk is consumed"
    )
    assert batch.has_backlog, "the budget was reached with output remaining"
    assert batch.cursor == "o1", "the entry cut by the budget still advances"


def test_a_deadline_kill_with_decoded_entries_is_a_partial_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow read keeps what it decoded and reports a backlog."""
    monkeypatch.setattr(reader, "DEADLINE_SECONDS", 0.05)
    process = HangingJournalProcess(_lines({"__CURSOR": "a"}, {"__CURSOR": "b"}))

    batch = _read(process)

    assert process.is_killed, "the watchdog stopped the process"
    assert batch.is_available, "progress was made, so the journal is available"
    assert (batch.cursor, batch.has_backlog) == ("b", True), (
        "the cursor advances and the rest is reported pending"
    )


def test_a_deadline_kill_with_nothing_decoded_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read that produced nothing before the deadline is not progress."""
    monkeypatch.setattr(reader, "DEADLINE_SECONDS", 0.05)
    assert _read(HangingJournalProcess(b"")) == reader.UNAVAILABLE, (
        "no output is reported unavailable"
    )


def test_a_repeatedly_slow_window_still_makes_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each deadline-cut run starts where the previous one stopped."""
    monkeypatch.setattr(reader, "DEADLINE_SECONDS", 0.05)
    windows = {
        None: _lines({"__CURSOR": "a"}),
        "a": _lines({"__CURSOR": "b"}),
        "b": _lines({"__CURSOR": "c"}),
    }

    def opener(argv: list[str]) -> HangingJournalProcess:
        """Serve the window that follows the cursor in ``argv``."""
        after = (
            argv[argv.index("--after-cursor") + 1] if "--after-cursor" in argv else None
        )
        return HangingJournalProcess(windows[after])

    cursor: str | None = None
    for expected in ("a", "b", "c"):
        batch = reader.read_batch(cursor, "u.service", IDS, opener)
        assert batch.cursor == expected, "every cut run advances the cursor"
        cursor = batch.cursor


def test_state_round_trips_and_a_fresh_file_is_not_a_reset(
    tmp_path: pathlib.Path,
) -> None:
    """Counters, cursor, stamps and the pending cause survive a restart."""
    path = tmp_path / "state.json"
    assert state.load(path) == state.Loaded(state.State(), is_reset=False), (
        "an absent file is a first run, not a reset"
    )
    current = state.State(cursor="s=1", stamps={"last_healthy": 5.5})
    current.increment("restarts", "automatic", 3)
    current.pending = state.Pending("provisioning", 9.0)

    state.save(path, current)
    loaded = state.load(path)

    assert loaded.is_reset is False, "expected loaded.is_reset is False"
    assert loaded.state == current, "everything persisted is restored"
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"], (
        "no temporary file remains"
    )


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b"[]",
        b'{"version": 2}',
        b'{"version": 1, "cursor": 5, "counters": {}, "stamps": {}}',
        b'{"version": 1, "cursor": null, "counters": {"a": {"b": -1}}, "stamps": {}}',
        b'{"version": 1, "cursor": null, "counters": {"a": {"b": true}}, "stamps": {}}',
        b'{"version": 1, "cursor": null, "counters": {}, "stamps": {"a": "x"}}',
        (
            b'{"version": 1, "cursor": null, "counters": {}, "stamps": {},'
            b' "pending": {"reason": 1, "at": 2}}'
        ),
        b"\xff\xfe",
        # A timestamp beyond the float range, or not finite, is damage too.
        pytest.param(
            b'{"version": 1, "cursor": null, "counters": {}, "stamps": {"a": 1'
            + b"0" * 400
            + b"}}",
            id="stamp-overflow",
        ),
        pytest.param(
            b'{"version": 1, "cursor": null, "counters": {}, "stamps": {"a": 1e999}}',
            id="stamp-infinite",
        ),
        pytest.param(
            b'{"version": 1, "cursor": null, "counters": {}, "stamps": {},'
            b' "pending": {"reason": "automatic", "at": 1' + b"0" * 400 + b"}}",
            id="pending-overflow",
        ),
        pytest.param(
            b'{"version": 1, "cursor": null, "counters": {}, "stamps": {},'
            b' "pending": {"reason": "automatic", "at": 1e999}}',
            id="pending-infinite",
        ),
    ],
)
def test_a_damaged_state_restarts_the_counters_and_says_so(
    tmp_path: pathlib.Path, content: bytes
) -> None:
    """Damage restarts counters from zero, and the run reports that."""
    path = tmp_path / "state.json"
    path.write_bytes(content)

    loaded = state.load(path)

    assert loaded.is_reset is True, "damage is reported"
    assert loaded.state == state.State(), "the counters start from zero"


def test_a_counter_saturates_at_the_cap() -> None:
    """A counter cannot exceed the schema's numeric bound."""
    current = state.State()
    current.increment("a", "b", state.COUNTER_CAP)
    current.increment("a", "b", 5)
    assert current.value("a", "b") == state.COUNTER_CAP, (
        "expected current.value('a', 'b') == state.COUNTER_CAP"
    )
