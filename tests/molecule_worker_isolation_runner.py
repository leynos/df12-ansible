"""Drive the production scheduler against the disposable worker fixture.

:mod:`molecule_worker_isolation_fixture` builds the workspace. This module runs
the production ``molecule`` target in it, with the real scheduler and GNU Make,
and supplies the suffix input named by :class:`RunRequest`. The run is isolated
from the developer's environment and bounded in time; a run that exceeds the
bound is killed with its whole process group.
"""

from __future__ import annotations

import dataclasses
import os
import shutil
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs real Make.
import sys
import textwrap
import typing as typ

import molecule_worker_isolation_fixture as isolation_fixture
from molecule_worker_isolation_fixture import (
    MODE_COMMAND_LINE,
    MODE_GENERATED,
    RUNNER_SCRIPT,
    SCENARIOS,
    SUFFIX_MODES,
    FixtureTree,
    Invocation,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

DRIVER: typ.Final = "podman"
SCENARIO_TARGETS: typ.Final = tuple(
    f"molecule-scenario-shellcheck-{scenario}" for scenario in SCENARIOS
)

# The two workers must meet before either finishes, so a run that serialises
# them fails here rather than passing by accident.
BARRIER_TIMEOUT_SECONDS: typ.Final = 30.0
RUN_TIMEOUT_SECONDS: typ.Final = 120
BARRIER_TIMEOUT_RETURNCODE: typ.Final = 99

# Prerequisites the production target installs the toolchain and collections
# for. The fixture replaces Molecule and needs none of it, so GNU Make is told
# they are already up to date rather than running uv or Galaxy.
SKIPPED_PREREQUISITES: typ.Final = (
    "test-bdd-compatibility",
    "molecule-dependencies",
    "rsync",
)

# Make's own inherited state would reach the child invocation independently of
# the suffix under test, so the fixture starts from a clean make environment.
SCRUBBED_MAKE_VARIABLES: typ.Final = frozenset({
    "MAKEFLAGS",
    "MAKEOVERRIDES",
    "MAKELEVEL",
    "MFLAGS",
})


@dataclasses.dataclass(frozen=True, slots=True)
class RunRequest:
    """Describe one reproduction run of the production ``molecule`` target.

    Attributes
    ----------
    tree
        Workspace the run executes in.
    mode
        One of :data:`SUFFIX_MODES`.
    suffix
        Explicit suffix for the environment, command-line and ``MAKEFLAGS``
        modes; ignored by the generated mode.
    exit_code
        Status each fake ``test`` invocation returns after the barrier.
    extra_assignments
        Additional Make command-line assignments to propagate.
    """

    tree: FixtureTree
    mode: str = MODE_GENERATED
    suffix: str | None = None
    exit_code: int = 0
    extra_assignments: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True, slots=True)
class RunOutcome:
    """The status, combined output and records of one reproduction run.

    Attributes
    ----------
    returncode
        Exit status of the top-level Make invocation.
    output
        Combined standard output and standard error.
    records
        Invocations the fake Molecule recorded.
    """

    returncode: int
    output: str
    records: tuple[Invocation, ...]


def run_molecule(request: RunRequest) -> RunOutcome:
    """Run the production ``molecule`` target against the fixture.

    Parameters
    ----------
    request
        The workspace, suffix input mode and any status overrides.

    Returns
    -------
    RunOutcome
        The top-level status, combined output, and recorded invocations.

    Raises
    ------
    ValueError
        If *request.mode* is not one of :data:`SUFFIX_MODES`.
    """
    if request.mode not in SUFFIX_MODES:
        message = f"unknown suffix mode: {request.mode}"
        raise ValueError(message)
    _reset_records(request.tree)
    environment = _run_environment(request)
    command = _make_command(request)
    returncode, output = _run(command, environment=environment, cwd=request.tree.root)
    return RunOutcome(
        returncode=returncode,
        output=output,
        records=request.tree.records(),
    )


def _reset_records(tree: FixtureTree) -> None:
    """Remove records and barrier markers left by an earlier run."""
    for path in tree.records_directory.iterdir():
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()


def _run_environment(request: RunRequest) -> dict[str, str]:
    """Return the scrubbed environment the top-level Make invocation sees.

    Returns
    -------
    dict[str, str]
        Inherited environment without developer or Make state, plus the
        fixture's own coordinates and the requested suffix input.
    """
    tree = request.tree
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("ANSIBLE_", "MOLECULE_"))
        and name not in SCRUBBED_MAKE_VARIABLES
        and name not in {"PYTHONPATH", "CONTAINER_DRIVER"}
    }
    environment |= {
        "HOME": str(tree.home),
        "WORKER_ISOLATION_RECORDS": str(tree.records_directory),
        "WORKER_ISOLATION_SCENARIO_ROOT": str(tree.root),
        "WORKER_ISOLATION_BARRIER_TIMEOUT": str(BARRIER_TIMEOUT_SECONDS),
        "FAKE_MOLECULE_EXIT_CODE": str(request.exit_code),
        "FAKE_MOLECULE_TIMEOUT_CODE": str(BARRIER_TIMEOUT_RETURNCODE),
    }
    return _suffix_environment(environment, request)


def _suffix_environment(
    environment: dict[str, str], request: RunRequest
) -> dict[str, str]:
    """Add the suffix input that belongs to the request's mode.

    Returns
    -------
    dict[str, str]
        The same environment, carrying the mode's suffix input when it has one.
    """
    match request.mode:
        case isolation_fixture.MODE_ENVIRONMENT:
            environment["MOLECULE_INSTANCE_SUFFIX"] = request.suffix or ""
        case isolation_fixture.MODE_MAKEFLAGS:
            environment["MAKEFLAGS"] = (
                f"-- MOLECULE_INSTANCE_SUFFIX={request.suffix or ''}"
            )
    return environment


def _make_command(request: RunRequest) -> list[str]:
    """Return the top-level Make argument vector for *request*.

    Returns
    -------
    list[str]
        GNU Make invocation that runs the production ``molecule`` target with
        the fixture's overrides and the requested suffix input.
    """
    assignments = [
        f"MOLECULE={request.tree.fake_molecule}",
        f"MOLECULE_SCHEDULER_PYTHON={sys.executable}",
        f"MOLECULE_SCENARIO_RUNNER={RUNNER_SCRIPT}",
        "MOLECULE_SCENARIO_TARGETS=" + " ".join(SCENARIO_TARGETS),
        "MOLECULE_JOBS=2",
        f"MOLECULE_LOG_DIRECTORY={request.tree.log_directory}",
        f"MOLECULE_DRIVER={DRIVER}",
    ]
    if request.mode == MODE_COMMAND_LINE:
        assignments.append(f"MOLECULE_INSTANCE_SUFFIX={request.suffix or ''}")
    assignments.extend(request.extra_assignments)
    exclusions = [
        argument for target in SKIPPED_PREREQUISITES for argument in ("-o", target)
    ]
    return [
        "make",
        "--no-print-directory",
        *exclusions,
        "molecule",
        *assignments,
    ]


def _run(
    command: list[str], *, environment: dict[str, str], cwd: Path
) -> tuple[int, str]:
    """Run *command*, killing its whole process group if it exceeds the bound.

    Returns
    -------
    tuple[int, str]
        Exit status and combined output.

    Raises
    ------
    AssertionError
        If the run exceeds :data:`RUN_TIMEOUT_SECONDS`. The process group is
        killed first, so a stranded scheduler cannot outlive the test.
    """
    # ruff: ignore[subprocess-without-shell-equals-true] - a fixed argument
    # vector naming Make, run from the fixture workspace.
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            output, _ = process.communicate(timeout=RUN_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, _ = process.communicate()
            message = textwrap.dedent(
                f"""\
                the fixture run exceeded {RUN_TIMEOUT_SECONDS}s and was killed
                {output}"""
            )
            raise AssertionError(message) from None
        return process.returncode, output
