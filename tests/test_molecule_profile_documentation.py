"""Execute the profiling guide's local example without provisioning hosts.

The example must give the gate and the reporting target one run identity, and
it must do so through the environment rather than a command-line assignment.
The scheduler derives each worker's suffix from the entry Make's value and
passes it to the child Make itself, so an exported identity is the supported
form. Each recorded invocation is replayed against the production Makefile with
``make -n`` to prove the documented coordinates reach the scheduler and the
profile reader unchanged.
"""

from __future__ import annotations

import dataclasses
import os
import shlex
import subprocess
from pathlib import Path, PurePosixPath

from coderabbit_cli_test_utils import REPO_ROOT

GUIDE = REPO_ROOT / "docs/developers-guide.md"
SECTION = "#### Reading and comparing a run"
SCHEDULER_SCRIPT = "scripts/molecule_scenario_runner.py"
PROFILE_SCRIPT = "scripts/ci_molecule_profile.py"
SCRUBBED_VARIABLES = frozenset({"MAKEFLAGS", "MAKEOVERRIDES", "MAKELEVEL", "MFLAGS"})
RECORDER = """make() {
  printf '%s\\0%s\\0' "${MOLECULE_INSTANCE_SUFFIX-}" "${MOLECULE_LOG_DIRECTORY-}" >> "$COMMAND_LOG"
  printf '%s\\0' "$@" >> "$COMMAND_LOG"
  printf '\\0' >> "$COMMAND_LOG"
}
"""


@dataclasses.dataclass(frozen=True, slots=True)
class Invocation:
    """One recorded call to the guide's ``make`` function.

    Attributes
    ----------
    suffix
        ``MOLECULE_INSTANCE_SUFFIX`` the call inherited.
    log_directory
        ``MOLECULE_LOG_DIRECTORY`` the call inherited.
    arguments
        Lossless argument vector the example passed to ``make``.
    """

    suffix: str
    log_directory: str
    arguments: tuple[str, ...]


def _example() -> str:
    """Return the shell fence that follows the guide's comparison heading."""
    guide = GUIDE.read_text(encoding="utf-8")
    section = guide.split(SECTION, maxsplit=1)[1]
    return section.split("```bash", maxsplit=1)[1].split("```", maxsplit=1)[0]


def _recorded_invocations(tmp_path: Path) -> list[Invocation]:
    """Run the documented example twice and return its recorded calls."""
    command_log = tmp_path / "commands"
    environment = {**os.environ, "COMMAND_LOG": str(command_log)}
    for _ in range(2):
        subprocess.run(
            ["bash", "-eu", "-c", RECORDER + _example()],
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
    return _parse(command_log.read_text(encoding="utf-8"))


def _parse(text: str) -> list[Invocation]:
    """Decode the recorder's NUL-separated invocation stream."""
    tokens = text.split("\0")
    invocations = []
    index = 0
    while index + 1 < len(tokens):
        suffix, log_directory = tokens[index], tokens[index + 1]
        index += 2
        arguments = []
        while tokens[index]:
            arguments.append(tokens[index])
            index += 1
        index += 1
        invocations.append(Invocation(suffix, log_directory, tuple(arguments)))
    return invocations


def test_the_documented_gate_and_report_share_one_run_identity(
    tmp_path: Path,
) -> None:
    """The actual source fence must give both Make calls one run identity."""
    invocations = _recorded_invocations(tmp_path)

    assert [invocation.arguments[0] for invocation in invocations] == [
        "test-podman",
        "molecule-profile",
    ] * 2, "the example must invoke the real gate and its reporting target"
    for gate, report in (invocations[:2], invocations[2:]):
        assert gate.suffix and report.suffix, (
            "the shared suffix must be explicit rather than generated once per "
            "Make process"
        )
        assert gate.suffix == report.suffix, (
            "the gate and report must receive identical run coordinates"
        )
        assert gate.log_directory and gate.log_directory == report.log_directory, (
            "the shared retained-evidence directory must be explicit and equal"
        )
        assert PurePosixPath(gate.log_directory).name == gate.suffix, (
            "the example must name the retained directory after its run identity"
        )
        assert not any(
            argument.startswith("MOLECULE_INSTANCE_SUFFIX=")
            for argument in gate.arguments
        ), "the gate must not receive the identity as a command-line assignment"
        assert not any(
            argument.startswith("MOLECULE_LOG_DIRECTORY=")
            for argument in gate.arguments
        ), "the gate must not receive the directory as a command-line assignment"
    assert invocations[0].suffix != invocations[2].suffix, (
        "each invocation of the example must generate a fresh run identity"
    )


def _dry_run_commands(invocation: Invocation) -> list[list[str]]:
    """Return the argument vectors ``make -n`` prints for *invocation*."""
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("MOLECULE_") and name not in SCRUBBED_VARIABLES
    }
    environment["MOLECULE_INSTANCE_SUFFIX"] = invocation.suffix
    environment["MOLECULE_LOG_DIRECTORY"] = invocation.log_directory
    result = subprocess.run(
        ["make", "--no-print-directory", "-n", *invocation.arguments],
        cwd=REPO_ROOT,
        env=environment,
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


def _only(commands: list[list[str]], script: str) -> list[str]:
    """Return the one command that runs *script*."""
    matches = [command for command in commands if script in command]
    assert len(matches) == 1, (
        f"expected exactly one command running {script}: {matches}"
    )
    return matches[0]


def _option(command: list[str], name: str) -> str | None:
    """Return the value following option *name*, if the command passes it."""
    return command[command.index(name) + 1] if name in command else None


def test_each_documented_invocation_replays_to_the_same_coordinates(
    tmp_path: Path,
) -> None:
    """The production Makefile must resolve the documented coordinates."""
    for invocation in _recorded_invocations(tmp_path):
        script = (
            SCHEDULER_SCRIPT
            if invocation.arguments[0] == "test-podman"
            else PROFILE_SCRIPT
        )
        command = _only(_dry_run_commands(invocation), script)

        assert _option(command, "--run-suffix") == invocation.suffix, (
            f"{script} must receive the documented run suffix: {command!r}"
        )
        assert _option(command, "--log-directory") == invocation.log_directory, (
            f"{script} must receive the documented log directory: {command!r}"
        )
