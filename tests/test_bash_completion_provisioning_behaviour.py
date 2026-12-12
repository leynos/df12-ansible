"""Behaviour tests for bash-completion provisioning on Rocky Linux 10.

These scenarios observe a host that Molecule has already provisioned with
Podman: Molecule remains the deployment fixture, and the assertions about what
an operator actually gets live here rather than in the scenario's Ansible
verifier.

The instance is addressed by container name. ``make molecule`` converges the
``bash_completion`` rocky10 scenario with ``--destroy=never``, exports
``BASH_COMPLETION_MOLECULE_INSTANCE``, runs this module, and destroys the
instance afterwards. When that variable is unset the scenarios skip, so the
Podman-free ``make test`` gate stays green; when it is set but the container is
not running the scenarios fail rather than skip, so the Molecule gate cannot
pass by silently skipping its only end-to-end coverage.
"""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

INSTANCE_ENV = "BASH_COMPLETION_MOLECULE_INSTANCE"
SUFFIX_ENV = "MOLECULE_INSTANCE_SUFFIX"
DRIVER_ENV = "CONTAINER_DRIVER"
PLATFORM_PREFIX = "bashcomp-rocky10-"
DEFAULT_DRIVER = "podman"
EXEC_TIMEOUT_SECONDS = 120

scenarios("features/bash_completion_provisioning.feature")


class Instance:
    """A running Molecule container that commands can be executed against."""

    def __init__(self, runtime: str, name: str) -> None:
        """Record the container runtime binary and the container name."""
        self.runtime = runtime
        self.name = name

    def run(self, *argv: str) -> subprocess.CompletedProcess[str]:
        """Execute *argv* inside the container and return the completed process."""
        try:
            return subprocess.run(
                [self.runtime, "exec", self.name, *argv],
                check=False,
                capture_output=True,
                text=True,
                timeout=EXEC_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as exc:
            message = (
                f"{' '.join(argv)} did not complete within "
                f"{EXEC_TIMEOUT_SECONDS} seconds in {self.name}"
            )
            raise AssertionError(message) from exc


def _configured_instance_name() -> str | None:
    """Return the configured container name, or None when unset.

    ``BASH_COMPLETION_MOLECULE_INSTANCE`` wins; otherwise the name is derived
    from the Molecule instance suffix the Makefile already generates, matching
    the platform name in the scenario's ``molecule.yml``.

    Returns
    -------
    str | None
        Explicit or derived container name, or ``None`` when neither is configured.
    """
    explicit = os.environ.get(INSTANCE_ENV)
    if explicit:
        return explicit
    suffix = os.environ.get(SUFFIX_ENV)
    return f"{PLATFORM_PREFIX}{suffix}" if suffix else None


def _require_running(runtime: str, name: str) -> None:
    """Fail when the configured container is not running."""
    probe = subprocess.run(
        [runtime, "container", "inspect", "--format", "{{.State.Running}}", name],
        check=False,
        capture_output=True,
        text=True,
        timeout=EXEC_TIMEOUT_SECONDS,
    )
    running = probe.returncode == 0 and probe.stdout.strip() == "true"
    assert running, (
        f"{name} is not a running {runtime} container, so the provisioning "
        f"scenarios cannot observe it: {probe.stderr.strip() or probe.stdout.strip()}"
    )


@given("a provisioned Rocky Linux 10 instance", target_fixture="instance")
def provisioned_instance() -> Instance:
    """Return the Molecule-provisioned container under test."""
    name = _configured_instance_name()
    if name is None:
        pytest.skip(
            f"set {INSTANCE_ENV} to a converged Molecule instance to run the "
            "bash_completion provisioning scenarios (see `make molecule`)"
        )
    runtime = os.environ.get(DRIVER_ENV) or DEFAULT_DRIVER
    resolved = shutil.which(runtime)
    assert resolved is not None, f"{runtime} is required to reach {name}"
    _require_running(resolved, name)
    return Instance(resolved, name)


@when(
    "the installed bash-completion package version is queried",
    target_fixture="package_version",
)
def query_package_version(instance: Instance) -> str:
    """Query RPM for the installed bash-completion epoch, version, and release."""
    result = instance.run("rpm", "-q", "--qf", "%{EVR}", "bash-completion")
    assert result.returncode == 0, (
        f"rpm could not report an installed bash-completion: {result.stderr.strip()}"
    )
    return result.stdout.strip()


@then(parsers.parse('the reported package version is "{expected}"'))
def package_version_matches(package_version: str, expected: str) -> None:
    """Assert the pinned release is the one actually installed."""
    assert package_version == expected, (
        f"expected bash-completion {expected}, found {package_version!r}"
    )


@when(
    "an interactive login shell reports the bash-completion version",
    target_fixture="shell_version",
)
def query_shell_version(instance: Instance) -> str:
    """Report ``BASH_COMPLETION_VERSINFO`` from an interactive login shell.

    An interactive login shell is what an operator actually gets, and it is the
    only context in which the profile scripts that source bash-completion run.

    Returns
    -------
    str
        Reported bash-completion version from the interactive login shell.
    """
    result = instance.run("bash", "-lic", 'echo "${BASH_COMPLETION_VERSINFO[*]}"')
    assert result.returncode == 0, (
        f"the interactive login shell failed: {result.stderr.strip()}"
    )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert lines, (
        "the interactive login shell reported no BASH_COMPLETION_VERSINFO, so "
        "bash-completion did not load"
    )
    return lines[-1].strip()


@then(parsers.parse('the reported shell version is "{expected}"'))
def shell_version_matches(shell_version: str, expected: str) -> None:
    """Assert the loaded bash-completion is the pinned major and minor version."""
    assert shell_version.startswith(expected), (
        f"expected bash-completion {expected} to load in an interactive shell, "
        f"got {shell_version!r}"
    )


@when(
    parsers.parse('a non-interactive shell loads the completion for "{command}"'),
    target_fixture="loaded_completion",
)
def load_completion(instance: Instance, command: str) -> str:
    """Source bash-completion and load *command*'s completion on demand.

    ``--norc`` keeps this independent of the login-shell path above, so the
    on-demand loader is exercised on its own.

    Returns
    -------
    str
        Shell output confirming the command completion registration.
    """
    script = (
        "source /usr/share/bash-completion/bash_completion && "
        f"_comp_load {command} && complete -p {command}"
    )
    result = instance.run("bash", "--norc", "-c", script)
    assert result.returncode == 0, (
        f"loading the {command} completion on demand failed: {result.stderr.strip()}"
    )
    return result.stdout


@then(parsers.parse('a completion is registered for "{command}"'))
def completion_is_registered(loaded_completion: str, command: str) -> None:
    """Assert ``complete -p`` reports a registration for the command."""
    assert command in loaded_completion, (
        f"expected a completion registration for {command}, got "
        f"{loaded_completion.strip()!r}"
    )
