"""Confirm the infra_tools guards accept a retained-instance experiment.

The experiment changes only a fixture version. Before it relies on that, the
role's opening assertion still needs a mapped architecture and a non-empty
pin, and the converge fixture replaces the pin with the rebuilt archive's
checksum. These checks prove those inputs resolve on the retained container;
they do not modify the guards or the fixture.
"""

from __future__ import annotations

import typing as typ

import yaml
from infra_tools_retained_state import ARCHIVES, Archive

if typ.TYPE_CHECKING:
    from pathlib import Path

    from infra_tools_retained_instance import RetainedInstance


def role_defaults(role_directory: Path) -> dict[str, object]:
    """Return the infra_tools role defaults.

    Parameters
    ----------
    role_directory:
        Role directory whose defaults are read.

    Returns
    -------
    dict[str, object]
        Parsed defaults mapping.

    Raises
    ------
    TypeError
        If the defaults file is not a mapping.
    """
    loaded = yaml.safe_load(
        (role_directory / "defaults" / "main.yml").read_text(encoding="utf-8")
    )
    if not isinstance(loaded, dict):
        message = "the infra_tools defaults must be a mapping"
        raise TypeError(message)
    return typ.cast("dict[str, object]", loaded)


def _confirm_tool_pins(
    defaults: dict[str, object], tool: str, architecture: str
) -> None:
    """Require one tool's architecture and checksum pins to resolve.

    Raises
    ------
    TypeError
        If a declared guard mapping is not a mapping.
    AssertionError
        If the architecture or its checksum pin does not resolve.
    """
    arch_map = defaults[f"infra_tools_{tool}_arch_map"]
    checksums = defaults[f"infra_tools_{tool}_checksums"]
    if not isinstance(arch_map, dict) or not isinstance(checksums, dict):
        message = f"the {tool} architecture guard must declare its mapping"
        raise TypeError(message)
    resolved = arch_map.get(architecture)
    if resolved is None:
        message = f"the {tool} architecture guard does not map {architecture!r}"
        raise AssertionError(message)
    if not checksums.get(resolved):
        message = f"the {tool} checksum guard has no pin for {architecture!r}"
        raise AssertionError(message)


def _confirm_published_archive(instance: RetainedInstance, archive: Archive) -> None:
    """Require one published archive to be present and checksummed.

    Raises
    ------
    AssertionError
        If the archive is absent or cannot be hashed.
    """
    if not instance.exists(archive.path):
        message = f"the converge fixture needs the published {archive.name}"
        raise AssertionError(message)
    if not instance.sha256(archive.path):
        message = f"the converge fixture needs a checksummed {archive.name}"
        raise AssertionError(message)


def confirm_guard_inputs(
    instance: RetainedInstance, defaults: dict[str, object]
) -> None:
    """Confirm the architecture and checksum guards accept the experiment.

    The experiment changes only a version variable. The role's opening
    assertion still needs a mapped architecture and a non-empty pin, and the
    converge fixture replaces the pin with the rebuilt archive's checksum. This
    check proves those inputs resolve before the experiment relies on them; it
    does not modify the guards.

    Parameters
    ----------
    instance:
        Container the scenario retained.
    defaults:
        Parsed infra_tools role defaults.

    Raises
    ------
    TypeError
        If a declared guard mapping is not a mapping.
    AssertionError
        If a guard input does not resolve for this instance.
    """  # ruff: ignore[docstring-extraneous-exception] - the raises are delegated to the per-guard helpers.
    architecture = instance.run("uname", "-m").stdout.strip()
    for tool in ("tflint", "conftest"):
        _confirm_tool_pins(defaults, tool, architecture)
    for archive in ARCHIVES:
        _confirm_published_archive(instance, archive)
