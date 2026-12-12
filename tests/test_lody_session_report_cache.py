"""Exercise the installed report with isolated logs, SQLite and a local CLI fixture."""

from __future__ import annotations

import gzip
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files/lody-session-report"
)
SESSION = "11111111-1111-1111-1111-111111111111"
OTHER_SESSION = "22222222-2222-2222-2222-222222222222"
TURN = "33333333-3333-3333-3333-333333333333"
NEW_TURN = "44444444-4444-4444-4444-444444444444"


@pytest.fixture
def report_home(tmp_path: Path) -> Path:
    """Prepare a private home and fake CLI that reads a synthetic inventory.

    Returns
    -------
    Path
        The private report home; every generated file stays below ``tmp_path``.
    """
    home = tmp_path / "home"
    (home / ".lody/logs").mkdir(parents=True)
    fake = tmp_path / "bin/lody"
    fake.parent.mkdir()
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "sessions = json.loads((Path(os.environ['HOME']) / 'inventory.json').read_text())\n"
        "home = Path(os.environ['HOME'])\n"
        "operation = sys.argv[1:3]\n"
        "if operation == ['session', 'show']:\n"
        "    payload = {'session': sessions[0]}\n"
        "elif operation == ['session', 'history']:\n"
        "    if (home / 'history-error').exists():\n"
        "        sys.exit(1)\n"
        "    payload = {'entries': json.loads((home / 'history.json').read_text())}\n"
        "else:\n"
        "    payload = {'sessions': sessions}\n"
        "print(json.dumps({'ok': True, **payload}))\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    _inventory(home)
    return home


def _inventory(home: Path, *, session: str = SESSION, turn: str = TURN) -> None:
    """Select one idle session without requiring live history or daemon probes."""
    (home / "inventory.json").write_text(
        json.dumps([
            {
                "id": session,
                "status": {"type": "idle"},
                "latestUserMsgId": turn,
                "lastHandledUserMsgId": turn,
                "repoFullName": "fixture/repository",
            }
        ]),
        encoding="utf-8",
    )


def _event(phase: str, second: int, *, turn: str = TURN, session: str = SESSION) -> str:
    """Return one complete, synthetic lifecycle event with a deterministic timestamp.

    Returns
    -------
    str
        A newline-terminated lifecycle record; ``error`` models a failed end.
    """
    action = "start" if phase == "start" else "end"
    status = "error" if phase == "error" else "ok"
    return (
        f"2020-01-01T00:00:{second:02}.000Z [DEBUG] [trace-span] {action} "
        f"name=execution.visible_turn status={status} sessionId={session} "
        f"userTurnId={turn} outcome={'failed' if phase == 'error' else 'completed'}\n"
    )


def _report(
    home: Path, *options: str, json_output: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run the real command with private HOME, XDG cache and the fake CLI.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Captured report JSON, collection progress, and the actual exit status.
    """
    env = os.environ.copy()
    env.update({
        "HOME": str(home),
        "XDG_CACHE_HOME": str(home.parent / "xdg-cache"),
        "PATH": f"{home.parent / 'bin'}:{Path(sys.executable).parent}:/usr/bin:/bin",
    })
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--workspace",
            "fixture",
            *(["--json"] if json_output else []),
            *options,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def _database(home: Path) -> Path:
    """Return the expected XDG index path.

    Returns
    -------
    Path
        The SQLite file beneath the fixture's XDG cache directory.
    """
    return home.parent / "xdg-cache/lody-session-report/logs.sqlite3"


def test_archive_reuse_indexes_sessions_outside_current_inventory(
    report_home: Path,
) -> None:
    """A warm archive reports newly selected sessions without filtering cached input."""
    archive = report_home / ".lody/logs/2020-01-01.log.gz"
    with gzip.open(archive, "wt") as writer:
        writer.write(_event("end", 1) + _event("error", 2, session=OTHER_SESSION))
    first = _report(report_home)
    assert first.returncode == 0, first.stderr
    assert _database(report_home).is_file(), "the index must use XDG_CACHE_HOME"
    _inventory(report_home, session=OTHER_SESSION)

    warm = _report(report_home)

    assert warm.returncode == 0, warm.stderr
    assert json.loads(warm.stdout)["sessions"][0]["latest_turn_error"], (
        "an archived log must index sessions beyond the initial selection"
    )
    assert "Using cached log:" in warm.stderr, "unchanged archives must use their index"


def test_incremental_tail_keeps_a_newer_turn_ahead_of_an_older_finish(
    report_home: Path,
) -> None:
    """An appended old failure cannot supersede the newer turn's start."""
    log = report_home / ".lody/logs/2020-01-01.log"
    log.write_text(_event("start", 1) + _event("start", 2, turn=NEW_TURN))
    _inventory(report_home, turn=NEW_TURN)
    assert _report(report_home).returncode == 0, "initial scan must succeed"
    with log.open("a") as writer:
        writer.write(_event("error", 3))

    result = _report(report_home)

    row = json.loads(result.stdout)["sessions"][0]
    assert result.returncode == 0, result.stderr
    assert not row["latest_turn_error"], (
        "the late old failure must remain on its own turn"
    )
    assert row["outcome"] == "pending", "the newest turn has no terminal event"
    assert "Reading appended data:" in result.stderr, (
        "plain logs must advance their offset"
    )


def test_partial_record_waits_until_its_newline_arrives(report_home: Path) -> None:
    """A writer's unfinished terminal record cannot establish completion."""
    log = report_home / ".lody/logs/2020-01-01.log"
    log.write_text(_event("start", 1) + _event("end", 2).rstrip("\n"))
    first = _report(report_home)
    assert not json.loads(first.stdout)["sessions"][0]["completed"], (
        "an incomplete line must not be indexed"
    )
    with log.open("a") as writer:
        writer.write("\n")

    result = _report(report_home)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["sessions"][0]["completed"], (
        "the next scan must consume the completed tail"
    )


@pytest.mark.parametrize("change", ["truncate", "replace", "rewrite-grow", "remove"])
def test_changed_sources_cannot_leave_a_cached_failure(
    report_home: Path, change: str
) -> None:
    """Removed or rewritten log evidence cannot survive in the report's cache."""
    log = report_home / ".lody/logs/2020-01-01.log"
    log.write_text(_event("start", 1) + _event("error", 2))
    assert json.loads(_report(report_home).stdout)["sessions"][0][
        "latest_turn_error"
    ], "the fixture must establish the original failure"
    match change:
        case "remove":
            log.unlink()
        case "replace":
            log.unlink()
            log.write_text(_event("end", 3))
        case "rewrite-grow":
            log.write_text(_event("end", 3) + "unrelated padding\n" * 50)
        case _:
            log.write_text(_event("end", 3))

    result = _report(report_home)

    assert result.returncode == 0, result.stderr
    assert not json.loads(result.stdout)["sessions"][0]["latest_turn_error"], (
        "only currently retained evidence may determine the latest outcome"
    )


def test_deleted_archive_and_compressed_rotation_preserve_turn_order(
    report_home: Path,
) -> None:
    """Compressed rotation retains a start while a new file supplies its finish."""
    log = report_home / ".lody/logs/2020-01-01.log"
    log.write_text(_event("start", 1))
    assert _report(report_home).returncode == 0, "initial scan must succeed"
    archive = report_home / ".lody/logs/2020-01-01.log.1.gz"
    with gzip.open(archive, "wt") as writer:
        writer.write(log.read_text())
    log.write_text(_event("end", 2))

    result = _report(report_home)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["sessions"][0]["completed"], (
        "turn reconstruction must merge the archive with the new current log"
    )


def _damaged_archive(path: Path) -> None:
    """Write a gzip member with a valid header and an invalid deflate block."""
    path.write_bytes(
        b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03" + b"\xff" * 4 + b"\x00" * 8
    )


def test_damaged_archive_is_a_warning_not_a_crash(report_home: Path) -> None:
    """A corrupt deflate stream raises zlib.error from inside the archive read."""
    _damaged_archive(report_home / ".lody/logs/2020-01-01.log.gz")

    result = _report(report_home)

    data = json.loads(result.stdout)
    assert result.returncode == 1, result.stderr
    assert any("Could not fully read" in item for item in data["warnings"]), (
        "a damaged archive must be disclosed as a warning"
    )
    assert data["sessions"], "the report must still be produced"


def test_locked_cache_falls_back_to_fresh_logs(report_home: Path) -> None:
    """Another writer cannot prevent a report from seeing fresh terminal evidence."""
    log = report_home / ".lody/logs/2020-01-01.log"
    log.write_text(_event("start", 1))
    assert _report(report_home).returncode == 0, "initial scan must succeed"
    with sqlite3.connect(_database(report_home)) as db:
        db.execute("BEGIN IMMEDIATE")
        with log.open("a") as writer:
            writer.write(_event("end", 2))
        result = _report(report_home)

    data = json.loads(result.stdout)
    assert result.returncode == 1, "cache contention must be disclosed as a warning"
    assert data["sessions"][0]["completed"], (
        "fresh scans must preserve correct outcomes"
    )
    assert data["warnings"], "the caller must be told that the cache was unavailable"


def test_corrupt_cache_falls_back_without_losing_failure_evidence(
    report_home: Path,
) -> None:
    """A broken disposable index must not hide a failure present in the real log."""
    (report_home / ".lody/logs/2020-01-01.log").write_text(_event("error", 2))
    db = _database(report_home)
    db.parent.mkdir(parents=True)
    db.write_bytes(b"not a SQLite database")

    result = _report(report_home)

    assert result.returncode == 1, "cache failure must be disclosed"
    assert json.loads(result.stdout)["sessions"][0]["latest_turn_error"], (
        "the fallback must use authoritative log evidence"
    )


def test_no_cache_creates_no_index(report_home: Path) -> None:
    """Explicit cache bypass still reports completion and writes no SQLite files."""
    (report_home / ".lody/logs/2020-01-01.log").write_text(_event("end", 2))

    result = _report(report_home, "--no-cache")

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["sessions"][0]["completed"], (
        "bypass must preserve reports"
    )
    assert not _database(report_home).exists(), "cache bypass must not create an index"


@pytest.mark.parametrize("delivered", [False, True])
def test_idle_pending_turn_requires_its_own_history_entry(
    report_home: Path, delivered: bool
) -> None:
    """Idle missing-history turns appear separately; an existing user entry clears them."""
    inventory = json.loads((report_home / "inventory.json").read_text())
    inventory[0].update(
        lastHandledUserMsgId=NEW_TURN,
        lastMessageAt="2020-01-01T00:00:00Z",
    )
    (report_home / "inventory.json").write_text(json.dumps(inventory))
    entries = [{"id": SESSION, "role": "user", "timestamp": "2020-01-01T00:00:00Z"}]
    if delivered:
        entries.append({
            "id": TURN,
            "role": "user",
            "timestamp": "2020-01-01T00:00:00Z",
        })
    (report_home / "history.json").write_text(json.dumps(entries))

    result = _report(report_home)

    assert result.returncode == 0, result.stderr
    row = json.loads(result.stdout)["sessions"][0]
    assert row["orphaned_turn"] is not delivered, (
        "only the exact latest-user ID can establish delivery"
    )
    assert row["latest_user_in_history"] is delivered, (
        "unrelated user messages must not establish delivery"
    )
    assert not row["active"] and not row["missing_history"], (
        "undelivered idle turns need their own category"
    )
    if not delivered:
        rendered = _report(report_home, json_output=False)
        assert "UNDELIVERED / ORPHANED USER TURNS (IDLE >20m) (1)" in rendered.stdout, (
            "the human-readable report must display its new category"
        )
        assert rendered.stdout.count(SESSION) == 1, (
            "the orphan belongs in its own category, not the miscellaneous list"
        )


def test_failed_idle_history_lookup_cannot_claim_an_orphan(report_home: Path) -> None:
    """Unavailable history produces a warning rather than a missing-entry verdict."""
    inventory = json.loads((report_home / "inventory.json").read_text())
    inventory[0].update(
        lastHandledUserMsgId=NEW_TURN,
        lastMessageAt="2020-01-01T00:00:00Z",
    )
    (report_home / "inventory.json").write_text(json.dumps(inventory))
    (report_home / "history-error").touch()

    result = _report(report_home)

    data = json.loads(result.stdout)
    assert result.returncode == 1 and data["warnings"], (
        "failed lookups must report incomplete evidence"
    )
    assert not data["sessions"][0]["orphaned_turn"], (
        "lookup failures cannot prove that a user entry is missing"
    )
