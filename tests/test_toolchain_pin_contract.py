"""Check that the Makefile and CI agree on pinned lint-toolchain versions.

The Makefile declares default pins for Ruff and ty, and the lint-test workflow
exports the same variables so CI overrides the Makefile defaults. Both must
name the same version or CI silently diverges from local runs. The contract
asserts synchronization only; it never encodes a specific version, so routine
bumps stay a two-line change.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]

PINNED_TOOL_VARIABLES = ("RUFF_VERSION", "TY_VERSION")


def _makefile_default(variable: str) -> str:
    """Return the default value the Makefile assigns to ``variable``."""
    makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
    match = re.search(
        rf"^{re.escape(variable)}\s*\?=\s*(?P<value>\S+)\s*$",
        makefile,
        flags=re.MULTILINE,
    )
    assert match is not None, f"Makefile must declare a {variable} ?= default"
    return match.group("value")


def _workflow_env(variable: str) -> str:
    """Return the value the lint-test workflow exports for ``variable``."""
    workflow_path = REPO_ROOT / ".github" / "workflows" / "lint-test.yml"
    workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
    env = workflow["jobs"]["lint-test"].get("env", {})
    assert variable in env, f"lint-test workflow must export {variable}"
    return str(env[variable])


@pytest.mark.parametrize("variable", PINNED_TOOL_VARIABLES)
def test_makefile_and_ci_agree_on_tool_pin(variable: str) -> None:
    """The Makefile default and CI export must name the same version."""
    makefile_value = _makefile_default(variable)
    workflow_value = _workflow_env(variable)
    assert makefile_value == workflow_value, (
        f"{variable} diverged: Makefile pins {makefile_value!r} but the "
        f"lint-test workflow exports {workflow_value!r}; bump both together"
    )


@pytest.mark.parametrize("variable", PINNED_TOOL_VARIABLES)
def test_tool_pin_is_an_exact_release(variable: str) -> None:
    """Each pin must be an exact dotted release, not a range or bare name."""
    value = _makefile_default(variable)
    assert re.fullmatch(r"\d+(\.\d+)+", value), (
        f"{variable} must pin an exact release version; got {value!r}"
    )
