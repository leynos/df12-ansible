"""Scripted Claude Code sessions for the Rust Glancer qualification suites.

One session is one fresh headless ``claude`` process against a local stub that
stands in for the model API. The stub issues the scripted tool calls; this
module records what each returned and which language servers were alive when it
did, so a suite can say which server answered and which never started.
"""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

from rust_glancer_model_stub import ModelStub, StepResult, ToolStep
from rust_glancer_qualification_support import (
    TRANSIENT_MARKERS,
    ServerProcess,
    claude_environment,
    run_claude,
    server_processes,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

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
RUST_ANALYZER_NAME = "rust-analyzer"


@dataclasses.dataclass(slots=True)
class Session:
    """What one scripted Claude Code session produced.

    Attributes
    ----------
    returncode : int
        The exit status of the ``claude`` process.
    stderr : str
        What the process wrote to its standard error.
    results : list[StepResult]
        The outcome of each scripted tool call, in order.
    servers_at_result : list[list[ServerProcess]]
        For each result, the Rust Glancer server processes alive when the model
        stub received it.
    rust_analyzer_seen : int
        The most rust-analyzer processes seen alive at once for this session.
    rust_analyzer_starts : int
        How many times the recording shim was started.
    """

    returncode: int
    stderr: str
    results: list[StepResult]
    servers_at_result: list[list[ServerProcess]]
    rust_analyzer_seen: int
    rust_analyzer_starts: int


def lookup(arguments: dict[str, object]) -> ToolStep:
    """Build an LSP lookup step that waits out cold indexing, within a bound.

    Parameters
    ----------
    arguments : dict[str, object]
        The LSP tool's input: ``operation``, ``filePath`` and the 1-based
        ``line`` and ``character`` of the symbol, as Claude Code's tool takes
        them.

    Returns
    -------
    ToolStep
        The scripted call, retried while the server reports a transient error.
    """
    return ToolStep(
        "LSP",
        arguments,
        retry_while=TRANSIENT_MARKERS,
        max_attempts=MAX_ATTEMPTS,
        pause_seconds=PAUSE_SECONDS,
    )


def rust_analyzer_processes(home: Path) -> int:
    """Count the live rust-analyzer processes that belong to the throwaway home.

    A process counts only when its environment names *home* as ``HOME``, so a
    rust-analyzer the operator's own editor is running is not mistaken for one
    the session started.

    Parameters
    ----------
    home : Path
        The throwaway home directory the session runs with.

    Returns
    -------
    int
        The number of processes whose executable or first argument is named
        ``rust-analyzer``.
    """
    wanted = f"HOME={home}".encode()
    count = 0
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            exe = (entry / "exe").resolve().name
            argv0 = (entry / "cmdline").read_bytes().split(b"\0")[0]
            environment = (entry / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        launched_as = Path(argv0.decode(errors="replace")).name
        if RUST_ANALYZER_NAME in {exe, launched_as} and wanted in environment:
            count += 1
    return count


def run_session(
    home: Path,
    workspace: Path,
    steps: list[ToolStep],
    *,
    shim_dir: Path | None = None,
) -> Session:
    """Run one fresh Claude Code process against a stub scripted with *steps*.

    Parameters
    ----------
    home : Path
        The throwaway home directory.
    workspace : Path
        The directory the process runs in.
    steps : list[ToolStep]
        The scripted tool calls.
    shim_dir : Path | None
        A directory placed first on ``PATH``. A ``rust-analyzer`` script there
        records each start in ``starts.log``.

    Returns
    -------
    Session
        The results and the server snapshots.
    """
    executable = home / ".local/bin/rust-glancer"
    snapshots: list[list[ServerProcess]] = []
    rust_analyzer_counts: list[int] = []

    def observe(_step: ToolStep, _text: str) -> None:
        """Record the language servers alive when a result came back."""
        snapshots.append(server_processes(executable))
        rust_analyzer_counts.append(rust_analyzer_processes(home))

    with ModelStub(steps, after_result=observe) as stub:
        environment = claude_environment(home, stub.url)
        if shim_dir is not None:
            environment["PATH"] = f"{shim_dir}:{environment['PATH']}"
        completed = run_claude(workspace, _frozen(environment), PROMPT)
        results = list(stub.results)
    starts = 0
    if shim_dir is not None and (shim_dir / "starts.log").exists():
        starts = len((shim_dir / "starts.log").read_text(encoding="utf-8").split())
    return Session(
        completed.returncode,
        completed.stderr,
        results,
        snapshots,
        max(rust_analyzer_counts, default=0),
        starts,
    )


def _frozen(environment: dict[str, str]) -> cabc.Mapping[str, str]:
    """Return *environment* as a read-only mapping.

    Returns
    -------
    Mapping[str, str]
        The same entries.
    """
    return dict(environment)
