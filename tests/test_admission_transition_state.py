"""Default-gate checks for the admission transition host-state reader.

The reader decides whether the console scripts still point into the current
`buildlimits` environment. A link that resolves to a sibling tool environment
must not count as current, even though it is still under the shared tools
directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from admission_transition_fakes import FakeCommands, install_fakes
from admission_transition_state import (
    EXECUTABLES,
    IsolationPreflightError,
    active_tools,
    read_host_state,
)


@pytest.fixture
def fakes(tmp_path: Path) -> FakeCommands:
    """Install the substitutes under a disposable root."""
    return install_fakes(tmp_path, tmp_path / "supervisor.pid")


def _write_environment(fakes: FakeCommands, name: str, executable: str) -> Path:
    """Write an executable in one tool environment and return its path."""
    target = active_tools(fakes) / name / "bin" / executable
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    target.chmod(0o755)
    return target


def test_links_into_the_buildlimits_environment_are_current(
    fakes: FakeCommands,
) -> None:
    """A complete link set into the current environment is valid."""
    for executable in EXECUTABLES:
        target = _write_environment(fakes, "buildlimits", executable)
        (fakes.bin_dir / executable).symlink_to(target)

    assert read_host_state(fakes).links_valid, (
        "links into the current environment must count as current"
    )


@pytest.mark.parametrize("executable", EXECUTABLES)
def test_a_link_to_a_sibling_environment_is_not_current(
    fakes: FakeCommands, executable: str
) -> None:
    """A link that resolves into another tool environment is stale."""
    for name in EXECUTABLES:
        target = _write_environment(fakes, "buildlimits", name)
        (fakes.bin_dir / name).symlink_to(target)
    sibling = _write_environment(fakes, "other", executable)
    link = fakes.bin_dir / executable
    link.unlink()
    link.symlink_to(sibling)

    assert not read_host_state(fakes).links_valid, (
        "a link into a sibling environment must not count as current"
    )


def test_a_symlinked_installed_target_is_not_current(fakes: FakeCommands) -> None:
    """An installed entry that is itself a symlink is not a current link."""
    executable = EXECUTABLES[0]
    for name in EXECUTABLES:
        target = _write_environment(fakes, "buildlimits", name)
        (fakes.bin_dir / name).symlink_to(target)
    target = active_tools(fakes) / "buildlimits/bin" / executable
    target.unlink()
    target.symlink_to(active_tools(fakes) / "buildlimits/bin" / EXECUTABLES[1])

    assert not read_host_state(fakes).links_valid, (
        "an installed symlink must not count as the expected executable"
    )


def test_a_receipt_with_a_longer_revision_is_not_current(
    fakes: FakeCommands,
) -> None:
    """A revision with trailing hex characters is not the requested pin."""
    receipt = active_tools(fakes) / "buildlimits/uv-receipt.toml"
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(
        "[tool]\n"
        'requirements = [{ name = "buildlimits", '
        'git = "https://example.invalid/buildlimits?rev=' + "a" * 41 + '" }]\n'
        'python = "3.14"\n',
        encoding="utf-8",
    )

    assert read_host_state(fakes).installed_revision is None, (
        "a longer hexadecimal revision must not match the pin by prefix"
    )


def test_a_boolean_slot_value_is_not_an_integer(fakes: FakeCommands) -> None:
    """A TOML boolean is not accepted as a slot count."""
    configuration = fakes.home / ".config/buildlimits/supervisor.toml"
    configuration.parent.mkdir(parents=True, exist_ok=True)
    configuration.write_text("slots = true\n", encoding="utf-8")

    assert read_host_state(fakes).rendered_slots is None, (
        "a boolean must not be read as a slot count"
    )


def test_malformed_configuration_is_reported(fakes: FakeCommands) -> None:
    """An unparseable supervisor configuration fails the state read."""
    configuration = fakes.home / ".config/buildlimits/supervisor.toml"
    configuration.parent.mkdir(parents=True, exist_ok=True)
    configuration.write_text("slots = [\n", encoding="utf-8")

    with pytest.raises(
        IsolationPreflightError, match="invalid supervisor configuration"
    ):
        read_host_state(fakes)
