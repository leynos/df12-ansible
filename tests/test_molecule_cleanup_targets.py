"""Regression tests for the Makefile's Molecule cleanup targets.

``make molecule-cleanup-<role>-<scenario>`` is the fallback the scenario runner
uses to destroy the instance a failed scenario leaves behind, so each cleanup
target must run ``molecule destroy`` from the same role directory, and for the
same scenario, as the scenario target it belongs to. The Makefile derives the
cleanup target names from the scheduled scenario list; these tests cover the
per-target variables that list cannot supply, one row per scheduled scenario,
plus the shared rule that reads them.
"""

from __future__ import annotations

import pytest
from coderabbit_cli_test_utils import MAKEFILE
from molecule_cleanup_makefile_test_utils import (
    assert_cleanup_rule_wires_the_run,
    assert_cleanup_target_mirrors_scenario,
    assert_every_cleanup_target_is_mapped,
)
from molecule_makefile_test_utils import (
    MOLECULE_SCENARIO_TARGETS,
)
from molecule_scenario_targets import combined_makefile_text


@pytest.mark.parametrize("scenario_target", MOLECULE_SCENARIO_TARGETS)
def test_cleanup_target_destroys_its_own_scenario(scenario_target: str) -> None:
    """Each cleanup target must destroy the instance its scenario created."""
    assert_cleanup_target_mirrors_scenario(scenario_target, combined_makefile_text())


def test_every_scheduled_scenario_has_a_cleanup_directory() -> None:
    """The cleanup mappings must cover the scheduled targets exactly."""
    assert_every_cleanup_target_is_mapped(combined_makefile_text())


def test_cleanup_rule_destroys_this_run_and_no_other() -> None:
    """The shared cleanup rule must forward the suffix and call destroy."""
    assert_cleanup_rule_wires_the_run(MAKEFILE.read_text(encoding="utf-8"))
