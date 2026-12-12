"""Shared structure for the infrastructure fixture preparation contracts.

Both fixture-preparation test modules inspect the same Molecule playbook. These
helpers name its tasks and read its declarations once, so the marker contract
and the archive-rebuild contract stay in separate test modules without repeating
the YAML traversal.
"""

from __future__ import annotations

from pathlib import Path

from test_yaml_task_utils import (
    YamlTask,
    iter_yaml_tasks,
    load_yaml_tasks,
    play_tasks,
)

ROLE_ROOT = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/infra_tools"
)
SHARED_PREPARE = ROLE_ROOT / "molecule/rocky10/prepare.yml"
UPDATE_PREPARE = ROLE_ROOT / "molecule/rocky10-update/prepare.yml"
CHECK_STATE = ROLE_ROOT / "molecule/rocky10/check_state.yml"
FIXTURE_ARCHIVES = ROLE_ROOT / "molecule/rocky10/fixture_archives.yml"

MARKER_TASK = "Record the derived installed-tool state"
DERIVE_TASK = "Derive whether the installed tools match the pinned versions"
REMOVE_TASK = "Remove installed tools that do not match the pinned versions"
STAT_TASK = "Inspect the installed fixture executables"
PROBE_TASK = "Probe the installed fixture executables"
SOURCE_TASK = "Checksum the fixture executable sources"
MEMBER_TASK = "Read the published archive root members' checksums"
STRUCTURE_TASK = "Verify each published archive's structure and root member type"
STALE_TASK = "Derive which published archives are stale"
STAGING_TASK = "Remove stale fixture archive staging files"
BUILD_TASK = "Build each stale fixture archive beside its published path"
PUBLISH_TASK = "Publish each rebuilt fixture archive"
SPEC_TASK = "Write the fixture OpenTofu package specification"
RPM_TASK = "Build the fixture OpenTofu RPM"
OUTDATED_TASK = "Write outdated installed tool versions"
OUTDATED_MARKER_TASK = "Record the prepared outdated installed tools"


def shared_tasks() -> list[YamlTask]:
    """Return the shared preparation's top-level tasks.

    Returns
    -------
    list[YamlTask]
        Task mappings of the shared preparation playbook.
    """
    return play_tasks(SHARED_PREPARE)


def play_vars() -> dict[str, object]:
    """Return the shared preparation's play variables.

    Returns
    -------
    dict[str, object]
        Mapping of the play's declared fixture and archive variables.
    """
    play = load_yaml_tasks(SHARED_PREPARE)[0]
    variables = play.get("vars")
    assert isinstance(variables, dict), (  # ruff: ignore[assert] - test helper assertion
        "the preparation must declare fixture vars"
    )
    return variables


def task_index(tasks: list[YamlTask], name: str) -> int:
    """Return the position of the task named *name* in *tasks*.

    Returns
    -------
    int
        Zero-based position of the named task.
    """
    names = [task.get("name") for task in tasks]
    assert name in names, (  # ruff: ignore[assert] - test helper assertion
        f"expected task {name!r} to exist"
    )
    return names.index(name)


def creates_guards(tasks: list[YamlTask]) -> list[tuple[object, object]]:
    """Return the ``creates`` guards declared by every task's module arguments.

    Returns
    -------
    list[tuple[object, object]]
        Task name paired with the guarded path, in task order.
    """
    return [
        (task.get("name"), module_args["creates"])
        for task in iter_yaml_tasks(tasks)
        for module_args in task.values()
        if isinstance(module_args, dict) and "creates" in module_args
    ]


def archive_specs() -> list[dict[str, object]]:
    """Return the declared fixture archive specifications.

    Returns
    -------
    list[dict[str, object]]
        One mapping per published archive, in declaration order.
    """
    archives = play_vars().get("infra_tools_fixture_archives")
    assert isinstance(archives, list), (  # ruff: ignore[assert] - test helper assertion
        "the preparation must declare its archives"
    )
    assert all(isinstance(archive, dict) for archive in archives), (  # ruff: ignore[assert] - test helper assertion
        "each archive specification must be a mapping"
    )
    return archives
