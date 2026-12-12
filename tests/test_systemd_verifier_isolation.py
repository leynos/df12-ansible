"""Keep real systemd verification outside ordinary host-side pytest suites."""

from __future__ import annotations

import ast
import collections.abc as cabc
import subprocess
from pathlib import Path

import pytest
from conftest import REPO_ROOT
from systemd_verifier_guard import reject_host_verifier


def _python_sources(roots: tuple[Path, ...]) -> cabc.Iterator[Path]:
    """Enumerate repository sources without traversing cached environments."""
    for root in roots:
        for source in root.rglob("*.py"):
            if any(part.startswith(".") for part in source.relative_to(root).parts):
                continue
            yield source


def _is_literal_verifier_command(node: ast.List | ast.Tuple) -> bool:
    """Identify a literal argv containing a real unit verifier command."""
    words = [
        item.value
        for item in node.elts
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    ]
    return any(Path(word).name == "systemd-analyze" for word in words) and bool(
        {"verify", "--verify"}.intersection(words)
    )


def _literal_words(node: ast.AST) -> tuple[str | bytes, ...]:
    """Extract literal command words without evaluating expressions."""
    match node:
        case ast.Constant(value=str() | bytes() as value):
            return (value,)
        case ast.List(elts=elements) | ast.Tuple(elts=elements):
            return tuple(
                word for element in elements for word in _literal_words(element)
            )
        case _:
            return ()


def _is_literal_process_verifier(node: ast.Call) -> bool:
    """Identify verifier strings passed to known process-creation APIs."""
    match node.func:
        case ast.Attribute(attr=name) | ast.Name(id=name):
            pass
        case _:
            return False
    if name not in {
        "run",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "system",
        "execv",
        "execve",
        "execl",
        "execlp",
        "execlpe",
        "execvp",
        "execvpe",
        "posix_spawn",
        "posix_spawnp",
        "spawnv",
        "spawnve",
        "spawnvp",
        "spawnvpe",
        "spawnl",
        "spawnle",
        "spawnlp",
        "spawnlpe",
    }:
        return False
    words = tuple(word for argument in node.args for word in _literal_words(argument))
    words += tuple(
        word
        for keyword in node.keywords
        if keyword.arg == "executable"
        for word in _literal_words(keyword.value)
    )
    try:
        reject_host_verifier("subprocess.Popen", (None, words))
    except RuntimeError:
        return True
    return False


def _verifier_locations(source: Path) -> list[str]:
    """Locate literal verifier arguments without executing the source."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    return [
        f"{source.relative_to(REPO_ROOT)}:{node.lineno}"
        for node in ast.walk(tree)
        if (
            isinstance(node, ast.List | ast.Tuple)
            and _is_literal_verifier_command(node)
        )
        or (isinstance(node, ast.Call) and _is_literal_process_verifier(node))
    ]


def _normalize_make_target(value: str) -> str:
    """Remove insignificant trailing whitespace from captured Makefile text."""
    return "\n".join(line.rstrip() for line in value.splitlines())


def test_ordinary_tests_do_not_embed_systemd_verifier_commands() -> None:
    """Reject verifier commands anywhere in the ordinary Python test roots.

    This guard reads source rather than executing it: even the old fixture's
    skip probe must never run against a live user manager. Real parser checks
    belong in container-owned Molecule playbooks.
    """
    roots = (
        REPO_ROOT / "tests",
        REPO_ROOT / "python",
        REPO_ROOT / "scripts/tests",
        REPO_ROOT / "ansible/ansible_collections",
        # The scenario-owned observation module resolves its parser through
        # `get_bin_path`, so its argv is not a literal this scan can see; the
        # runtime audit guard and that module's own tests cover the shape it
        # builds. Scanning the directory still keeps a literal verifier
        # command, or a direct process call, from appearing there.
        REPO_ROOT
        / "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/rocky10-codegraph-daemon/library",
    )
    violations = [
        location
        for source in _python_sources(roots)
        for location in _verifier_locations(source)
    ]
    assert not violations, f"host-side verifier commands: {violations}"


@pytest.mark.parametrize(
    "script",
    [
        "os.system('systemd-analyze --user verify probe.service')",
        "subprocess.run('true&&systemd-analyze --user verify probe.service', shell=True)",
    ],
)
def test_source_guard_identifies_literal_shell_process_calls(script: str) -> None:
    """Inspect inert source strings without ever executing their commands."""
    source = REPO_ROOT / "tests" / "never-executed-verifier-probe.py"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", lambda *_args, **_kwargs: script)
        violations = _verifier_locations(source)
    assert violations == ["tests/never-executed-verifier-probe.py:1"], (
        "literal shell commands need the same static guard as argv lists"
    )


@pytest.mark.parametrize(
    "command",
    [
        "/never-executed/systemd-analyze --user verify probe.service",
        "systemd-analyze --user --verify probe.service",
        "sh -c 'systemd-analyze --user verify probe.service'",
    ],
)
def test_audit_guard_refuses_verifier_before_process_creation(command: str) -> None:
    """Refuse both argv and shell forms without starting any subprocess."""
    with pytest.raises(RuntimeError, match="Host systemd verification is prohibited"):
        reject_host_verifier(
            "subprocess.Popen", ("unused", command.split(), None, None)
        )


def test_audit_guard_allows_version_and_unrelated_commands() -> None:
    """Keep read-only version probes and unrelated subprocesses available."""
    reject_host_verifier(
        "subprocess.Popen", ("unused", ["systemd-analyze", "--version"], None, None)
    )
    reject_host_verifier(
        "subprocess.Popen", ("unused", ["systemctl", "--user", "show"], None, None)
    )
    reject_host_verifier("open", ())


def test_session_guard_blocks_a_real_spawn_attempt() -> None:
    """Prove the installed session hook stops process creation, not just parsing.

    The executable deliberately does not exist. Even a broken guard cannot
    reach the host verifier; the expected error proves the audit hook runs
    before the operating system attempts exec.
    """
    command = "/never-executed/systemd-analyze --user verify probe.service"
    with pytest.raises(RuntimeError, match="Host systemd verification is prohibited"):
        subprocess.run(command.split(), check=False)


def test_make_test_never_enables_host_manager_acceptance() -> None:
    """Protect the ordinary gate from the explicit host acceptance switch.

    The host acceptance switch belonged to the rust-cleanup package, which now
    lives in its own repository; the ordinary run still selects no host-manager
    test.
    """
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    ordinary = _normalize_make_target(
        makefile.split("\ntest: ", 1)[1].split("\ntest-podman:", 1)[0]
    )
    assert "RUST_CLEANUP_HOST_ACCEPTANCE=1" not in ordinary, (
        "ordinary tests must never enable rust-cleanup host acceptance"
    )
    assert "systemd_user" not in ordinary, (
        "the public ordinary run must not select host-manager tests"
    )


@pytest.mark.parametrize(
    "executable",
    [b"/never-executed/systemd-analyze", Path("/never-executed/systemd-analyze")],
)
def test_guard_handles_bytes_and_path_executables(executable: bytes | Path) -> None:
    """Reject the other executable forms that Python subprocess accepts."""
    with pytest.raises(RuntimeError, match="Host systemd verification is prohibited"):
        reject_host_verifier(
            "subprocess.Popen",
            (executable, [executable, "--user", "verify"], None, None),
        )


def test_session_guard_checks_the_actual_executable_override() -> None:
    """Block a verifier hidden behind an argv alias before attempting exec.

    The executable does not exist, so a failed guard cannot run a real verifier.
    Python's executable override is part of the audit event even when argv[0]
    names a different program.
    """
    executable = "/never-executed/systemd-analyze"
    command = ["alias", "--user", "verify", "probe.service"]
    with pytest.raises(RuntimeError, match="Host systemd verification is prohibited"):
        subprocess.run(command, executable=executable, check=False)
