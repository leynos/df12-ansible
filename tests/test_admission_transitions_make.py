"""Contracts for the explicit admission-transition Make target.

The target is the only supported way to run the expensive suite, so its shape
is pinned: the locked BDD runner, the evidence plugin and the exact suite path.
The suite must also stay out of directory collection, because `make test` runs
pytest with `--doctest-modules`, which would otherwise import and run it.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest
from admission_transition_suite import REQUIRED_NODE_IDS

REPO_ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = REPO_ROOT / "Makefile"
TARGET = "test-admission-transitions"
SUITE = "tests/admission_transition_suite.py"
PLUGIN = "admission_transition_evidence"
TRACE_PREFIX = ".uv-cache/admission-transitions-trace-"


def _dry_run(target: str, *overrides: str) -> str:
    """Return ``make -n`` output for one target, with optional ``VAR=value``."""
    # The caller's own worker option must not decide what the Makefile default
    # prints; a test that wants one passes it as an override.
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != "PYTEST_ADMISSION_XDIST"
    }
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", target, *overrides],
        cwd=REPO_ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _commands(output: str) -> list[list[str]]:
    """Return argument vectors printed by ``make -n``."""
    joined = output.replace("\\\n", " ")
    return [
        shlex.split(line)
        for line in joined.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _execution(command: list[str]) -> list[str]:
    """Return the executable and arguments after environment assignments."""
    index = 0
    while index < len(command) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", command[index]):
        index += 1
    return command[index:]


def _is_suite_run(command: list[str]) -> bool:
    """Return whether *command* is the locked suite invocation."""
    invocation = _execution(command)
    if not invocation or PurePosixPath(invocation[0]).name != "uv":
        return False
    if invocation[1:4] != ["run", "--locked", "--project"]:
        return False
    project = PurePosixPath(invocation[4])
    if project.name != "molecule-bdd" or project.parent.name != "tools":
        return False
    if invocation[5] != "--python":
        return False
    arguments = invocation[7:]
    # The worker flag is a tuning knob, not part of what this contract protects.
    if "-n" in arguments:
        index = arguments.index("-n")
        del arguments[index : index + 2]
    return arguments == [
        "pytest",
        "-v",
        "-p",
        PLUGIN,
        SUITE,
    ]


def _the_suite_run(*overrides: str) -> list[str]:
    """Return the one suite invocation the target prints."""
    matches = [
        command
        for command in _commands(_dry_run(TARGET, *overrides))
        if _is_suite_run(command)
    ]
    assert len(matches) == 1, f"expected one suite invocation, found {matches}"
    return matches[0]


def test_the_target_runs_the_locked_suite_with_the_evidence_plugin() -> None:
    """The target names the locked project, the plugin and the suite."""
    command = _the_suite_run()

    assert "PYTHONPATH=tests:ansible" in command, (
        "the plugin and the suite modules must be importable before collection"
    )
    assert any(
        argument.startswith("ADMISSION_TRANSITION_TRACE=") for argument in command
    ), "the run must name the trace file the evidence plugin reads"
    assert any(
        TRACE_PREFIX in argument and argument.endswith(".json") for argument in command
    ), "the trace path must be a per-invocation file under .uv-cache"


def _worker_arguments(command: list[str]) -> list[str]:
    """Return the ``-n`` option and its value, or nothing when absent."""
    if "-n" not in command:
        return []
    index = command.index("-n")
    return command[index : index + 2]


def test_the_target_defaults_to_two_workers() -> None:
    """The expensive suite pays for two workers on a two-core runner."""
    assert _worker_arguments(_the_suite_run()) == ["-n", "2"], (
        "the target must default to -n 2"
    )


def test_an_empty_worker_option_runs_the_suite_serially() -> None:
    """Emptying ``PYTEST_ADMISSION_XDIST`` removes the worker option."""
    assert _worker_arguments(_the_suite_run("PYTEST_ADMISSION_XDIST=")) == [], (
        "an empty PYTEST_ADMISSION_XDIST must leave pytest serial"
    )


def test_the_worker_option_can_be_overridden() -> None:
    """A caller can choose another worker count."""
    command = _the_suite_run("PYTEST_ADMISSION_XDIST=-n 4")

    assert _worker_arguments(command) == ["-n", "4"], (
        "PYTEST_ADMISSION_XDIST must reach pytest"
    )


def test_the_target_is_declared_phony() -> None:
    """The target is declared phony so a same-named file cannot satisfy it."""
    makefile = MAKEFILE.read_text(encoding="utf-8")
    phony = re.search(r"^\.PHONY:(?P<body>(?:.*\\\n)*.*)$", makefile, re.MULTILINE)
    assert phony is not None, "the Makefile must declare a .PHONY list"
    assert TARGET in phony["body"], f"{TARGET} must be declared .PHONY"


def test_the_default_gate_does_not_run_the_suite() -> None:
    """``make test`` must not invoke the expensive suite."""
    assert "admission_transition_suite" not in _dry_run("test"), (
        "the default unit gate must leave the real-role suite to its own target"
    )


def test_directory_collection_excludes_the_suite(tmp_path: Path) -> None:
    """The suite's test functions are not collected by a directory run."""
    del tmp_path
    environment = {
        name: value
        for name, value in os.environ.items()
        if name != "ADMISSION_TRANSITION_SUITE"
    }
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--doctest-modules",
            "--collect-only",
            "-q",
            "tests",
            "-p",
            "no:cacheprovider",
        ],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        env=environment,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    assert "admission_transition_suite" not in result.stdout, (
        "the suite must be excluded from directory collection"
    )


def test_required_nodes_match_collection() -> None:
    """Every required node id names a collected case, and no case is unlisted."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", SUITE],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    collected = {
        line.strip() for line in result.stdout.splitlines() if line.startswith("tests/")
    }
    assert collected == set(REQUIRED_NODE_IDS), (
        "the required node list must match the suite exactly"
    )


def _replace_executable(command: list[str], executable: str) -> list[str]:
    """Replace a command's executable while keeping its environment."""
    invocation = _execution(command)
    return [*command[: len(command) - len(invocation)], executable, *invocation[1:]]


@pytest.mark.parametrize("program", ["echo", "true", ":"])
def test_a_no_op_that_keeps_pytest_arguments_does_not_run_the_suite(
    program: str,
) -> None:
    """A no-op recipe cannot satisfy the contract by carrying its arguments."""
    command = _the_suite_run()

    assert not _is_suite_run(_replace_executable(command, program)), (
        f"{program} must not count as running the suite"
    )
