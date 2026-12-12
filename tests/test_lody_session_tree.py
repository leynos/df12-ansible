"""Exercise the hardening in the installed ``lody-session-tree`` command."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from lody_diagnostics_import import load

MODULES = load(
    "lody_session_tree_procs",
    "lody_session_tree_labels",
    "lody_session_tree_session",
    "lody_session_tree_lody",
    "lody_session_tree_cli",
)
PROCS = MODULES["lody_session_tree_procs"]
LABELS = MODULES["lody_session_tree_labels"]
LODY = MODULES["lody_session_tree_lody"]
CLI = MODULES["lody_session_tree_cli"]
SESSION = "11111111-1111-1111-1111-111111111111"
NATIVE = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


def _process(pid: int, parent: int, name: str, argv: list[str]) -> object:
    """Build a ``Process`` record for the module's dataclass.

    Returns
    -------
    object
        The module's own ``Process`` instance.
    """
    return PROCS.Process(pid, parent, name, "R", 0, 1, 0, argv)


@pytest.mark.parametrize(
    ("name", "argv", "expected"),
    [
        ("node\x1b[31m", [], "node\\x1b[31m"),
        (
            "python3\x07",
            ["/usr/bin/python3", "-c", "print(1)"],
            "python3\\x07 (inline code)",
        ),
    ],
)
def test_process_names_are_sanitised_on_every_return_path(
    name: str,
    argv: list[str],
    expected: str,
) -> None:
    """A hostile ``comm`` value cannot inject terminal control sequences."""
    label = LABELS.process_label(_process(20, 1, name, argv))

    assert label == expected, "non-printable characters must be escaped"


@pytest.mark.parametrize(
    ("executable", "arguments"),
    [
        ("/usr/bin/python3", ["-Bc", "print(1)"]),
        ("/usr/bin/python3", ["-cx", "print(1)"]),
        ("/usr/bin/node", ["-pe", "1+1"]),
        ("/usr/bin/node", ["--eval=1+1"]),
        ("/usr/bin/node", ["--print", "1+1"]),
    ],
)
def test_attached_inline_code_options_are_recognised(
    executable: str,
    arguments: list[str],
) -> None:
    """Combined and attached forms must not fall through to the argument scan."""
    label = LABELS.process_label(
        _process(20, 1, Path(executable).name, [executable, *arguments])
    )

    assert label.endswith("(inline code)"), f"{arguments} must hide its code"


def test_script_paths_are_not_reported_as_inline_code() -> None:
    """An ordinary entry-point path stays visible rather than being hidden."""
    label = LABELS.process_label(
        _process(20, 1, "node", ["/usr/bin/node", "server.mjs"])
    )

    assert "(inline code)" not in label, label


@pytest.fixture
def transcript_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the command's transcript lookup at a private home directory.

    Returns
    -------
    Path
        The private home that becomes ``$HOME``.
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def test_missing_transcript_timestamp_uses_a_distinct_source(
    transcript_home: Path,
) -> None:
    """A readable transcript without a usable timestamp must say so."""
    transcript = transcript_home / ".claude/projects/project" / f"{NATIVE}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        '{"role": "user", "timestamp": 1700000000}\n', encoding="utf-8"
    )
    meta = {
        "acpSessionId": NATIVE,
        "agentType": "claude",
        "lastMessageAt": 1_700_000_000_000,
    }

    text = LODY.last_session_update(meta)

    assert "no timestamp in the recent transcript tail" in text, text


def test_absent_transcript_reports_unavailable(transcript_home: Path) -> None:
    """With no transcript at all the fallback still names metadata."""
    meta = {
        "acpSessionId": NATIVE,
        "agentType": "claude",
        "lastMessageAt": 1_700_000_000_000,
    }

    text = LODY.last_session_update(meta)

    assert "local transcript unavailable" in text, text


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 10**30, "nope"])
def test_unusable_metadata_timestamp_stays_unknown(
    transcript_home: Path,
    value: object,
) -> None:
    """Non-finite or out-of-range epochs must not raise on conversion."""
    text = LODY.last_session_update({"lastMessageAt": value})

    assert text == "unknown", text


def test_metadata_failure_reports_exit_code_and_bounded_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-zero exit must fail loudly instead of reporting missing metadata."""
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/lody")
    result = subprocess.CompletedProcess(
        [], 2, stdout="", stderr="error: " + "x" * 5000
    )
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: result)

    with pytest.raises(LODY.LodyLookupError) as raised:
        LODY.session_metadata(argparse.Namespace(session_id=SESSION, workspace=None))

    message = str(raised.value)
    assert "exit 2" in message, message
    assert "xxxx" not in message, "raw CLI stderr must not reach the report"


def test_pretty_printed_metadata_is_parsed_as_a_whole_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Indented JSON spans several lines, so a line-only parser would fail."""
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/lody")
    payload = {"ok": True, "session": {"id": SESSION, "status": {"type": "idle"}}}
    result = subprocess.CompletedProcess(
        [], 0, stdout=json.dumps(payload, indent=2), stderr=""
    )
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: result)

    meta = LODY.session_metadata(argparse.Namespace(session_id=SESSION, workspace=None))

    assert meta["id"] == SESSION, "the whole document must be parsed first"


def test_main_marks_offline_status_and_normalises_native_id(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A malformed status and native id must render as unknown, not crash."""
    monkeypatch.setattr(
        LODY,
        "session_metadata",
        lambda _args: {"status": "weird", "acpSessionId": 42},
    )
    monkeypatch.setattr(LODY, "last_session_update", lambda _meta: "unknown")
    monkeypatch.setattr(PROCS, "snapshot", dict)
    monkeypatch.setattr(sys, "argv", ["lody-session-tree", SESSION])

    code = CLI.main()

    output = capsys.readouterr().out
    assert code == 1, "no process can match an empty snapshot"
    assert "status: ? (offline metadata; may lag the daemon)" in output, output
    assert "Native session: unknown" in output, output


def test_root_ascent_stops_at_a_wrapper_for_another_session(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Ascending into an unrelated acp wrapper would report the wrong tree."""
    wrapper = _process(10, 1, "node", ["/usr/bin/node", "claude-acp.js", "--other"])
    child = _process(20, 10, "node", ["/usr/bin/node", "claude-acp.js", SESSION])
    init = _process(1, 0, "systemd", [])
    monkeypatch.setattr(
        LODY,
        "session_metadata",
        lambda _args: {
            "agentType": "claude",
            "acpSessionId": NATIVE,
            "status": {"type": "running"},
        },
    )
    monkeypatch.setattr(LODY, "last_session_update", lambda _meta: "unknown")
    monkeypatch.setattr(PROCS, "snapshot", lambda: {1: init, 10: wrapper, 20: child})
    monkeypatch.setattr(sys, "argv", ["lody-session-tree", SESSION])

    code = CLI.main()

    output = capsys.readouterr().out
    assert code == 0, output
    assert "Agent tree (parent PID 10 excluded):" in output, output
    assert "\n20 node" in output, "the matched session process is the root"
    assert "\n10 node" not in output, "the unrelated wrapper must not be rendered"


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (
            ["--import", "data:text/javascript,globalThis.token='secret'", "app.js"],
            "node app.js",
        ),
        (["--require", "/opt/preload.js", "server.mjs"], "node server.mjs"),
        (["-mworker", "--token", "secret"], "python3 -m worker"),
    ],
)
def test_option_values_are_consumed_before_the_script(
    arguments: list[str],
    expected: str,
) -> None:
    """A preload module or attached ``-m`` value cannot become the label."""
    executable = "/usr/bin/node" if "-mworker" not in arguments else "/usr/bin/python3"
    label = LABELS.process_label(
        _process(20, 1, Path(executable).name, [executable, *arguments])
    )

    assert label == expected, "the script argument must follow its options"


def test_deeply_nested_metadata_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A decoder recursion failure cannot abort the tree report."""
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/lody")
    result = subprocess.CompletedProcess(
        [], 0, stdout="[" * 100000 + "]" * 100000, stderr=""
    )
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: result)

    with pytest.raises(LODY.LodyLookupError):
        LODY.session_metadata(argparse.Namespace(session_id=SESSION, workspace=None))


def test_unresolvable_absolute_script_still_renders() -> None:
    """A dangling symlink keeps its visible name instead of raising."""
    label = LABELS.process_label(
        _process(20, 1, "node", ["/usr/bin/node", "/opt/dangling.js"])
    )

    assert label == "node dangling.js", label
