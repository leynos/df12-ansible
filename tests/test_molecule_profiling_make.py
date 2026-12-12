"""Check the commands used to prepare and run the profiling fixture."""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import typing as typ
from pathlib import Path, PurePosixPath

import pytest
from ci_profiling_workflow import declared_scenario_images
from molecule_profiling_fixture import (
    CLEANUP_TARGET,
    DRIVER,
    SCENARIO_TARGET,
    build_fixture,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_profiling_dependency_uses_uv_managed_galaxy() -> None:
    """The prerequisite uses the same managed Ansible as the profiling run."""
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", "test-molecule-profiling"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    command = next(
        line for line in result.stdout.splitlines() if "collection install -r" in line
    )
    assert re.search(r"uv run --locked --project \S*/tools/molecule ", command), (
        "the collection prerequisite must resolve Ansible from the locked "
        "Molecule project through uv rather than a host executable"
    )
    assert "ansible-galaxy collection install" in command, (
        "the managed invocation must install collections through ansible-galaxy"
    )


def test_fixture_targets_export_the_selected_driver(tmp_path: Path) -> None:
    """Both actual Make recipes export the selected driver to their children."""
    tree = build_fixture(tmp_path, runner="true", fail=False)
    for target in (SCENARIO_TARGET, CLEANUP_TARGET):
        result = subprocess.run(
            ["make", "--no-print-directory", "-n", target],
            cwd=tree.role_directory,
            check=True,
            capture_output=True,
            text=True,
        )
        assert f"CONTAINER_DRIVER={DRIVER}" in result.stdout, (
            f"{target} must export the selected driver to its child process"
        )


# The variables the fingerprint script reads from its environment. Make computes
# defaults for all four but exports none of them.
RUN_SUFFIX = "local-profile-1"
FINGERPRINT_VARIABLES = (
    "MOLECULE_LOG_DIRECTORY",
    "MOLECULE_INSTANCE_SUFFIX",
    "MOLECULE_JOBS",
    "MOLECULE_DRIVER",
)


def test_the_fingerprint_receives_make_defaults_without_exported_variables() -> None:
    """A local run with nothing exported still describes the gate's own run."""
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in FINGERPRINT_VARIABLES
    }
    result = subprocess.run(
        [
            "make",
            "--no-print-directory",
            "-n",
            "molecule-fingerprint",
            f"MOLECULE_INSTANCE_SUFFIX={RUN_SUFFIX}",
        ],
        cwd=REPO_ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )
    assigned = dict(re.findall(r'(MOLECULE_[A-Z_]+)="([^"]*)"', result.stdout))
    log_directory = PurePosixPath(assigned.get("MOLECULE_LOG_DIRECTORY", ""))
    assert log_directory.name == RUN_SUFFIX, (
        f"the fingerprint must read the gate's own log directory: {assigned}"
    )
    assert assigned.get("MOLECULE_INSTANCE_SUFFIX") == RUN_SUFFIX, (
        f"the fingerprint must receive the run suffix Make resolved: {assigned}"
    )
    assert assigned.get("MOLECULE_JOBS", "").isdigit(), (
        f"the fingerprint must receive Make's computed worker bound: {assigned}"
    )
    assert assigned.get("MOLECULE_DRIVER") in {"podman", "docker"}, (
        f"the fingerprint must receive Make's selected driver: {assigned}"
    )


def _dry_run_commands(target: str, *assignments: str) -> list[list[str]]:
    """Return the argument vectors ``make -n`` prints for *target*."""
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", target, *assignments],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    joined = result.stdout.replace("\\\n", " ")
    return [
        shlex.split(line)
        for line in joined.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


PROFILING_SUITES = [
    "tests/test_molecule_profiling_contract.py",
    "tests/test_molecule_profiling_behaviour.py",
    "tests/test_molecule_profiling_transcripts.py",
]


def _execution(command: list[str]) -> list[str]:
    """Return the executable and arguments after leading environment assignments."""
    index = 0
    while index < len(command) and re.match(r"[A-Za-z_][A-Za-z0-9_]*=", command[index]):
        index += 1
    return command[index:]


def _interprets(command: list[str], script: str) -> bool:
    """Return whether a Python interpreter command runs *script*."""
    invocation = _execution(command)
    return (
        len(invocation) > 1
        and PurePosixPath(invocation[0]).name.startswith("python")
        and invocation[1] == script
    ) or (
        len(invocation) > 4
        and PurePosixPath(invocation[0]).name == "uv"
        and invocation[1:4] == ["run", "--no-project", "--python"]
        and script in invocation[4:]
    )


# Not the Makefile's default, so a recipe that ignored the variable cannot pass.
SELECTED_PYTHON = "3.99"


def _uses_selected_python(command: list[str], script: str) -> bool:
    """Return whether uv runs *script* with the Makefile's Python version."""
    invocation = _execution(command)
    return (
        len(invocation) > 5
        and PurePosixPath(invocation[0]).name == "uv"
        and invocation[1:5] == ["run", "--no-project", "--python", SELECTED_PYTHON]
        and script in invocation[5:]
    )


def _pytest_invocation(command: list[str]) -> list[str]:
    """Return pytest after a direct executable or the production uv prefix."""
    invocation = _execution(command)
    if not invocation:
        return []
    executable = PurePosixPath(invocation[0]).name
    if executable == "pytest":
        return invocation
    if executable == "uv":
        return _uv_pytest_invocation(invocation)
    return []


def _uv_pytest_invocation(invocation: list[str]) -> list[str]:
    """Return pytest only after the locked Molecule BDD project prefix."""
    match invocation[1:]:
        case ["run", "--locked", "--project", project, "--python", python, *pytest]:
            return pytest if project and python else []
        case _:
            return []


def _runs_suites(command: list[str]) -> bool:
    """Return whether ``pytest -v`` in *command* runs exactly the profiling suites."""
    return _pytest_invocation(command) == ["pytest", "-v", *PROFILING_SUITES]


def _replace_executable(command: list[str], executable: str) -> list[str]:
    """Replace the command's executable while preserving its environment and arguments."""
    invocation = _execution(command)
    return [*command[: len(command) - len(invocation)], executable, *invocation[1:]]


def _environment_prefix(command: list[str]) -> list[str]:
    """Return assignments that the production recipe places before its command."""
    return command[: len(command) - len(_execution(command))]


def _only(
    commands: list[list[str]], predicate: cabc.Callable[[list[str]], bool]
) -> list[str]:
    """Return the one command *predicate* accepts."""
    matches = [command for command in commands if predicate(command)]
    assert len(matches) == 1, f"expected exactly one matching command: {matches}"
    return matches[0]


def _option(command: list[str], name: str) -> str | None:
    """Return the value following option *name*, if the command passes it."""
    return command[command.index(name) + 1] if name in command else None


def test_the_profile_target_reports_on_the_configured_run(tmp_path: Path) -> None:
    """``molecule-profile`` runs the reporter against the run Make names."""
    logs = tmp_path / "logs"
    command = _only(
        _dry_run_commands(
            "molecule-profile",
            f"MOLECULE_LOG_DIRECTORY={logs}",
            f"MOLECULE_INSTANCE_SUFFIX={RUN_SUFFIX}",
        ),
        lambda command: _interprets(command, "scripts/ci_molecule_profile.py"),
    )
    assert _option(command, "--log-directory") == str(logs), (
        "the reporter must read the configured log directory"
    )
    assert _option(command, "--run-suffix") == RUN_SUFFIX, (
        "the reporter must filter telemetry by the configured run suffix"
    )


def test_the_fingerprint_target_writes_the_retained_output(tmp_path: Path) -> None:
    """``molecule-fingerprint`` writes into the directory the upload collects."""
    logs = tmp_path / "logs"
    command = _only(
        _dry_run_commands("molecule-fingerprint", f"MOLECULE_LOG_DIRECTORY={logs}"),
        lambda command: _interprets(command, "scripts/ci_environment_fingerprint.py"),
    )
    assert _option(command, "--output") == str(logs / "environment-fingerprint.json"), (
        "the fingerprint must be written beside the retained logs"
    )


def test_the_fingerprint_target_publishes_the_scenario_images(
    tmp_path: Path,
) -> None:
    """The production invocation records the images the scenarios declare."""
    interpreter_environment = tmp_path / "python"
    subprocess.run(
        [sys.executable, "-m", "venv", "--without-pip", str(interpreter_environment)],
        check=True,
        capture_output=True,
        text=True,
    )
    logs = tmp_path / "logs"
    logs.mkdir()
    images = declared_scenario_images()
    expected_identities = {
        image: {
            "id": f"{index + 1:064x}",
            "digest": f"sha256:{index + 1:064x}",
        }
        for index, image in enumerate(images)
    }
    image_identities = {"schema_version": 1, "images": expected_identities}
    (logs / "scenario-image-identities.json").write_text(
        json.dumps(image_identities), encoding="utf-8"
    )
    environment = {
        name: value
        for name, value in os.environ.items()
        if name
        not in {
            "MOLECULE_LOG_DIRECTORY",
            "PYTHONPATH",
            "PYYAML_VERSION",
            "VIRTUAL_ENV",
        }
    }
    environment.update({
        "MOLECULE_LOG_DIRECTORY": str(logs),
        "MOLECULE_INSTANCE_SUFFIX": RUN_SUFFIX,
        "MOLECULE_JOBS": "2",
        "MOLECULE_DRIVER": "podman",
        "PYTHON_VERSION": str(interpreter_environment),
    })
    result = subprocess.run(
        ["make", "--no-print-directory", "molecule-fingerprint"],
        cwd=REPO_ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr

    fingerprint = json.loads((logs / "environment-fingerprint.json").read_text())
    assert fingerprint["scenario_images"] == images, (
        "the Make target must retain the actual image inventory, not unavailable"
    )
    assert fingerprint["scenario_image_identities"] == expected_identities, (
        "the Make target must retain the resolved identities from the pull step"
    )


@pytest.mark.parametrize(
    ("target", "script"),
    [
        ("molecule", "scripts/molecule_scenario_runner.py"),
        ("molecule-profile", "scripts/ci_molecule_profile.py"),
        ("molecule-fingerprint", "scripts/ci_environment_fingerprint.py"),
    ],
)
def test_molecule_helpers_use_the_selected_python(target: str, script: str) -> None:
    """Scheduler and reporting scripts must not inherit runner ``python3``."""
    command = _only(
        _dry_run_commands(target, f"PYTHON_VERSION={SELECTED_PYTHON}"),
        lambda candidate: _uses_selected_python(candidate, script),
    )

    assert script in command, f"{target} must invoke its script"


def test_the_profiling_target_runs_every_profiling_suite() -> None:
    """``test-molecule-profiling`` proves the callback with all three suites."""
    command = _only(_dry_run_commands("test-molecule-profiling"), _runs_suites)
    runner = [
        argument.partition("=")[2]
        for argument in command
        if argument.startswith("MOLECULE_PROFILING_RUN=")
    ]
    assert runner and runner[0].strip(), (
        "the suites must be told which Molecule runner to drive"
    )
    assert [arg for arg in command if arg.startswith("tests/")] == PROFILING_SUITES, (
        "the target must run the contract, behavioural and transcript suites only"
    )


@pytest.mark.parametrize("program", ["echo", "true", ":"])
def test_a_no_op_that_keeps_interpreter_arguments_does_not_run_scripts(
    program: str,
) -> None:
    """No-op recipes cannot satisfy script contracts by carrying their arguments."""
    profile = _only(
        _dry_run_commands("molecule-profile"),
        lambda command: _interprets(command, "scripts/ci_molecule_profile.py"),
    )
    fingerprint = _only(
        _dry_run_commands("molecule-fingerprint"),
        lambda command: _interprets(command, "scripts/ci_environment_fingerprint.py"),
    )
    for command, script in (
        (profile, "scripts/ci_molecule_profile.py"),
        (fingerprint, "scripts/ci_environment_fingerprint.py"),
    ):
        no_op = [*_environment_prefix(command), program, *_execution(command)]
        assert not _interprets(no_op, script), (
            f"{program} must not count as executing {script}"
        )
        assert not _interprets(_replace_executable(command, program), script), (
            f"{program} must not count as executing the production command"
        )


@pytest.mark.parametrize("program", ["echo", "true", ":"])
def test_a_no_op_that_keeps_pytest_arguments_does_not_run_suites(
    program: str,
) -> None:
    """No-op recipes cannot satisfy suite contracts by carrying their arguments."""
    suites = _only(_dry_run_commands("test-molecule-profiling"), _runs_suites)
    no_op_suites = [
        *_environment_prefix(suites),
        program,
        "pytest",
        "-v",
        *PROFILING_SUITES,
    ]
    assert not _runs_suites(no_op_suites), (
        f"{program} must not count as running the profiling suites"
    )
    assert not _runs_suites(_replace_executable(suites, program)), (
        f"{program} must not count as running the production command"
    )
