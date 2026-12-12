"""Check the worker count the Makefile hands to the scenario scheduler.

The default is computed on the host from ``nproc``, falling back to ``getconf``
and then to a single processor, and is divided by three and clamped between two
and ten before it reaches the scheduler. That concurrency is therefore an
environment fact no unit test can observe directly, and the Makefile's only
existing guard is a substring check that ``MOLECULE_JOBS`` is assigned
somewhere.

These tests drive the real ``make molecule`` target with fake CPU-discovery,
dependency-install, and scheduler commands, then read the count back from the
scheduler's own argument vector. Asserting on the argument vector rather than
on the recipe's banner keeps the check on the value that is actually passed.
"""

from __future__ import annotations

import collections.abc as cabc
import json
import os
import subprocess
import typing as typ
from pathlib import Path

import pytest
from coderabbit_cli_test_utils import REPO_ROOT

MAKE_TIMEOUT_SECONDS = 120
PROCESSOR_COUNT_COMMAND = "nproc"
PROCESSOR_COUNT_FALLBACK_COMMAND = "getconf"
JOBS_VARIABLE = "MOLECULE_JOBS"
COMMAND_LOG_VARIABLE = "MAKE_COMMAND_LOG"


def _write_command(path: Path, body: str) -> Path:
    """Write an executable ``/bin/sh`` command with *body*.

    Returns
    -------
    Path
        Path of the written command.
    """
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _cpu_command_body(cpu_count: int | None) -> str:
    """Return a shell body reporting *cpu_count*, or failing when it is ``None``.

    Returning nothing on failure matters: the Makefile captures the failing
    command's standard output, so a command that printed a count before failing
    would still supply one.

    Returns
    -------
    str
        Shell body for a fake CPU-discovery command.
    """
    if cpu_count is None:
        return "exit 1"
    return f"printf '%s\\n' {cpu_count}"


def _write_recorder(path: Path) -> None:
    """Write a fake command that appends its argument vector to a JSON log."""
    path.write_text(
        """#!/usr/bin/env python3
import json
import os
import sys

with open(os.environ["MAKE_COMMAND_LOG"], "a", encoding="utf-8") as log_file:
    print(json.dumps(sys.argv[1:]), file=log_file)
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _recorded_invocations(log_path: Path) -> list[list[str]]:
    """Return the argument vectors the fake commands recorded.

    Returns
    -------
    list[list[str]]
        One argument vector per recorded invocation, in invocation order.
    """
    return [
        typ.cast("list[str]", json.loads(line))
        for line in log_path.read_text(encoding="utf-8").splitlines()
    ]


def _scheduler_arguments(
    invocations: cabc.Sequence[cabc.Sequence[str]],
) -> cabc.Sequence[str]:
    """Return the argument vector of the run's single scheduler invocation.

    Returns
    -------
    cabc.Sequence[str]
        Argument vector the Makefile passed to the scheduler.
    """
    scheduler_invocations = [argv for argv in invocations if "--jobs" in argv]
    assert len(scheduler_invocations) == 1, (
        f"expected exactly one scheduler invocation, got {invocations!r}"
    )
    return scheduler_invocations[0]


def _passed_jobs(invocations: cabc.Sequence[cabc.Sequence[str]]) -> int:
    """Return the worker count passed to the scheduler.

    Returns
    -------
    int
        Value following ``--jobs`` on the scheduler command line.
    """
    arguments = list(_scheduler_arguments(invocations))
    return int(arguments[arguments.index("--jobs") + 1])


def _assert_dependency_command_ran(
    invocations: cabc.Sequence[cabc.Sequence[str]],
) -> None:
    """Assert the aggregate target installed dependencies before scheduling.

    ``molecule-dependencies`` installs the collection once and every scenario
    target inherits that one install, so a second install would mean the run is
    paying for it twice while a later index would mean a scenario reached Make
    before its dependencies existed. Both are asserted on the recorded order
    rather than on the presence of a command.
    """
    install_indices = [
        index
        for index, argv in enumerate(invocations)
        if "collection" in argv and "install" in argv
    ]
    scheduler_indices = [
        index for index, argv in enumerate(invocations) if "--jobs" in argv
    ]
    assert len(install_indices) == 1, (
        f"molecule-dependencies must run exactly once: {invocations!r}"
    )
    assert len(scheduler_indices) == 1, (
        f"the scheduler must run exactly once: {invocations!r}"
    )
    assert install_indices[0] < scheduler_indices[0], (
        f"molecule-dependencies must run before the scheduler: {invocations!r}"
    )


def _run_molecule(
    tmp_path: Path,
    *,
    cpu_count: int | None,
    fallback_cpu_count: int | None = None,
    jobs: int | None = None,
) -> list[list[str]]:
    """Run ``make molecule`` against fake CPU, dependency, and scheduler commands.

    Returns
    -------
    list[list[str]]
        Argument vectors the fake commands recorded, in invocation order.
    """
    command_directory = tmp_path / "fake-commands"
    command_directory.mkdir()
    _write_command(
        command_directory / PROCESSOR_COUNT_COMMAND,
        _cpu_command_body(cpu_count),
    )
    _write_command(
        command_directory / PROCESSOR_COUNT_FALLBACK_COMMAND,
        _cpu_command_body(fallback_cpu_count),
    )
    recorder = command_directory / "fake-command.py"
    _write_recorder(recorder)
    log_path = tmp_path / "command-log.jsonl"
    # An exported MOLECULE_JOBS would be imported by Make as an already-set
    # variable, so `?=` would leave the default untested.
    environment = {
        key: value for key, value in os.environ.items() if key != JOBS_VARIABLE
    } | {
        "PATH": f"{command_directory}{os.pathsep}{os.environ['PATH']}",
        COMMAND_LOG_VARIABLE: str(log_path),
    }
    overrides = [
        "molecule",
        f"ANSIBLE_GALAXY={recorder}",
        f"MOLECULE_SCHEDULER_PYTHON={recorder}",
        f"MOLECULE_BDD_PYTEST={recorder}",
        # `molecule` reaches `molecule-toolchain` through `molecule-dependencies`,
        # and that target materializes the two locked toolchain projects and
        # probes each through `uv run --locked` before anything else runs. This
        # test is about the worker count the recipe computes, so the sync and
        # both probe runners are replaced rather than performed: leaving them
        # in would make the assertion depend on uv resolving a network-backed
        # environment.
        "MOLECULE_TOOLCHAIN_SETUP=true",
        "MOLECULE_TOOLCHAIN_RUN=true",
        "MOLECULE_BDD_RUN=true",
    ]
    if jobs is not None:
        overrides.append(f"{JOBS_VARIABLE}={jobs}")
    result = subprocess.run(
        ["make", "--no-print-directory", *overrides],
        check=False,
        capture_output=True,
        cwd=REPO_ROOT,
        env=environment,
        text=True,
        timeout=MAKE_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, (
        f"make molecule failed with {result.returncode}: {result.stdout}{result.stderr}"
    )
    invocations = _recorded_invocations(log_path)
    _assert_dependency_command_ran(invocations)
    return invocations


@pytest.mark.parametrize(
    ("cpu_count", "expected_jobs"),
    [(1, 2), (8, 2), (9, 3), (23, 7), (24, 8), (30, 10), (32, 10), (100, 10)],
)
def test_default_worker_count_divides_processors_by_three_and_bounds_the_result(
    tmp_path: Path,
    cpu_count: int,
    expected_jobs: int,
) -> None:
    """Small hosts, the requested host sizes, and the cap fix the worker policy."""
    invocations = _run_molecule(tmp_path, cpu_count=cpu_count)
    assert _passed_jobs(invocations) == expected_jobs, (
        f"{cpu_count} processors must schedule {expected_jobs} scenarios, "
        f"not {_passed_jobs(invocations)}"
    )


def test_processor_fallback_used_when_nproc_is_unavailable(tmp_path: Path) -> None:
    """A host without ``nproc`` must fall back to ``getconf``."""
    invocations = _run_molecule(tmp_path, cpu_count=None, fallback_cpu_count=40)
    assert _passed_jobs(invocations) == 10, (
        "getconf's processor count must supply the default worker count"
    )


def test_unavailable_cpu_discovery_schedules_the_minimum_workers(
    tmp_path: Path,
) -> None:
    """A host that reports no processor count must still run two scenarios."""
    invocations = _run_molecule(tmp_path, cpu_count=None)
    assert _passed_jobs(invocations) == 2, (
        "the default must never fall below two workers"
    )


def test_explicit_jobs_override_reaches_the_scheduler_unchanged(tmp_path: Path) -> None:
    """An operator-selected worker count must survive the trip to the scheduler."""
    invocations = _run_molecule(tmp_path, cpu_count=40, jobs=1)
    assert _passed_jobs(invocations) == 1, (
        "an explicit MOLECULE_JOBS must not be recomputed from the host"
    )
