"""Structural checks shared by the contract tests of one-role Molecule scenarios.

The ``rust_cleanup`` and ``lody_diagnostics`` scenarios install a standalone
tool from GitHub, so they run only through ``make test-podman``. The same fast
structural facts hold for both: the scenario is scheduled once, follows the
collection scenario conventions, is isolated by the instance suffix, and its
verification names each outcome the role promises. This module holds those
checks once; each scenario's test module supplies its own names and the checks
that are specific to it.
"""

from __future__ import annotations

import typing as typ

import yaml
from molecule_makefile_test_utils import MOLECULE_SCENARIO_TARGETS
from test_yaml_task_utils import iter_yaml_tasks, play_tasks

if typ.TYPE_CHECKING:
    from pathlib import Path


def scenario_yaml(scenario: Path, name: str) -> dict[str, typ.Any]:
    """Load one YAML mapping from a scenario directory.

    Returns
    -------
    dict[str, Any]
        The parsed mapping.
    """
    return yaml.safe_load((scenario / name).read_text(encoding="utf-8"))


def task_names(scenario: Path, playbook: str) -> set[str]:
    """Return every task name in a scenario playbook, nested tasks included.

    Returns
    -------
    set[str]
        The task names.
    """
    return {
        str(task.get("name"))
        for task in iter_yaml_tasks(play_tasks(scenario / playbook))
    }


def assert_registered_once(target: str) -> None:
    """Assert that the public Makefile schedules *target* exactly once."""
    assert MOLECULE_SCENARIO_TARGETS.count(target) == 1, (
        f"{target} must be scheduled exactly once"
    )


def assert_follows_collection_conventions(scenario: Path) -> None:
    """Assert prerun is off, Galaxy has its path option, verify follows idempotence."""
    config = scenario_yaml(scenario, "molecule.yml")
    sequence = config["scenario"]["test_sequence"]

    assert config["prerun"] is False, "collection scenarios skip prerun"
    assert (
        config["dependency"]["options"]["collections-path"] == "~/.ansible/collections"
    ), "Galaxy must install into the user collection path"
    assert not (scenario / "requirements.yml").exists(), (
        "collections are listed in collections.yml, not requirements.yml"
    )
    assert scenario_yaml(scenario, "collections.yml")["collections"], (
        "the scenario must list its collections"
    )
    assert "idempotence" in sequence, "the sequence must prove idempotence"
    assert sequence.index("verify") > sequence.index("idempotence"), (
        "verification follows the idempotence run"
    )


def assert_isolated_by_instance_suffix(scenario: Path) -> None:
    """Assert the platform name and the persistent fact cache carry the suffix."""
    config = scenario_yaml(scenario, "molecule.yml")
    name = config["platforms"][0]["name"]
    cache = config["provisioner"]["config_options"]["defaults"][
        "fact_caching_connection"
    ]

    assert "${MOLECULE_INSTANCE_SUFFIX}" in name, "the platform name needs the suffix"
    assert "${MOLECULE_INSTANCE_SUFFIX}" in cache, "the fact cache needs the suffix"


def assert_plays_leave_the_default_pin(
    scenario: Path, pin_variable: str, playbooks: tuple[str, ...]
) -> None:
    """Assert no named playbook overrides the role's pin variable."""
    text = "\n".join(
        path.read_text(encoding="utf-8")
        for name in playbooks
        if (path := scenario / name).is_file()
    )

    assert pin_variable not in text, (
        f"{playbooks} must leave {pin_variable} at the role default"
    )
