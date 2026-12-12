#!/usr/bin/env python3
"""Run trusted Git commands for disposable Molecule repositories."""

from __future__ import annotations

# S404 is limited to this fixed-argv, shell-free Git executor.
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


class FixtureGit:
    """Run trusted Git argument vectors in the isolated Molecule fixture.

    Parameters
    ----------
    git_binary : str
        System Git path returned by ``resolve_fixture_git_binary``.
    environment : dict of str to str
        Clean fixture environment returned by ``fixture_git_environment``.

    Notes
    -----
    Builder/verifier arguments use shell-free argv; Git uses a constrained path
    with clean routing, and repository paths remain single arguments.

    Examples
    --------
    >>> from fixture_git_support import (
    ...     fixture_git_environment,
    ...     resolve_fixture_git_binary,
    ... )
    >>> git = FixtureGit(resolve_fixture_git_binary(), fixture_git_environment())
    >>> git.output(("version",)).startswith("git version")
    True
    """

    def __init__(self, git_binary: str, environment: dict[str, str]) -> None:
        """Initialize the fixed Git executable and isolated child environment.

        Parameters
        ----------
        git_binary : str
            System Git path returned by ``resolve_fixture_git_binary``.
        environment : dict of str to str
            Child environment returned by ``fixture_git_environment``.
        """
        self.git_binary = git_binary
        self.environment = environment

    def run(
        self,
        arguments: cabc.Sequence[str],
        repository: Path | None = None,
        *,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """Run one Git command without loading user hooks or configuration.

        Parameters
        ----------
        arguments : collections.abc.Sequence of str
            Fixed Git subcommand and option arguments supplied by this fixture.
        repository : pathlib.Path or None, optional
            Repository passed to Git's ``-C`` option; ``None`` runs without a
            working-tree context.
        check : bool, optional
            Whether a non-zero Git exit status raises ``CalledProcessError``.

        Returns
        -------
        subprocess.CompletedProcess of str
            Captured text output and exit status from Git.

        Notes
        -----
        subprocess.CalledProcessError
            If ``check`` is true and Git exits unsuccessfully.
        """
        command = [
            self.git_binary,
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.attributesFile=/dev/null",
            "-c",
            "core.autocrlf=false",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgSign=false",
        ]
        if repository is not None:
            command.extend(("-C", str(repository)))
        command.extend(arguments)
        # S603: trusted system Git receives fixed argv, shell=False, and clean env.
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
            command,
            check=check,
            capture_output=True,
            env=self.environment,
            shell=False,
            text=True,
        )

    def output(
        self,
        arguments: cabc.Sequence[str],
        repository: Path | None = None,
    ) -> str:
        """Return trimmed standard output from a successful Git command.

        Parameters
        ----------
        arguments : collections.abc.Sequence of str
            Fixed Git subcommand and option arguments supplied by this fixture.
        repository : pathlib.Path or None, optional
            Repository passed to Git's ``-C`` option; ``None`` runs without a
            working-tree context.

        Returns
        -------
        str
            Standard output with surrounding whitespace removed.

        Notes
        -----
        subprocess.CalledProcessError
            If Git exits unsuccessfully.
        """
        return self.run(arguments, repository).stdout.strip()
