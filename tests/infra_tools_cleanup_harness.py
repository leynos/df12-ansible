"""Fake Molecule and pytest tools for the retained infrastructure targets.

`molecule-scenario-infra-tools-rocky10` and its update twin keep their
container alive for the retained-preparation experiment, so their shell
prologue owns a cleanup policy the plain scenarios do not have. These doubles
record what the real Makefile invokes and let a test hold either stage open,
interrupt it, or fail it deterministically. Nothing here starts a container.

`run_cancelled` deliberately does not use the `Popen` context manager. That
manager waits on an unreaped child on exit, so a workflow that never reaches
its interruptible stage would hang the test instead of failing it; the harness
kills and reaps the group on every path itself.
"""

from __future__ import annotations

import contextlib
import os
import signal
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] - drives the repository's own Makefile.
import time
import typing as typ

import pytest
from coderabbit_cli_test_utils import REPO_ROOT

if typ.TYPE_CHECKING:
    from pathlib import Path

READY_TIMEOUT_SECONDS = 60
PROCESS_TIMEOUT_SECONDS = 15
# The scheduler runs its own cancellation path on SIGTERM; give it a moment to
# stop its workers before the harness escalates to an uncatchable kill.
STOP_GRACE_SECONDS = 5
DRIVER = "podman"
ROLE_DIRECTORY = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/infra_tools"
)

TARGETS = (
    pytest.param(
        "molecule-scenario-infra-tools-rocky10",
        "rocky10",
        "infra-tools-rocky10",
        id="rocky10",
    ),
    pytest.param(
        "molecule-scenario-infra-tools-rocky10-update",
        "rocky10-update",
        "infra-update",
        id="rocky10-update",
    ),
)
# The three columns each scheduled target row carries: the Make target name,
# its Molecule scenario, and the container-name prefix molecule.yml declares.
TARGET_NAMES = [row.values[0] for row in TARGETS]
SCENARIOS = {row.values[0]: row.values[1] for row in TARGETS}
INSTANCE_PREFIXES = {row.values[1]: row.values[2] for row in TARGETS}

FAKE_MOLECULE = """#!/usr/bin/env python3
import os
import signal
import sys
import time
from pathlib import Path

signal.signal(signal.SIGINT, signal.SIG_DFL)
signal.signal(signal.SIGTERM, signal.SIG_DFL)


def log(event):
    with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8") as stream:
        stream.write(event + "\\n")


if Path.cwd() != Path(os.environ["FAKE_ROLE_DIRECTORY"]):
    raise SystemExit(0)
arguments = sys.argv[1:]
action = arguments[0] if arguments else ""
scenario = arguments[arguments.index("-s") + 1] if "-s" in arguments else ""
if action == "destroy":
    log("destroy:" + scenario)
    if (
        os.environ.get("FAKE_FAIL_DESTROY_AFTER_TEST") == "1"
        and Path(os.environ["FAKE_TEST_DONE"]).exists()
    ):
        raise SystemExit(3)
    raise SystemExit(0)
if action == "test" and "--destroy=never" in arguments:
    log("test:" + scenario)
    Path(os.environ["FAKE_TEST_DONE"]).touch()
    if os.environ.get("FAKE_STAGE") == "never":
        while True:
            time.sleep(1)
    if os.environ.get("FAKE_STAGE") == "provisioning":
        Path(os.environ["FAKE_READY"]).touch()
        while True:
            time.sleep(1)
    raise SystemExit(int(os.environ.get("FAKE_TEST_STATUS", "0")))
raise SystemExit(0)
"""

FAKE_PYTEST = """#!/usr/bin/env python3
import json
import os
import signal
import sys
import time
from pathlib import Path

signal.signal(signal.SIGINT, signal.SIG_DFL)
signal.signal(signal.SIGTERM, signal.SIG_DFL)

arguments = sys.argv[1:]
if any(argument.endswith("tests/fixtures/bdd_compatibility/steps.py")
       for argument in arguments):
    with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8") as stream:
        stream.write("bdd-smoke\\n")
    raise SystemExit(0)

names = (
    "INFRA_TOOLS_MOLECULE_SCENARIO",
    "INFRA_TOOLS_MOLECULE_INSTANCE",
    "INFRA_TOOLS_MOLECULE_COMMAND",
    "INFRA_TOOLS_ROLE_DIRECTORY",
    "MOLECULE_INSTANCE_SUFFIX",
    "CONTAINER_DRIVER",
)
snapshot = {name: os.environ.get(name) for name in names}
Path(os.environ["FAKE_ENV_LOG"]).write_text(json.dumps(snapshot), encoding="utf-8")
with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8") as stream:
    stream.write("behaviour\\n")
if os.environ.get("FAKE_STAGE") == "behaviour":
    Path(os.environ["FAKE_READY"]).touch()
    while True:
        time.sleep(1)
raise SystemExit(int(os.environ.get("FAKE_BEHAVIOUR_STATUS", "0")))
"""


def _write_executable(path: Path, content: str) -> None:
    """Write an executable test double at *path*."""
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _fake_tools(tmp_path: Path) -> tuple[Path, Path]:
    """Create controllable Molecule and pytest stand-ins.

    Returns
    -------
    tuple[Path, Path]
        The Molecule double and the pytest double.
    """
    molecule = tmp_path / "molecule"
    behaviour = tmp_path / "pytest"
    _write_executable(molecule, FAKE_MOLECULE)
    _write_executable(behaviour, FAKE_PYTEST)
    return molecule, behaviour


def _environment(tmp_path: Path) -> dict[str, str]:
    """Return a child environment wired to the fake tools' files.

    Returns
    -------
    dict[str, str]
        The inherited environment plus the doubles' file paths.
    """
    return os.environ | {
        "FAKE_LOG": str(tmp_path / "events.log"),
        "FAKE_READY": str(tmp_path / "ready"),
        "FAKE_TEST_DONE": str(tmp_path / "test-done"),
        "FAKE_ENV_LOG": str(tmp_path / "environment.json"),
        "FAKE_ROLE_DIRECTORY": str(ROLE_DIRECTORY),
    }


class Harness:
    """The fake tools and per-test files one retained target run needs.

    Parameters
    ----------
    target:
        Scheduled scenario target to drive.
    tmp_path:
        Private directory the fake tools record into.
    """

    def __init__(self, target: str, tmp_path: Path) -> None:
        """Create the fake tools and bind them to *target*."""
        self.target = target
        self.tmp_path = tmp_path
        self.molecule, self.behaviour = _fake_tools(tmp_path)
        self.environment = _environment(tmp_path)

    def arguments(self, *, aggregate: bool) -> list[str]:
        """Return the Make invocation for the retained target.

        Returns
        -------
        list[str]
            Make command words, including the fake tool overrides.
        """
        arguments = [
            "make",
            "--no-print-directory",
            *(("molecule", "MOLECULE_JOBS=1") if aggregate else (self.target,)),
            f"MOLECULE={self.molecule}",
            f"MOLECULE_BDD_PYTEST={self.behaviour}",
            f"CONTAINER_DRIVER={DRIVER}",
            f"MOLECULE_DRIVER={DRIVER}",
        ]
        if aggregate:
            arguments.extend([
                "ANSIBLE_GALAXY=true",
                "MOLECULE_TOOLCHAIN_SETUP=true",
                "MOLECULE_TOOLCHAIN_RUN=true",
                "MOLECULE_BDD_RUN=true",
                f"MOLECULE_SCENARIO_TARGETS={self.target}",
            ])
        return arguments

    def run(self, **overrides: str) -> subprocess.CompletedProcess[str]:
        """Run the private target to completion and return its result.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The finished Make invocation.
        """
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - runs the repository's own Makefile, never a shell string.
            self.arguments(aggregate=False),
            cwd=REPO_ROOT,
            env=self.environment | overrides,
            check=False,
            capture_output=True,
            text=True,
            timeout=READY_TIMEOUT_SECONDS + PROCESS_TIMEOUT_SECONDS,
        )

    def events(self) -> list[str]:
        """Return the fake tools' recorded events.

        Returns
        -------
        list[str]
            Recorded events in order.
        """
        return _events(self.tmp_path)


def _events(tmp_path: Path) -> list[str]:
    """Return the fake tools' recorded events.

    Returns
    -------
    list[str]
        Recorded events in order, empty when none were written.
    """
    log = tmp_path / "events.log"
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _stop(process: subprocess.Popen[str]) -> None:
    """Kill the process group and reap *process*, ignoring a dead group."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.communicate()


def wait_for_ready(process: subprocess.Popen[str], ready: Path) -> None:
    """Wait for the controlled workflow stage.

    Raises
    ------
    AssertionError
        If the workflow exited, or never reached the stage, inside the bound.
        The process group has already been killed and reaped when this is
        raised, so the caller cannot be left waiting on a live child.
    """
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while not ready.exists() and time.monotonic() < deadline:
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            message = (
                "the retained target exited before its interruptible stage: "
                f"stdout={stdout!r} stderr={stderr!r}"
            )
            raise AssertionError(message)
        time.sleep(0.05)
    if not ready.exists():
        _stop(process)
        message = "the retained target did not reach its interruptible stage"
        raise AssertionError(message)


def _start(harness: Harness, stage: str, *, aggregate: bool) -> subprocess.Popen[str]:
    """Start one retained target in its own session.

    Returns
    -------
    subprocess.Popen[str]
        The started Make process, which leads its own process group.
    """
    # The `with` form is what hung: it waits on an unreaped child on exit. The
    # callers below kill and reap the group on every path instead.
    # ruff: ignore[subprocess-without-shell-equals-true] - runs the repository's own Makefile, never a shell string.
    return subprocess.Popen(  # pylint: disable=consider-using-with
        harness.arguments(aggregate=aggregate),
        cwd=REPO_ROOT,
        env=harness.environment | {"FAKE_STAGE": stage},
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def run_stalled(harness: Harness, stage: str) -> None:
    """Run a target that never reaches its stage and require reaping.

    The private target is driven directly so the whole workflow shares the
    Make process group the harness kills. An aggregate run would hand the
    scenario to the scheduler's own session, and a workflow that stalls
    without a signal would outlive the test.

    Raises
    ------
    AssertionError
        If anything but the readiness bound stops the workflow. The process
        group has been killed and reaped when this is raised.
    """  # ruff: ignore[docstring-extraneous-exception] - the readiness wait raises it, which pydoclint cannot follow across the helper.
    process = _start(harness, stage, aggregate=False)
    try:
        wait_for_ready(process, harness.tmp_path / "ready")
    finally:
        if process.poll() is None:
            _stop(process)


def run_cancelled(
    harness: Harness, stage: str, interrupt: signal.Signals
) -> tuple[int, list[str]]:
    """Interrupt one aggregate run and return its status and events.

    The process group is killed and reaped on every path, so a readiness
    failure or a shutdown that outlives its bound reports the collected output
    rather than hanging, and a successful cancellation is unchanged.

    Returns
    -------
    tuple[int, list[str]]
        The interrupted Make status and the fake tools' recorded events.

    Raises
    ------
    AssertionError
        If the workflow never reached its stage, did not stop after
        cancellation, or interrupted successfully.
    """
    process = _start(harness, stage, aggregate=True)
    try:
        wait_for_ready(process, harness.tmp_path / "ready")
        os.killpg(process.pid, interrupt)
        try:
            process.communicate(timeout=PROCESS_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            _stop(process)
            message = (
                "the retained target did not stop after cancellation: "
                f"output={exc.output!r}"
            )
            raise AssertionError(message) from exc
    finally:
        if process.poll() is None:
            _stop(process)
    assert process.returncode not in {0, None}, (  # ruff: ignore[assert] - test support assertion
        "interrupting the retained target must fail it"
    )
    return process.returncode, harness.events()
