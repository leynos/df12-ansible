"""Check that ``make test-podman`` forwards both podman runners.

``test-podman`` re-invokes ``make molecule`` with the uv-managed Molecule and
Galaxy runners in place of the bare executables, and each scenario recipe
expands ``$(MOLECULE)`` while ``molecule-dependencies`` expands
``$(ANSIBLE_GALAXY)``. Nothing observes either override once it leaves the
target, so dropping one would run whichever binary happens to be on ``PATH``
while every static contract assertion still passed.

These tests drive the real target with a recorder script standing in for both
runners and read the recorded argument vectors back. The scheduler is left
real and given a single scenario target, because the recording runner is what
proves the Molecule override reached a scenario; a fake scheduler would never
expand it.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from coderabbit_cli_test_utils import REPO_ROOT

SCRIPTS_DIRECTORY = REPO_ROOT / "scripts"

# The scheduler is a script rather than an installed package, so the suite
# reaches it through the same directory ``scripts/tests/conftest.py`` adds for
# its own tests.
if str(SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIRECTORY))

from molecule_scenario_policy import (  # ruff: ignore[module-import-not-at-top-of-file] - path set above.
    scenario_suffix,
)

MAKE_TIMEOUT_SECONDS = 120
COMMAND_LOG_VARIABLE = "MAKE_COMMAND_LOG"
MOLECULE_RUNNER_VARIABLE = "MOLECULE_PODMAN_RUN"
GALAXY_RUNNER_VARIABLE = "ANSIBLE_GALAXY_PODMAN_RUN"
JOBS_VARIABLE = "MOLECULE_JOBS"
LOG_DIRECTORY_VARIABLE = "MOLECULE_LOG_DIRECTORY"
TARGETS_VARIABLE = "MOLECULE_SCENARIO_TARGETS"
SUFFIX_VARIABLE = "MOLECULE_INSTANCE_SUFFIX"
TOOLCHAIN_SETUP_VARIABLE = "MOLECULE_TOOLCHAIN_SETUP"
TOOLCHAIN_RUN_VARIABLE = "MOLECULE_TOOLCHAIN_RUN"
BDD_RUN_VARIABLE = "MOLECULE_BDD_RUN"
# The scenario with the shortest recipe: it invokes Molecule in one line and
# needs none of the collection or module-utility environment the others set.
SCHEDULED_TARGET = "molecule-scenario-shellcheck-rocky10"
GALAXY_INVOCATION_PREFIX = "collection install"
MOLECULE_INVOCATION_PREFIX = "test -s rocky10"
RECORDER_BODY = """#!/bin/sh
printf '%s|%s\\n' "${MOLECULE_INSTANCE_SUFFIX:-}" "$*" >> "$MAKE_COMMAND_LOG"
"""


def _write_recorder(path: Path) -> Path:
    """Write an executable ``/bin/sh`` command that appends its arguments.

    Returns
    -------
    Path
        Path of the written recorder.
    """
    path.write_text(RECORDER_BODY, encoding="utf-8")
    path.chmod(0o755)
    return path


def _run_test_podman(tmp_path: Path, *, suffix: str | None = None) -> list[str]:
    """Run ``make test-podman`` with both podman runners replaced.

    Parameters
    ----------
    tmp_path
        Temporary directory the recorder and its log are written under.
    suffix
        Outer run identity to pass on the command line. When omitted, the
        Makefile generates one itself.

    Returns
    -------
    list[str]
        Argument vectors the recorder was invoked with, in invocation order.
    """
    recorder = _write_recorder(tmp_path / "recording-runner")
    log_path = tmp_path / "runner-invocations.log"
    environment = dict(os.environ) | {COMMAND_LOG_VARIABLE: str(log_path)}
    command = [
        "make",
        "--no-print-directory",
        "test-podman",
        f"{MOLECULE_RUNNER_VARIABLE}={recorder}",
        f"{GALAXY_RUNNER_VARIABLE}={recorder}",
        f"MOLECULE_BDD_PYTEST={recorder}",
        # The toolchain target materializes two locked projects and then
        # probes each through `uv run --locked` before the scheduler is
        # reached, and this test is about which command the scenario
        # recipes expand, not about the environment they run in. Replacing
        # the sync and both probe runners keeps the assertion on the
        # forwarding path and off uv's resolution of a network-backed
        # project. The two Podman runners above are overridden by name, so
        # stubbing the runner they are built from does not reach them.
        f"{TOOLCHAIN_SETUP_VARIABLE}=true",
        f"{TOOLCHAIN_RUN_VARIABLE}=true",
        f"{BDD_RUN_VARIABLE}=true",
        # One worker and one scenario keep the run short while still
        # reaching a scenario recipe through the real scheduler.
        f"{JOBS_VARIABLE}=1",
        f"{LOG_DIRECTORY_VARIABLE}={tmp_path / 'logs'}",
        f"{TARGETS_VARIABLE}={SCHEDULED_TARGET}",
    ]
    if suffix is not None:
        command.append(f"{SUFFIX_VARIABLE}={suffix}")
    result = subprocess.run(
        command,
        check=False,
        capture_output=True,
        cwd=REPO_ROOT,
        env=environment,
        text=True,
        timeout=MAKE_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, (
        f"make test-podman failed with {result.returncode}: "
        f"{result.stdout}{result.stderr}"
    )
    assert log_path.exists(), (
        f"neither runner reached the work it supplies: {result.stdout}{result.stderr}"
    )
    return log_path.read_text(encoding="utf-8").splitlines()


def _arguments(invocation: str) -> str:
    """Return the argument part of one ``suffix|arguments`` record."""
    return invocation.split("|", 1)[1]


def test_test_podman_forwards_both_podman_runners(tmp_path: Path) -> None:
    """Both podman runners must reach the work the nested invocation does.

    The target exists to run the uv-managed runners, so a dropped override
    leaves the scenarios on whatever ``molecule`` and ``ansible-galaxy`` the
    caller's ``PATH`` happens to supply.
    """
    invocations = _run_test_podman(tmp_path)

    assert any(
        _arguments(invocation).startswith(GALAXY_INVOCATION_PREFIX)
        for invocation in invocations
    ), f"{GALAXY_RUNNER_VARIABLE} must supply the dependency install: {invocations!r}"
    assert any(
        _arguments(invocation).startswith(MOLECULE_INVOCATION_PREFIX)
        for invocation in invocations
    ), f"{MOLECULE_RUNNER_VARIABLE} must run the scenario: {invocations!r}"


def test_test_podman_derives_the_worker_suffix_through_recursive_make(
    tmp_path: Path,
) -> None:
    """The scenario must inherit the scheduler's derived suffix, not the outer one.

    ``test-podman`` re-invokes ``make molecule`` and the scheduler then runs the
    scenario through another child Make. The suffix on the scenario recipe's
    environment is the value that names its platform and fact cache, so it must
    carry the scheduler's per-worker ordinal.
    """
    run_suffix = "wiring-run"
    invocations = _run_test_podman(tmp_path, suffix=run_suffix)
    scenarios = [
        invocation
        for invocation in invocations
        if _arguments(invocation).startswith(MOLECULE_INVOCATION_PREFIX)
    ]

    assert len(scenarios) == 1, f"the scenario must run once: {invocations!r}"
    suffix, _ = scenarios[0].split("|", 1)
    assert suffix == scenario_suffix(run_suffix, 0), (
        "the scenario must inherit the complete derived worker suffix, "
        f"not the outer identity {run_suffix!r}: {suffix!r}"
    )


# A uv stand-in that records the scenario's driver environment beside its
# arguments, so one line shows both what was resolved and what was invoked.
UV_RECORDER_BODY = """#!/bin/sh
printf '%s|%s\\n' "${CONTAINER_DRIVER:-}" "$*" >> "$MAKE_COMMAND_LOG"
"""


def _run_test_podman_through_locked_uv(tmp_path: Path, driver: str) -> list[str]:
    """Run ``make test-podman`` for ``driver`` with only ``uv`` replaced.

    Returns
    -------
    list[str]
        ``CONTAINER_DRIVER|arguments`` for every uv invocation, in order.
    """
    recorder = tmp_path / "recording-uv"
    recorder.write_text(UV_RECORDER_BODY, encoding="utf-8")
    recorder.chmod(0o755)
    log_path = tmp_path / "uv-invocations.log"
    environment = dict(os.environ) | {COMMAND_LOG_VARIABLE: str(log_path)}
    environment.pop("CONTAINER_DRIVER", None)
    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            "test-podman",
            # Only uv is replaced, so every locked runner -- the scenario's
            # Molecule, the Galaxy client and the BDD smoke -- expands exactly
            # as it would for a real run and reaches the recorder whole.
            f"UV={recorder}",
            # The uv stand-in records commands without executing them. Keep
            # the scheduler real so it reaches the scenario's recorded runner;
            # a separate contract checks its production interpreter default.
            f"MOLECULE_SCHEDULER_PYTHON={sys.executable}",
            f"MOLECULE_DRIVER={driver}",
            f"{TOOLCHAIN_SETUP_VARIABLE}=true",
            f"{JOBS_VARIABLE}=1",
            f"{LOG_DIRECTORY_VARIABLE}={tmp_path / 'logs'}",
            f"{TARGETS_VARIABLE}={SCHEDULED_TARGET}",
        ],
        check=False,
        capture_output=True,
        cwd=REPO_ROOT,
        env=environment,
        text=True,
        timeout=MAKE_TIMEOUT_SECONDS,
    )
    assert result.returncode == 0, (
        f"make test-podman with {driver} failed with {result.returncode}: "
        f"{result.stdout}{result.stderr}"
    )
    return log_path.read_text(encoding="utf-8").splitlines()


def test_docker_reaches_the_scenario_through_the_locked_runner(
    tmp_path: Path,
) -> None:
    """Selecting Docker changes the locked extra and the scenario's driver.

    The Docker arm is otherwise exercised only by a dry run, which proves the
    guards accept it but not that the selection travels through the nested
    make, the scheduler and the scenario recipe to the command that runs.
    """
    invocations = _run_test_podman_through_locked_uv(tmp_path, "docker")
    scenario = [line for line in invocations if " molecule test " in f" {line} "]
    galaxy = [line for line in invocations if " ansible-galaxy collection " in line]

    assert len(scenario) == 1, f"the scenario must run once: {invocations!r}"
    driver, arguments = scenario[0].split("|", 1)
    assert driver == "docker", (
        f"the scenario must receive CONTAINER_DRIVER=docker, got {driver!r}"
    )
    assert "--locked" in arguments.split(), (
        f"the scenario must run through the lock: {arguments!r}"
    )
    assert "--extra docker" in arguments, (
        f"the locked runner must select the docker extra: {arguments!r}"
    )
    assert arguments.endswith("-d docker"), (
        f"Molecule must be told to use docker: {arguments!r}"
    )
    assert galaxy, f"the Galaxy client must still run: {invocations!r}"
    assert all("--extra docker" in line for line in galaxy), (
        f"the Galaxy client must use the same docker resolution: {galaxy!r}"
    )
