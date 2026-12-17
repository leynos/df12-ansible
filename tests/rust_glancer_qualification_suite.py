"""Qualify the rust_glancer role against a real, fresh Claude Code process.

This module is deliberately not named ``test_*.py``. It downloads the pinned
upstream release, installs it with the role into a throwaway home directory and
runs the real ``claude`` command, so it needs the network, Claude Code and a Rust
toolchain, none of which the Molecule container has; ``tests/conftest.py``
excludes it from the default unit gate. The role's behaviour on a host is proved
by the Molecule scenario; this suite proves the part Molecule cannot, that
Claude Code itself loads the plugin the role wrote and that the language server
answers.

A local stub stands in for the model API (see ``rust_glancer_model_stub``), so
the run needs no credential and spends no inference quota. The fresh process is
started with no plugin-directory flag and no settings flag. The stub scripts one
cross-file go-to-definition and one find-references lookup, and waits out the
language server's cold indexing with a bounded retry. The suite never reads or
writes the operator's own Claude Code configuration.

Run it with::

    make test-rust-glancer-qualification
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest
from rust_glancer_model_stub import ModelStub, StepResult, ToolStep
from rust_glancer_qualification_support import (
    TRANSIENT_MARKERS,
    ServerProcess,
    apply_role,
    claude_environment,
    prepare_claude_home,
    run_claude,
    server_processes,
    tool_path,
    write_workspace,
)

# Cold indexing took a few seconds on the machine that qualified this role; the
# bound leaves ample room and still ends the run if indexing never finishes.
MAX_ATTEMPTS = 40
PAUSE_SECONDS = 2.0
# Both lookups use 1-based positions, as Claude Code's LSP tool does: `greet`
# at its call in main.rs, and at its definition in lib.rs.
DEFINITION: dict[str, object] = {
    "operation": "goToDefinition",
    "filePath": "src/main.rs",
    "line": 4,
    "character": 19,
}
REFERENCES: dict[str, object] = {
    "operation": "findReferences",
    "filePath": "src/lib.rs",
    "line": 2,
    "character": 8,
}
# Claude Code's rendering of the three references: the definition, the `use`
# in main.rs and the call. The columns are 1-based.
EXPECTED_REFERENCES = (
    "Found 3 references across 2 files:\n\n"
    "src/lib.rs:\n  Line 2:8\n\n"
    "src/main.rs:\n  Line 1:28\n  Line 4:19"
)
PROMPT = "Use the LSP tool as scripted."


@dataclasses.dataclass(slots=True)
class Session:
    """What one scripted Claude Code session produced."""

    returncode: int
    stderr: str
    results: list[StepResult]
    servers_at_result: list[list[ServerProcess]]


@pytest.fixture(scope="module", autouse=True)
def _require_tools() -> None:
    """Skip the module unless the tools it drives are present."""
    missing = [
        name for name in ("claude", "ansible-playbook", "cargo") if not tool_path(name)
    ]
    if missing:
        pytest.skip(f"qualification needs {', '.join(missing)} on PATH")


@pytest.fixture(scope="module")
def home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Provide a throwaway home directory, never the operator's own."""
    directory = tmp_path_factory.mktemp("qualification-home")
    assert directory != Path.home(), "the qualification must not use the real home"
    prepare_claude_home(directory)
    return directory


@pytest.fixture(scope="module")
def executable(home: Path) -> Path:
    """Locate the Rust Glancer executable the role installs."""
    return home / ".local/bin/rust-glancer"


def _session(
    home: Path, workspace: Path, executable: Path, steps: list[ToolStep]
) -> Session:
    """Run one fresh Claude Code process against a stub scripted with *steps*."""
    snapshots: list[list[ServerProcess]] = []

    def observe(_step: ToolStep, _text: str) -> None:
        """Record the language servers alive when a result came back."""
        snapshots.append(server_processes(executable))

    with ModelStub(steps, after_result=observe) as stub:
        completed = run_claude(workspace, claude_environment(home, stub.url), PROMPT)
        results = list(stub.results)
    return Session(completed.returncode, completed.stderr, results, snapshots)


def _lookup(arguments: dict[str, object]) -> ToolStep:
    """Build an LSP lookup step that waits out cold indexing, within a bound."""
    return ToolStep(
        "LSP",
        arguments,
        retry_while=TRANSIENT_MARKERS,
        max_attempts=MAX_ATTEMPTS,
        pause_seconds=PAUSE_SECONDS,
    )


@pytest.fixture(scope="module")
def glancer_session(
    home: Path, executable: Path, tmp_path_factory: pytest.TempPathFactory
) -> Session:
    """Install through the role, then run the scripted lookups in a fresh process."""
    first = apply_role(home, "rust_glancer")
    assert first.returncode == 0, first.output
    workspace = write_workspace(tmp_path_factory.mktemp("workspace") / "fixture")
    steps = [
        ToolStep("ToolSearch", {"query": "select:LSP"}),
        _lookup(DEFINITION),
        _lookup(REFERENCES),
    ]
    return _session(home, workspace, executable, steps)


def _answer(session: Session, operation: str) -> str:
    """Return the last result of the lookup with this LSP operation."""
    texts = [
        result.text
        for result in session.results
        if result.step.arguments.get("operation") == operation
    ]
    return texts[-1] if texts else ""


def test_a_second_run_of_the_role_changes_nothing(
    home: Path, glancer_session: Session
) -> None:
    """The role is idempotent against the real release it downloaded."""
    assert glancer_session.returncode == 0, glancer_session.stderr
    second = apply_role(home, "rust_glancer")

    assert second.returncode == 0, second.output
    assert second.changed == 0, second.output


def test_a_fresh_process_resolves_a_cross_file_definition(
    glancer_session: Session,
) -> None:
    """Go-to-definition from main.rs lands on the function in lib.rs."""
    definition = _answer(glancer_session, "goToDefinition")

    assert "src/lib.rs:2:8" in definition, (
        f"the definition was not resolved across files: {definition!r}"
    )
    assert not any(marker in definition for marker in TRANSIENT_MARKERS), (
        "the bounded retry ended while the server was still indexing"
    )


def test_a_fresh_process_finds_references_in_both_files(
    glancer_session: Session,
) -> None:
    """Find-references returns the definition and both uses."""
    references = _answer(glancer_session, "findReferences")

    assert references == EXPECTED_REFERENCES, (
        f"find-references did not return the definition and both uses: {references!r}"
    )


def test_the_answers_came_from_the_installed_glancer_server(
    executable: Path, glancer_session: Session
) -> None:
    """A server running the installed executable, under Claude Code, was alive.

    The only LSP server in the throwaway home is the plugin's, and the stub
    makes no other tool call, so an answer cannot have come from elsewhere; the
    process list shows which executable gave it, and what started it.
    """
    answered = [
        servers
        for result, servers in zip(
            glancer_session.results, glancer_session.servers_at_result, strict=True
        )
        if result.step.tool == "LSP"
        and not any(marker in result.text for marker in TRANSIENT_MARKERS)
    ]

    assert answered, "no lookup was answered"
    assert all(servers for servers in answered), (
        f"no process was running {executable} lsp when a lookup was answered"
    )
    assert any(
        "claude" in server.parent_command.lower()
        for servers in answered
        for server in servers
    ), "the server was not started by Claude Code"


def test_choosing_rust_analyzer_removes_the_server_from_new_sessions(
    home: Path, executable: Path, glancer_session: Session, tmp_path: Path
) -> None:
    """After rollback, a fresh process is offered no LSP tool and starts no server."""
    assert glancer_session.returncode == 0, glancer_session.stderr
    rollback = apply_role(home, "rust_analyzer")
    settings = json.loads((home / ".claude/settings.json").read_text(encoding="utf-8"))
    workspace = write_workspace(tmp_path / "fixture")
    session = _session(
        home, workspace, executable, [ToolStep("ToolSearch", {"query": "select:LSP"})]
    )

    assert rollback.returncode == 0, rollback.output
    assert settings["enabledPlugins"]["rust-glancer-lsp@df12-local-lsp"] is False, (
        "rollback must disable the Rust Glancer plugin in the user's settings"
    )
    assert any(
        "No matching deferred tools found" in result.text for result in session.results
    ), f"the LSP tool was still offered after rollback: {session.results!r}"
    assert not any(servers for servers in session.servers_at_result), (
        "a Rust Glancer server was started after rollback"
    )


def test_markers_are_the_documented_transients() -> None:
    """Negative control: the retry markers name the two known cold-start errors."""
    assert TRANSIENT_MARKERS == ("still being resolved", "could not be associated"), (
        "the retry markers changed; qualify the new wording before widening them"
    )
