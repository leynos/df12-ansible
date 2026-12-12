"""Drive a retained infra_tools instance through forced-preparation phases.

`make molecule` runs each infra_tools scenario through its complete Molecule
sequence with `--destroy=never`, then runs the retained-preparation experiment
against that container. This module supplies the experiment's Molecule runner
and the phases it exercises; `infra_tools_retained_molecule` runs Molecule and
`infra_tools_retained_instance` supplies the observations.

The experiment never invents an identity of its own. It reads the scenario,
container, driver, Molecule command, role directory, instance suffix and
Molecule ephemeral directory from the environment and leaves the suffix and the
ephemeral directory untouched, so it acts on exactly the instance the scenario
retained.
"""

from __future__ import annotations

import contextlib
import typing as typ

from infra_tools_retained_molecule import MoleculeRunner, Phase, Sequence
from infra_tools_retained_state import (
    ARCHIVES,
    FIXTURE_SPEC,
    RootRebuild,
    Snapshot,
    recap_counts,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from infra_tools_retained_instance import RetainedInstance


class Experiment:
    """Drive a retained instance through the repeatable-preparation phases.

    Parameters
    ----------
    instance:
        Container the scenario retained.
    runner:
        Molecule runner bound to that scenario.
    directory:
        Private directory for the generated base configurations.
    defaults:
        Parsed infra_tools role defaults, used to confirm the guard inputs.
    """

    def __init__(
        self,
        instance: RetainedInstance,
        runner: MoleculeRunner,
        directory: Path,
        defaults: dict[str, object],
    ) -> None:
        """Record the instance, runner, private directory and role defaults."""
        self.instance = instance
        self.runner = runner
        self.directory = directory
        self.defaults = defaults

    @contextlib.contextmanager
    def identity_guard(self) -> cabc.Iterator[None]:
        """Fail when a phase recreates the container or resets its sentinel.

        Yields
        ------
        None
            Control passes to the guarded phase. It fails when the container
            id or the sentinel changed during the phase.
        """  # ruff: ignore[docstring-missing-exception] - the raise follows the guarded phase, which pydoclint reads as unrelated to the yield.
        before = (self.instance.container_id(), self.instance.sentinel_state())
        try:
            yield
        finally:
            after = (self.instance.container_id(), self.instance.sentinel_state())
        if after != before:
            message = "a retained phase must not recreate or reset the instance"
            raise AssertionError(message)

    def extra_vars(self, name: str, variable: str, value: str) -> Path:
        """Write a private extra-vars file overriding one fixture version.

        Returns
        -------
        Path
            The generated extra-vars file.
        """
        path = self.directory / f"{name}-vars.yml"
        path.write_text(f"---\n{variable}: {value!r}\n", encoding="utf-8")
        return path

    def base_config(self, name: str, extra_vars: Path | None = None) -> Path:
        """Write a private base configuration for the retained actions.

        A scenario's own sequence is far too broad for a retained instance: a
        `check` action would destroy and recreate the container. These base
        configurations reduce each action to the step it names, so a dry run
        stays a dry run on the instance the experiment is observing.

        Returns
        -------
        Path
            The generated base configuration.
        """
        lines = [
            "---",
            "scenario:",
            "  check_sequence:",
            "    - check",
            "  converge_sequence:",
            "    - converge",
        ]
        if extra_vars is not None:
            lines.extend([
                "ansible:",
                "  executor:",
                "    args:",
                "      ansible_playbook:",
                "        - --extra-vars",
                f'        - "@{extra_vars}"',
            ])
        path = self.directory / f"{name}-base.yml"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def prepare(self, config: Path) -> None:
        """Force the preparation to run on the retained instance."""
        with self.identity_guard():
            self.runner.run("prepare", config)

    def check(self, config: Path) -> str:
        """Run the check-only dry run and return its output.

        Returns
        -------
        str
            The dry run's combined output.
        """
        with self.identity_guard():
            return self.runner.run("check", config)

    def converge(self, config: Path) -> str:
        """Converge the retained instance and return its output.

        Returns
        -------
        str
            The convergence's combined output.
        """
        with self.identity_guard():
            return self.runner.run("converge", config)

    def verify(self, config: Path) -> str:
        """Verify the retained instance and return its output.

        Returns
        -------
        str
            The verification's combined output.
        """
        with self.identity_guard():
            return self.runner.run("verify", config)

    def unchanged_phase(self, name: str = "unchanged") -> Phase:
        """Force preparation without changing a version.

        Returns
        -------
        Phase
            The bracketing observations and the reusable configuration.

        Raises
        ------
        AssertionError
            If the fixture is not settled, or the unconditionally recreated
            specification file did not reappear.
        """
        config = self.base_config(name)
        before = self.instance.observe()
        if before.marker != "pinned":
            message = (
                "the complete Molecule run must leave a converged pinned fixture, "
                f"got {before.marker!r}"
            )
            raise AssertionError(message)
        self.instance.remove(FIXTURE_SPEC)
        if self.instance.exists(FIXTURE_SPEC):
            message = "the preparation proof file must start absent"
            raise AssertionError(message)
        self.prepare(config)
        if not self.instance.exists(FIXTURE_SPEC):
            message = "a forced preparation must recreate the specification file"
            raise AssertionError(message)
        return Phase(before=before, after=self.instance.observe(), config=config)

    def changed_version_phase(
        self,
        *,
        name: str,
        variable: str,
        value: str,
        archive: str,
    ) -> Phase:
        """Force preparation with one fixture version overridden.

        Returns
        -------
        Phase
            The bracketing observations and the reusable configuration.
        """
        extra_vars = self.extra_vars(name, variable, value)
        config = self.base_config(name, extra_vars=extra_vars)
        before = self.instance.observe()
        self.prepare(config)
        return Phase(
            before=before,
            after=self.instance.observe(),
            config=config,
            changed_archive=archive,
        )

    def spaced_root_phase(self, *, name: str, root: str) -> RootRebuild:
        """Force preparation twice under a fixture root containing spaces.

        The first preparation builds both archives in a freshly cleared root;
        the second must accept them as they are. An unquoted root in the
        archive checks makes the second preparation mark both archives stale
        and replace them, which the returned identities expose even though
        the replacement bytes match.

        Parameters
        ----------
        name:
            Private name for the generated configuration and extra-vars files.
        root:
            Overridden fixture root, which contains spaces.

        Returns
        -------
        RootRebuild
            The reusable configuration and both preparations' observations.

        Raises
        ------
        AssertionError
            If the overridden root cannot be cleared.
        """
        cleared = self.instance.run("rm", "-rf", root)
        if cleared.returncode != 0:
            message = (
                f"cannot clear the overridden fixture root {root}: "
                f"{cleared.stderr.strip()}"
            )
            raise AssertionError(message)
        extra_vars = self.extra_vars(f"{name}-root", "infra_tools_fixture_root", root)
        config = self.base_config(name, extra_vars=extra_vars)
        self.prepare(config)
        first = self.instance.archive_states(root)
        self.prepare(config)
        second = self.instance.archive_states(root)
        return RootRebuild(
            config=config,
            first=first,
            second=second,
            marker=self.instance.read_text(f"{root}/expected-state").strip(),
            staging_present={
                archive.name: self.instance.exists(f"{root}/{archive.staging}")
                for archive in ARCHIVES
            },
        )

    def run_sequence(self, config: Path) -> Sequence:
        """Dry-run, converge, dry-run and verify the retained instance.

        Returns
        -------
        Sequence
            The planned output, the settled observation and the settled output.

        Raises
        ------
        AssertionError
            If the pre-convergence dry run changes the retained fixture or does
            not plan both installations, or the settled dry run is not clean.
        """  # ruff: ignore[docstring-extraneous-exception] - the raises are delegated to the named requirement helpers.
        before = self.instance.observe()
        planned = self.check(config)
        _require_unchanged(before, self.instance.observe())
        _require_installation_plan(planned)
        self.converge(config)
        settled = self.instance.observe()
        settled_output = self.check(config)
        _require_settled(settled_output, self.instance.name)
        self.verify(config)
        return Sequence(
            planned_output=planned,
            settled=settled,
            settled_output=settled_output,
        )


def _require_unchanged(before: Snapshot, after: Snapshot) -> None:
    """Require a dry run to leave the retained fixture unchanged.

    Raises
    ------
    AssertionError
        If the observation changed.
    """
    if after != before:
        message = (
            "a dry run must not change the retained fixture, but the "
            f"observation changed: {before} -> {after}"
        )
        raise AssertionError(message)


def _require_installation_plan(output: str) -> None:
    """Require the dry run to plan both installations.

    Raises
    ------
    AssertionError
        If either planned installation is missing.
    """
    for label in ("TFLint", "Conftest"):
        if f"Would install {label}" not in output:
            message = (
                f"the prepared fixture must plan a {label} installation: "
                f"{output[-4000:]}"
            )
            raise AssertionError(message)


def _require_settled(output: str, host: str) -> None:
    """Require a settled dry run to fail nothing and plan nothing.

    Raises
    ------
    AssertionError
        If the recap reports a failure or a planned change.
    """
    changed, failed = recap_counts(output, host)
    if failed:
        message = "the settled dry run must not fail a task"
        raise AssertionError(message)
    if changed:
        message = (
            "the settled dry run must plan no infrastructure change, "
            f"but reported {changed}"
        )
        raise AssertionError(message)
