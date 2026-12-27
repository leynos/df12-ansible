"""Contracts for the isolation proof that composes the holder and the owner.

``codegraph_fixture_inotify._isolate`` is the one place both halves meet: it
lowers the ceiling, runs the exhausting holder, and reads the owner's evidence
inside the holder's lifetime. That enclosure is the whole proof. ``hold``
releases its watches on its own bound, so a slow owner half can finish after
the budget was freed and still look like a pass, because every other field was
measured while the watches happened to be held.

The helpers are fixture scripts, not an importable package, so the module is
loaded by path from the scenario's ``files`` directory after its siblings are
made importable.

Run with::

    uv run pytest tests/test_codegraph_fixture_isolation.py
"""

from __future__ import annotations

import collections.abc as cabc
import contextlib
import os
import pathlib
import struct
import subprocess
import sys
import types
import typing as typ

import pytest
from codegraph_fixture_modules import load_fixture_module
from conftest import REPO_ROOT
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

SCENARIO_FILES = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/files"
)
CEILING = 64


@pytest.fixture(name="inotify", scope="module")
def inotify_fixture() -> types.ModuleType:
    """Return the loaded isolation module."""
    return load_fixture_module("codegraph_fixture_inotify")


class Holder(typ.NamedTuple):
    """A stand-in holder that answers the liveness question as scripted.

    ``alive`` is carried as a callable rather than forwarded from a stored
    boolean: the proof's holder is asked a question, so the stand-in answers
    one, and the two cases then read as the answers they are.
    """

    report: dict[str, object]
    alive: cabc.Callable[[], bool]


class _Reported:
    """A stand-in for the holder's report, holding one scripted liveness."""

    def __init__(self, is_alive: bool) -> None:
        """Remember whether the holder is to report itself alive."""
        self._is_alive = is_alive

    @contextlib.contextmanager
    def __call__(self, _cli_path: object) -> cabc.Iterator[Holder]:
        """Yield a holder with a saturated report and the scripted liveness."""
        yield Holder(
            {"watches": 4, "errno": 28, "name": "ENOSPC"},
            lambda: self._is_alive,
        )


class Knob:
    """A sysctl file that records what the proof wrote to it."""

    def __init__(self, path: object) -> None:
        """Remember the path the proof will be handed."""
        self._path = path
        self.reads: list[str] = []

    def read_text(self, *, encoding: str) -> str:
        """Return a ceiling and record the read."""
        self.reads.append("read")
        assert encoding == "ascii", encoding
        return "128\n"

    def write_text(self, text: str, *, encoding: str) -> int:
        """Record the ceiling the proof applied."""
        self.reads.append(text.strip())
        assert encoding == "ascii", encoding
        return len(text)


def _isolate_with(
    inotify: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    *,
    is_alive: bool,
) -> dict[str, object]:
    """Run the proof against a holder reporting the given liveness."""
    monkeypatch.setattr(inotify, "exhausting_holder", _Reported(is_alive))
    monkeypatch.setattr(
        inotify, "create_owner_evidence", lambda: {"manager_state": "running"}
    )
    monkeypatch.setattr(
        inotify, "unit_properties", lambda _unit: {"ActiveState": "active"}
    )
    monkeypatch.setattr(sys, "argv", [])
    return inotify._isolate(Knob(object()), CEILING)


def test_a_holder_that_released_early_is_visible_in_the_evidence(
    inotify: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner's half must be measured while the watches are still held.

    Every other field is measured inside the holder's lifetime, so a run that
    outlived it would report a full quota and a healthy owner while the owner
    was in fact checked against a freed budget. The liveness answer is the
    only evidence that the two were concurrent, so it is recorded rather than
    assumed.
    """
    evidence = _isolate_with(inotify, monkeypatch, is_alive=False)

    assert evidence["holder_alive_after_evidence"] is False, (
        f"a released holder must be reported as released; got {evidence!r}"
    )


def test_a_holder_still_holding_reads_as_alive(
    inotify: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The passing case must carry a recorded yes, not an absent field.

    The playbook asserts the field directly, so an absent key would fail there
    with no evidence to show. The proof states both answers.
    """
    evidence = _isolate_with(inotify, monkeypatch, is_alive=True)

    assert evidence["holder_alive_after_evidence"] is True, (
        f"a holding provider must be reported as alive; got {evidence!r}"
    )
    assert evidence["quota"] == {"ok": True}, evidence["quota"]


def test_the_ceiling_is_restored_whatever_the_proof_reports(
    inotify: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A proof that fails must not leave the container's ceiling lowered.

    The ceiling is this namespace's, so a run that raised part-way would leave
    every later check in the container bounded by the figure the proof chose.
    """

    @contextlib.contextmanager
    def _boom(_cli_path: object) -> cabc.Iterator[Holder]:
        """Refuse to start, the way a missing holder does."""
        message = "the holder never reported"
        raise RuntimeError(message)
        yield  # pragma: no cover - unreachable, documents the contract.

    monkeypatch.setattr(inotify, "exhausting_holder", _boom)
    knob = Knob(object())

    with pytest.raises(RuntimeError):
        inotify._isolate(knob, CEILING)

    assert knob.reads == ["read", str(CEILING), "128"], (
        f"the original ceiling must be written back; got {knob.reads!r}"
    )


def test_a_finished_holder_process_is_not_alive() -> None:
    """Liveness must come from the process, not from the report it left.

    The holder publishes its report *before* it starts waiting, so the report
    alone cannot distinguish a holder still holding its watches from one that
    has already exited. Only the process can answer that.
    """
    watches = load_fixture_module("codegraph_fixture_watches")

    with subprocess.Popen(["/bin/true"], shell=False) as finished:
        finished.wait()
        held = watches.Held({"watches": 1}, finished)

        assert held.alive() is False, "an exited holder must not read as alive"


@pytest.mark.parametrize("noise_name", [b"noise", b"\xff"])
@settings(
    max_examples=60,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    extra_names=st.lists(
        st.text(alphabet="abCD012_-", min_size=1, max_size=12), min_size=1, max_size=5
    )
)
def test_engine_records_every_event_in_one_inotify_read(
    monkeypatch: pytest.MonkeyPatch,
    noise_name: bytes,
    extra_names: list[str],
) -> None:
    """Every aligned event in a batch reaches the recorder in order."""
    engine = load_fixture_module("codegraph_engine")
    names = [noise_name, *(name.encode("ascii") for name in extra_names), b"marker"]

    def event(name: bytes) -> bytes:
        """Encode a NUL-terminated name at the kernel record alignment."""
        padded_name = name + b"\0"
        padded_name += b"\0" * (-len(padded_name) % 4)
        return struct.pack("iIII", 1, 0x100, 0, len(padded_name)) + padded_name

    events = b"".join(event(name) for name in names)
    stopped = False

    def read(_descriptor: int, _max_bytes: int) -> bytes:
        """Return both records in one read, then end the observer loop."""
        nonlocal stopped
        stopped = True
        return events

    records: list[dict[str, object]] = []
    monkeypatch.setattr(
        engine, "_stopping", types.SimpleNamespace(is_set=lambda: stopped)
    )
    monkeypatch.setattr(
        engine, "select", types.SimpleNamespace(select=lambda *_args: ([7], [], []))
    )
    monkeypatch.setattr(engine.os, "read", read)
    monkeypatch.setattr(
        engine, "_record_event", lambda _path, event: records.append(event)
    )
    engine._observe_source_changes(7, SCENARIO_FILES, SCENARIO_FILES / "ignored")
    assert [record["name"] for record in records] == [
        os.fsdecode(name) for name in names
    ], f"every batched event must reach the watcher in order; got {records!r}"


def test_index_starts_observing_only_after_watch_installation(
    tmp_path: pathlib.Path,
) -> None:
    """The observer needs the descriptor from a successful installation."""
    requests = load_fixture_module("codegraph_fixture_requests")
    source = tmp_path / "tracked.txt"
    source.write_text("indexed text", encoding="utf-8")
    event_path = tmp_path / "events.jsonl"
    calls: list[str] = []

    def hold_watch(_event_path: pathlib.Path, _directory: pathlib.Path) -> int:
        """Report an installed descriptor after recording its order."""
        calls.append("install")
        return 7

    def start_observer(
        descriptor: int, _directory: pathlib.Path, _event_path: pathlib.Path
    ) -> None:
        """Check the observer receives the installed descriptor."""
        assert descriptor == 7, "the observer must use the installed descriptor"
        calls.append("observe")

    def record_event(_event_path: pathlib.Path, _event: dict[str, object]) -> None:
        """Record when the indexed result is published."""
        calls.append("record")

    text, result = requests._index_source(
        (str(tmp_path), event_path), (record_event, hold_watch, start_observer)
    )
    assert text == "indexed text" and result == {"indexed": text}, (
        f"successful indexing must publish the read source; got {result!r}"
    )
    assert calls == ["install", "observe", "record"], (
        f"watch installation must precede observation and success; got {calls!r}"
    )
