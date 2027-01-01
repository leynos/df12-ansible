"""Qualify ``permissions.denyInsteadOfPrompting`` against a real Claude Code.

This module is deliberately not named ``test_*.py``: it runs the ``claude``
command, which the default unit gate does not have, so ``tests/conftest.py``
excludes it from collection. It asks what the role's unit tests cannot: whether
Claude Code loads the settings the role wrote, and whether a call that would
wait for an answer is then denied.

Each session is a fresh headless process with its own ``HOME`` and
``CLAUDE_CONFIG_DIR``, so the operator's configuration is neither read nor
written. A local stub stands in for the model API, so no credential is read and
no inference is spent. The process has a permission host
(``--permission-prompt-tool stdio``) that never answers: without the setting the
call waits on it, and the session is stopped as soon as it asks. The only
commands used are ``touch`` calls inside the throwaway workspace.

Run it with::

    make test-claude-prompt-denial-qualification
"""

from __future__ import annotations

import dataclasses
import json
import queue
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - Runs the CLI under qualification.
import threading
import time
import typing as typ

import pytest
from codex_config_support import harness_for, variables
from rust_glancer_model_stub import ModelStub, ToolStep

if typ.TYPE_CHECKING:
    from pathlib import Path

pytest_plugins = ("codex_config_support",)

# Bounds one session; a run that neither asks nor finishes by then has hung.
SESSION_SECONDS: typ.Final = 90
UNLISTED: typ.Final = "touch unlisted-marker"
DENIED: typ.Final = "touch denied-marker"


@dataclasses.dataclass(frozen=True, slots=True)
class Outcome:
    """What one session did with its single tool call."""

    asked: bool
    denials: list[str]
    answered: bool = False
    # Why each call was denied, as the CLI reports it: ``rule`` for a deny
    # rule, ``asyncAgent`` for a call that had nobody to ask.
    reasons: list[str] = dataclasses.field(default_factory=list)


def _claude() -> str:
    """Return the ``claude`` on ``PATH``, or skip the test."""
    found = shutil.which("claude")
    if found is None:
        pytest.skip("qualification needs claude on PATH")
    return found


def _lines(process: subprocess.Popen[str]) -> queue.Queue[str | None]:
    """Collect the process's output on a thread, ending with ``None``."""
    collected: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        """Move each line, then the end marker, onto the queue."""
        assert process.stdout is not None, "stdout is piped"
        for line in process.stdout:
            collected.put(line)
        collected.put(None)

    threading.Thread(target=pump, daemon=True).start()
    return collected


def _watch(process: subprocess.Popen[str]) -> Outcome:
    """Read events until the session asks for permission or reports a result."""
    lines = _lines(process)
    deadline = time.monotonic() + SESSION_SECONDS
    reasons: list[str] = []
    while (line := lines.get(timeout=max(deadline - time.monotonic(), 0))) is not None:
        event = json.loads(line)
        if event.get("type") == "control_request":
            return Outcome(asked=True, denials=[])
        if event.get("subtype") == "permission_denied":
            reasons.append(str(event["decision_reason_type"]))
        if event.get("type") == "result":
            denials = [
                str(entry["tool_input"]["command"])
                for entry in event["permission_denials"]
            ]
            return Outcome(asked=False, denials=denials, reasons=reasons)
    return pytest.fail("the session ended without a result")


def _session(home: Path, command: str) -> Outcome:
    """Have a fresh Claude Code call ``Bash`` with *command* and report."""
    workspace = home / "workspace"
    workspace.mkdir(exist_ok=True)
    with (
        ModelStub([ToolStep("Bash", {"command": command})]) as stub,
        subprocess.Popen(  # ruff: ignore[subprocess-without-shell-equals-true] - Fixed argv, no shell.
            [
                _claude(),
                "-p",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--permission-mode",
                "default",
                "--permission-prompt-tool",
                "stdio",
                "--strict-mcp-config",
            ],
            cwd=workspace,
            env={
                "PATH": "/usr/bin:/bin",
                "HOME": str(home),
                "CLAUDE_CONFIG_DIR": str(home / "config"),
                "ANTHROPIC_BASE_URL": stub.url,
                "ANTHROPIC_API_KEY": "placeholder-key",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "DISABLE_AUTOUPDATER": "1",
            },
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as process,
    ):
        try:
            assert process.stdin is not None, "stdin is piped"
            message = {"role": "user", "content": "Run the command as scripted."}
            process.stdin.write(json.dumps({"type": "user", "message": message}))
            process.stdin.write("\n")
            process.stdin.flush()
            outcome = _watch(process)
            # The stub saw a result for its call, so the call was really made.
            return dataclasses.replace(outcome, answered=bool(stub.results))
        finally:
            process.kill()


def _seed(home: Path) -> Path:
    """Give the throwaway configuration an explicit deny rule."""
    config = home / "config"
    config.mkdir(exist_ok=True)
    settings = config / "settings.json"
    settings.write_text(
        json.dumps({"permissions": {"deny": [f"Bash({DENIED})"]}}), encoding="utf-8"
    )
    return config


def _apply_role(tmp_path: Path, home: Path) -> None:
    """Write the setting with the production role tasks and the real CLI."""
    result = harness_for(tmp_path, "agent_tools", "claude_prompt_denial").converge(
        variables(
            home,
            agent_tools_claude_deny_instead_of_prompting=True,
            agent_tools_claude_config_dir=str(home / "config"),
            agent_tools_claude_executable=_claude(),
        )
    )
    assert result.is_successful(), result


def test_without_the_setting_the_call_waits_for_an_answer(home: Path) -> None:
    """The control: an unlisted command asks the permission host and waits.

    Parameters
    ----------
    home : Path
        The throwaway home.
    """
    _seed(home)

    outcome = _session(home, UNLISTED)

    assert outcome.asked, outcome
    assert not (home / "workspace/unlisted-marker").exists(), "nothing ran"


def test_with_the_role_setting_the_call_is_denied(tmp_path: Path, home: Path) -> None:
    """The loaded setting denies the same command without asking anyone.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The throwaway home.
    """
    _seed(home)
    _apply_role(tmp_path, home)

    outcome = _session(home, UNLISTED)

    assert outcome == Outcome(
        asked=False, denials=[UNLISTED], answered=True, reasons=["asyncAgent"]
    ), outcome
    assert not (home / "workspace/unlisted-marker").exists(), "nothing ran"


@pytest.mark.parametrize(
    "with_setting", [False, True], ids=("rule-alone", "rule-and-setting")
)
def test_an_explicit_deny_rule_still_denies(
    tmp_path: Path, home: Path, *, with_setting: bool
) -> None:
    """The rule denies by itself, and stays the reason with the setting on.

    The CLI reports why it denied a call. The reason is ``rule`` here and
    ``asyncAgent`` for a call the setting denies, so the two cannot be
    mistaken for each other.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The throwaway home.
    with_setting : bool
        Whether the role has written the setting.
    """
    _seed(home)
    if with_setting:
        _apply_role(tmp_path, home)

    outcome = _session(home, DENIED)

    assert outcome == Outcome(
        asked=False, denials=[DENIED], answered=True, reasons=["rule"]
    ), outcome
    assert not (home / "workspace/denied-marker").exists(), "nothing ran"
