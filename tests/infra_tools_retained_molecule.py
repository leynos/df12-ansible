"""Run one Molecule action against a retained infrastructure scenario.

The retained-preparation experiment must run Molecule itself, on the scenario's
own container, with the identity the Make target supplied. This module builds
that invocation: it splits the operator-supplied command, refuses a command
that would change the instance suffix or the Molecule state directory, and
reduces each action to the single step it names through a private base
configuration. It never starts, recreates or destroys a container of its own.
"""

from __future__ import annotations

import dataclasses
import os
import shlex
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs the operator-supplied Molecule command.
from pathlib import Path

from infra_tools_retained_cancellation import action_process
from infra_tools_retained_state import (
    ANSI_ESCAPE,
    COMMAND_ENV,
    DEFAULT_DRIVER,
    DRIVER_ENV,
    OUTPUT_TAIL_CHARACTERS,
    ROLE_DIRECTORY_ENV,
    SCENARIO_ENV,
    STATE_ENV,
    SUFFIX_ENV,
    Snapshot,
)

MOLECULE_TIMEOUT_SECONDS = 900


@dataclasses.dataclass(frozen=True, slots=True)
class Phase:
    """A forced preparation, bracketed by observations.

    Attributes
    ----------
    before:
        Observation taken before the preparation.
    after:
        Observation taken after it.
    config:
        Private base configuration the phases that follow reuse.
    changed_archive:
        Archive the phase changed, or ``None`` for an unchanged rerun.
    """

    before: Snapshot
    after: Snapshot
    config: Path
    changed_archive: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Sequence:
    """A dry-run, converge, dry-run and verify sequence.

    Attributes
    ----------
    planned_output:
        Output of the dry run taken before convergence.
    settled:
        Observation taken after convergence.
    settled_output:
        Output of the dry run taken after convergence.
    """

    planned_output: str
    settled: Snapshot
    settled_output: str


def _split_command(command: str) -> tuple[tuple[str, ...], dict[str, str]]:
    """Split a shell command into its environment assignments and words.

    Parameters
    ----------
    command:
        Shell command the Make target supplied.

    Returns
    -------
    tuple[tuple[str, ...], dict[str, str]]
        Executable and arguments, plus the leading ``NAME=value`` assignments.

    Raises
    ------
    AssertionError
        If the command names no executable.
    """
    words = shlex.split(command)
    environment: dict[str, str] = {}
    index = 0
    for word in words:
        name, separator, value = word.partition("=")
        if not separator or not name.isidentifier():
            break
        environment[name] = value
        index += 1
    if not words[index:]:
        message = f"the Molecule command must name an executable: {command!r}"
        raise AssertionError(message)
    return tuple(words[index:]), environment


class MoleculeRunner:
    """Run one Molecule action against the retained scenario.

    Parameters
    ----------
    command:
        Shell command the Make target supplies, including any ``UV_*``
        assignments it needs.
    role_directory:
        Role directory the scenario runs from.
    scenario:
        Molecule scenario name the retained instance belongs to.
    driver:
        Container driver the scenario used.
    """

    def __init__(
        self,
        command: str,
        role_directory: Path,
        scenario: str,
        driver: str,
    ) -> None:
        """Record the operator-supplied command and the retained scenario."""
        words, assignments = _split_command(command)
        assert SUFFIX_ENV not in assignments, (  # ruff: ignore[assert] - test support assertion
            f"the experiment must not change {SUFFIX_ENV}"
        )
        assert STATE_ENV not in assignments, (  # ruff: ignore[assert] - test support assertion
            f"the experiment must not change {STATE_ENV}"
        )
        self.words = words
        self.environment = os.environ | assignments
        # The strict mode keeps the extra-vars away from Molecule's own
        # create and destroy playbooks, which this experiment never runs.
        self.environment["MOLECULE_ANSIBLE_ARGS_STRICT_MODE"] = "1"
        self.role_directory = role_directory
        self.scenario = scenario
        self.driver = driver

    @classmethod
    def from_environment(cls) -> MoleculeRunner:
        """Build a runner from the environment the Make target supplies.

        Returns
        -------
        MoleculeRunner
            Runner bound to the retained scenario.

        Raises
        ------
        AssertionError
            If the environment does not name the command, role directory, or
            scenario.
        """
        command = os.environ.get(COMMAND_ENV)
        role_directory = os.environ.get(ROLE_DIRECTORY_ENV)
        scenario = os.environ.get(SCENARIO_ENV)
        if not command:
            message = f"{COMMAND_ENV} must name the Molecule command"
            raise AssertionError(message)
        if not role_directory:
            message = f"{ROLE_DIRECTORY_ENV} must name the role directory"
            raise AssertionError(message)
        if not scenario:
            message = f"{SCENARIO_ENV} must name the retained scenario"
            raise AssertionError(message)
        return cls(
            command=command,
            role_directory=Path(role_directory),
            scenario=scenario,
            driver=os.environ.get(DRIVER_ENV) or DEFAULT_DRIVER,
        )

    def run(self, action: str, base_config: Path) -> str:
        """Run *action* with *base_config* and return its combined output.

        Parameters
        ----------
        action:
            Molecule action to run, such as ``prepare`` or ``check``.
        base_config:
            Private base configuration the action loads.

        Returns
        -------
        str
            The action's combined standard output and standard error.

        Raises
        ------
        AssertionError
            If the action fails or does not finish inside the time bound.
        SystemExit
            With the conventional 128-plus-signal status when the action is
            interrupted.
        """  # ruff: ignore[docstring-extraneous-exception] - the context manager raises it, which pydoclint cannot follow.
        arguments = [
            *self.words,
            "--base-config",
            str(base_config),
            action,
            "-s",
            self.scenario,
            # The bordered presentation wraps the play recap at the terminal
            # width, so a host's `changed` and `failed` counts can land on
            # different lines. The experiment reads those counts, so it asks
            # for the plain stream both a terminal and CI can parse.
            "--no-command-borders",
        ]
        # Only `prepare` and `destroy` expose `-d`; the other actions read the
        # driver from molecule.yml, which already interpolates
        # CONTAINER_DRIVER. Passing it where it is not accepted would make the
        # action fail for a reason unrelated to the fixture.
        if action == "prepare":
            # Molecule records that an instance has been prepared and skips the
            # action otherwise; the experiment is precisely a repeat of it.
            arguments.extend(["--force", "-d", self.driver])
        with action_process(
            arguments, cwd=self.role_directory, environment=self.environment
        ) as process:
            try:
                stdout, stderr = process.communicate(timeout=MOLECULE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as exc:
                message = (
                    f"molecule {action} did not complete within "
                    f"{MOLECULE_TIMEOUT_SECONDS} seconds"
                )
                raise AssertionError(message) from exc
        output = stdout + stderr
        if process.returncode != 0:
            message = (
                f"molecule {action} failed with status {process.returncode}: "
                f"{ANSI_ESCAPE.sub('', output)[-OUTPUT_TAIL_CHARACTERS:]}"
            )
            raise AssertionError(message)
        return output
