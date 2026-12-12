"""Exercise transcript-shape hardening in the installed ``lody-session-report``."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest
from lody_diagnostics_import import load

MODULES = load(
    "lody_session_report_history",
    "lody_session_report_lody",
    "lody_session_report_transcript",
)
HISTORY = MODULES["lody_session_report_history"]
LODY = MODULES["lody_session_report_lody"]
TRANSCRIPT = MODULES["lody_session_report_transcript"]
NATIVE = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


def test_native_history_skips_malformed_records(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Non-object records and non-dict payloads cannot abort the tail scan."""
    monkeypatch.setenv("HOME", str(tmp_path))
    transcript = tmp_path / ".claude/projects/project" / f"{NATIVE}.jsonl"
    transcript.parent.mkdir(parents=True)
    records = [
        json.dumps({"type": "assistant", "timestamp": "2026-01-01T00:00:00Z"}),
        "[]",
        '{"type": "assistant", "payload": [], "message": []}',
        '{"type": "user", "message": {"content": "not a list"}}',
        '{"type": "response_item", "payload": {"type": []}}',
    ]
    transcript.write_text("\n".join(records) + "\n", encoding="utf-8")

    stamp = TRANSCRIPT.native_history({"acpSessionId": NATIVE, "agentType": "claude"})

    assert stamp is not None, "the valid assistant record must still be found"


def test_history_details_ignores_entries_without_a_processing_prompt(
    monkeypatch,
) -> None:
    """An id-less entry cannot match an absent ``processingUserMsgId``."""
    detail = {"session": {"id": "session"}}
    history = {
        "entries": [
            {
                "id": None,
                "role": "user",
                "timestamp": "2026-01-01T00:00:00Z",
            }
        ]
    }
    replies = iter([detail, history])
    monkeypatch.setattr(LODY, "cli", lambda _arguments, _options: next(replies))
    monkeypatch.setattr(TRANSCRIPT, "native_history", lambda _meta, full=False: None)

    current = HISTORY.history_details(
        {"workspace": "workspace", "id": "session"},
        argparse.Namespace(),
    )

    assert current["prompt_time"] is None, (
        "a missing processing id must not borrow an entry's timestamp"
    )


def test_history_response_without_entries_is_unavailable(monkeypatch) -> None:
    """An ``ok`` response still needs an entry list to be assessed."""
    detail = {"session": {"id": "session"}}
    replies = iter([detail, {"ok": True}])
    monkeypatch.setattr(LODY, "cli", lambda _arguments, _options: next(replies))

    with pytest.raises(LODY.LodyCliError):
        HISTORY.history_details(
            {"workspace": "workspace", "id": "session"},
            argparse.Namespace(),
        )


def test_history_response_with_malformed_entries_is_unavailable(monkeypatch) -> None:
    """A non-object entry cannot reach the transcript helpers."""
    detail = {"session": {"id": "session"}}
    replies = iter([detail, {"entries": ["not-an-entry"]}])
    monkeypatch.setattr(LODY, "cli", lambda _arguments, _options: next(replies))

    with pytest.raises(LODY.LodyCliError):
        HISTORY.history_details(
            {"workspace": "workspace", "id": "session"},
            argparse.Namespace(),
        )


def test_delivery_requires_a_known_latest_user_id(monkeypatch) -> None:
    """An id-less entry cannot establish delivery when the session names none."""
    detail = {"session": {"id": "session"}}
    history = {
        "entries": [{"id": None, "role": "user", "timestamp": "2026-01-01T00:00:00Z"}]
    }
    replies = iter([detail, history])
    monkeypatch.setattr(LODY, "cli", lambda _arguments, _options: next(replies))
    monkeypatch.setattr(TRANSCRIPT, "native_history", lambda _meta, full=False: None)

    current = HISTORY.history_details(
        {"workspace": "workspace", "id": "session"},
        argparse.Namespace(),
    )

    assert current["latest_user_in_history"] is False, (
        "delivery needs a known latest message id"
    )


def test_processing_prompt_time_ignores_assistant_entries(monkeypatch) -> None:
    """Only a user entry may supply the in-flight prompt's time."""
    detail = {"session": {"id": "session", "processingUserMsgId": "message"}}
    history = {
        "entries": [
            {
                "id": "message",
                "role": "assistant",
                "timestamp": "2026-01-01T00:00:00Z",
            }
        ]
    }
    replies = iter([detail, history])
    monkeypatch.setattr(LODY, "cli", lambda _arguments, _options: next(replies))
    monkeypatch.setattr(TRANSCRIPT, "native_history", lambda _meta, full=False: None)

    current = HISTORY.history_details(
        {"workspace": "workspace", "id": "session"},
        argparse.Namespace(),
    )

    assert current["prompt_time"] is None, (
        "an assistant entry cannot time the user prompt"
    )
