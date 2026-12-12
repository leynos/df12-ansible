"""Keep the catalogue transition's phases, evidence and cleanup in order.

``_verify_transition`` is one live scenario: it keeps a managed client alive
across an owner catalogue write, then proves a second client can attach. These
tests replace the live clients, owner commands, inotify wait, permission checks
and namespace probe with the recorders in
:mod:`codegraph_fixture_catalogue_recorder`, so the action order, the shared
evidence and the collection order can be asserted without a container.

Run with::

    uv run pytest tests/test_codegraph_fixture_catalogue.py
"""

from __future__ import annotations

import collections.abc as cabc
import json
import os
import pathlib
import sys
import typing as typ
from unittest import mock

import pytest
from codegraph_fixture_catalogue_recorder import (
    Storage,
    events_file,
    expected_order,
    fake_clock,
    load,
    prepare,
)


@pytest.fixture(autouse=True)
def _restore_interpreter_state() -> cabc.Iterator[None]:
    """Restore ``sys.path`` and ``sys.modules`` after each test."""
    paths = list(sys.path)
    modules = dict(sys.modules)
    yield
    sys.path[:] = paths
    sys.modules.clear()
    sys.modules.update(modules)


def test_transition_phases_keep_their_proven_order(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The recorded phases, evidence and collection order are the contract."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)

    catalogue._verify_transition()

    assert recorder.actions == expected_order(catalogue), (
        f"the transition order changed: {recorder.actions!r}"
    )
    evidence = json.loads(recorder.printed[0])
    assert evidence["catalogue_root_mode"] == "0700", evidence
    assert evidence["existing_client"] == "query and watch confirmed", evidence
    assert evidence["new_client"] == "index, query and watch confirmed", evidence
    pid = os.getpid()
    old_handle = recorder.processes[pid]
    new_handle = recorder.processes[pid + 1]
    assert recorder.requests[0] == (1, old_handle), (
        "the existing client's handle must serve the first index"
    )
    assert recorder.requests[1] == (2, old_handle), (
        "the existing client's handle must serve the post-transition query"
    )
    assert recorder.requests[2] == (4, new_handle), (
        "the new client's index must not touch the existing handle"
    )
    assert recorder.requests[3] == (5, new_handle), (
        "the new client's query must not touch the existing handle"
    )
    assert recorder.collected == [
        (f"unit-{pid + 1}", new_handle),
        (f"unit-{pid}", old_handle),
    ], "cleanup must collect the new handle first and the old handle second"


class _ReplyCase(typ.NamedTuple):
    """One scripted reply that must stop the transition with a diagnostic."""

    request_id: int
    reply: dict[str, object]
    message: str
    collected_units: tuple[int, ...]


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _ReplyCase(
                1,
                {"indexed": "other"},
                "existing client could not index before catalogue write",
                (0,),
            ),
            id="existing-index",
        ),
        pytest.param(
            _ReplyCase(
                2,
                {"matches": []},
                "existing client lost its index after catalogue chmod",
                (0,),
            ),
            id="existing-query",
        ),
        pytest.param(
            _ReplyCase(
                4,
                {"indexed": "other"},
                "new managed client could not index after catalogue chmod",
                (1, 0),
            ),
            id="new-index",
        ),
        pytest.param(
            _ReplyCase(
                5,
                {"matches": []},
                "new managed client could not query its index",
                (1, 0),
            ),
            id="new-query",
        ),
    ],
)
def test_an_unexpected_reply_stops_the_phase(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _ReplyCase,
) -> None:
    """A rejected reply must fail with its phase diagnostic and no evidence."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)
    recorder.replies[case.request_id] = case.reply
    pid = os.getpid()

    with pytest.raises(RuntimeError) as error:
        catalogue._verify_transition()

    assert str(error.value) == case.message, str(error.value)
    assert ("evidence",) not in recorder.actions, (
        "a rejected reply must not publish success evidence"
    )
    expected_collected = [
        (f"unit-{pid + offset}", recorder.processes[pid + offset])
        for offset in case.collected_units
    ]
    assert recorder.collected == expected_collected, (
        "cleanup must collect exactly the clients that were started"
    )


def test_a_replaced_storage_inode_stops_the_transition(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A catalogue write that replaces the root inode must be refused."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)
    monkeypatch.setattr(catalogue, "STORAGE_ROOT", Storage(1, replacement=2))

    with pytest.raises(RuntimeError) as error:
        catalogue._verify_transition()

    assert str(error.value) == "catalogue write replaced the shared storage root", str(
        error.value
    )
    assert ("evidence",) not in recorder.actions, (
        "a replaced storage root must not publish success evidence"
    )
    assert [action for action in recorder.actions if action[0] == "start"] == [
        ("start", os.getpid(), catalogue.FIRST_WORKTREE)
    ], "the new session must not start after the root is replaced"
    assert recorder.collected == [
        (f"unit-{os.getpid()}", recorder.processes[os.getpid()])
    ], "cleanup must collect the only client that was started"


def test_a_failure_before_the_new_start_collects_only_the_old_client(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An old-client failure must not invent or collect a new client."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)
    recorder.fail_request = 2

    with pytest.raises(RuntimeError, match="request 2 failed"):
        catalogue._verify_transition()

    assert ("start", os.getpid() + 1, mock.ANY) not in recorder.actions, (
        "a failure before the new start must not start another client"
    )
    assert [action for action in recorder.actions if action[0] == "collect"] == [
        ("collect", f"unit-{os.getpid()}")
    ], "only the existing client exists to collect"


@pytest.mark.parametrize("failure", ["request-4", "namespace"])
def test_a_failure_after_the_new_start_collects_new_then_old(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    """Both live clients are collected, newest first, after the new start."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)
    if failure == "request-4":
        recorder.fail_request = 4
    else:
        recorder.fail_namespace = True

    with pytest.raises(RuntimeError):
        catalogue._verify_transition()

    collected = [action for action in recorder.actions if action[0] == "collect"]
    assert collected == [
        ("collect", f"unit-{os.getpid() + 1}"),
        ("collect", f"unit-{os.getpid()}"),
    ], f"both clients must be collected newest first; got {collected!r}"
    assert ("evidence",) not in recorder.actions, (
        "a failed scenario must not publish success evidence"
    )


def test_a_failed_new_collection_still_collects_the_old_client(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A raising collection is retained while the remaining client is closed."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)
    recorder.fail_request = 4
    recorder.fail_collect = {f"unit-{os.getpid() + 1}"}

    with pytest.raises(RuntimeError, match="collecting unit-"):
        catalogue._verify_transition()

    assert [action for action in recorder.actions if action[0] == "collect"] == [
        ("collect", f"unit-{os.getpid() + 1}"),
        ("collect", f"unit-{os.getpid()}"),
    ], "every live client must be collected even when the first fails"


def test_two_collection_failures_retain_the_first_error(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both clients are attempted and the first collection error is raised."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)
    pid = os.getpid()
    recorder.fail_request = 4
    recorder.fail_collect = {f"unit-{pid + 1}", f"unit-{pid}"}

    with pytest.raises(RuntimeError) as error:
        catalogue._verify_transition()

    assert str(error.value) == f"collecting unit-{pid + 1} failed", str(error.value)
    assert [unit for unit, _ in recorder.collected] == [
        f"unit-{pid + 1}",
        f"unit-{pid}",
    ], "both clients must be attempted before the first error is re-raised"


def test_an_old_start_failure_has_nothing_to_collect(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The existing client starts before the ``try`` and is not collected."""
    catalogue, recorder = prepare(monkeypatch, tmp_path)
    recorder.fail_start = os.getpid()

    with pytest.raises(RuntimeError, match=r"start .* failed"):
        catalogue._verify_transition()

    assert not [action for action in recorder.actions if action[0] == "collect"], (
        "a start before the try has no live handle to collect"
    )


@pytest.mark.parametrize(
    ("record", "directory", "marker"),
    [
        pytest.param(
            {"event": "source-watch", "workspace": "/data", "name": "x"},
            pathlib.Path("/data"),
            "x",
            id="event-type",
        ),
        pytest.param(
            {"event": "source-change", "workspace": "/other", "name": "x"},
            pathlib.Path("/data"),
            "x",
            id="workspace",
        ),
        pytest.param(
            {"event": "source-change", "workspace": "/data", "name": "y"},
            pathlib.Path("/data"),
            "x",
            id="marker",
        ),
        pytest.param(
            {"event": "source-change", "workspace": "/data"},
            pathlib.Path("/data"),
            "x",
            id="missing-name",
        ),
    ],
)
def test_source_event_matching_requires_every_field(
    record: dict[str, object], directory: pathlib.Path, marker: str
) -> None:
    """Independently varying any field must reject the event."""
    catalogue = load()

    assert catalogue._matches_source_event(record, directory, marker) is False, (
        f"{record!r} must not prove a {marker!r} event in {directory}"
    )


def test_watch_event_ignores_records_before_the_after_bound(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale match is not evidence; a fresh match after the bound is."""
    catalogue = load()
    stale: dict[str, object] = {
        "event": "source-change",
        "workspace": "/data",
        "name": "marker",
    }
    monkeypatch.setattr(catalogue, "EVENTS", events_file(tmp_path, [stale, stale]))
    monkeypatch.setattr(catalogue, "time", fake_clock([0.0, 0.0]))
    monkeypatch.setattr(catalogue, "CLIENT_TIMEOUT_SECONDS", 10)

    catalogue._watch_event(pathlib.Path("/data"), "marker", after=1)

    monkeypatch.setattr(catalogue, "time", fake_clock([0.0, 0.0, 100.0]))
    with pytest.raises(RuntimeError, match="did not receive a source watch event"):
        catalogue._watch_event(pathlib.Path("/data"), "marker", after=2)


def test_watch_event_times_out_without_a_matching_record(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No matching record must fail at the bounded deadline."""
    catalogue = load()
    other: dict[str, object] = {
        "event": "source-change",
        "workspace": "/data",
        "name": "other",
    }
    monkeypatch.setattr(catalogue, "EVENTS", events_file(tmp_path, [other]))
    monkeypatch.setattr(catalogue, "time", fake_clock([0.0, 0.0, 100.0]))
    monkeypatch.setattr(catalogue, "CLIENT_TIMEOUT_SECONDS", 10)

    with pytest.raises(RuntimeError, match="did not receive a source watch event"):
        catalogue._watch_event(pathlib.Path("/data"), "marker", after=0)
