"""Keep the report's Lody boundary on its fixed read-only allowlist."""

from __future__ import annotations

import argparse
import json
import subprocess

import pytest
from lody_diagnostics_import import load

LODY = load("lody_session_report_lody")["lody_session_report_lody"]
SESSION = "11111111-1111-1111-1111-111111111111"


def _options(*, sync: bool = False) -> argparse.Namespace:
    """Build the options the boundary reads, without a real CLI.

    Returns
    -------
    argparse.Namespace
        Options naming a fixed CLI path and a short timeout.
    """
    return argparse.Namespace(lody="/usr/bin/lody", sync=sync, timeout=5)


def _record(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict,
    *,
    returncode: int = 0,
) -> list[list[str]]:
    """Stand in for the CLI and record each argument vector it receives.

    Returns
    -------
    list[list[str]]
        The argv of every invocation the boundary attempted.
    """
    calls: list[list[str]] = []

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        """Record the vector and return the scripted response."""
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv, returncode, stdout=json.dumps(payload), stderr=""
        )

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_session_reads_append_the_fixed_json_and_offline_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every allowed operation receives this command's own response flags."""
    calls = _record(monkeypatch, {"ok": True, "session": {"id": SESSION}})

    result = LODY.cli(
        ["session", "show", SESSION, "--workspace", "workspace"], _options()
    )

    assert result["ok"] is True, "a successful response must be returned"
    assert calls[0][-2:] == ["--json", "--offline"], (
        "the boundary owns the response flags and defaults to the local cache"
    )


def test_sync_omits_the_offline_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    """A syncing read must reach the daemon instead of the local cache."""
    calls = _record(monkeypatch, {"ok": True, "sessions": []})

    LODY.cli(["session", "list", "--workspace", "workspace"], _options(sync=True))

    assert calls[0][-1] == "--json", "the JSON flag is still required"
    assert "--offline" not in calls[0], "sync reads must not be served offline"


def test_workspace_listing_is_allowed_without_the_offline_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Workspace enumeration is the one operation with no cached form."""
    calls = _record(monkeypatch, {"ok": True, "workspaces": []})

    LODY.cli(["workspace", "list"], _options())

    assert calls[0][1:3] == ["workspace", "list"], "the operation is passed through"
    assert "--offline" not in calls[0], "workspace listing is always live"


@pytest.mark.parametrize(
    "arguments",
    [
        ["session", "archive", SESSION],
        ["workspace", "delete", "workspace"],
        ["project", "list"],
        [],
    ],
)
def test_unreviewed_operations_are_rejected_before_execution(
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
) -> None:
    """A vector outside the allowlist must never reach a subprocess."""

    def refuse(*_args: object, **_kwargs: object) -> object:
        """Fail the test if the boundary starts a process."""
        pytest.fail("the boundary must not execute a rejected vector")

    monkeypatch.setattr(subprocess, "run", refuse)

    with pytest.raises(LODY.LodyCliError):
        LODY.cli(arguments, _options())


@pytest.mark.parametrize("flag", ["--json", "--offline", "--sync"])
def test_response_flags_cannot_be_supplied_by_a_caller(
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
) -> None:
    """The fixed response flags stay owned by the boundary module."""
    calls = _record(monkeypatch, {"ok": True})

    with pytest.raises(LODY.LodyCliError):
        LODY.cli(["session", "show", SESSION, flag], _options())

    assert not calls, "a caller-supplied response flag must not start a process"


def test_unsuccessful_or_unusable_output_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed exit or an envelope that is not ``ok`` cannot be reported as data."""
    _record(monkeypatch, {"ok": False}, returncode=0)
    with pytest.raises(LODY.LodyCliError):
        LODY.cli(["session", "show", SESSION], _options())

    _record(monkeypatch, {"ok": True}, returncode=2)
    with pytest.raises(LODY.LodyCliError):
        LODY.cli(["session", "show", SESSION], _options())
