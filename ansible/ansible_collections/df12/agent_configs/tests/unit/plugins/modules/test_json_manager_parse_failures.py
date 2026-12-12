"""Boundary tests for malformed JSON in the remaining JSON managers.

``load_json_file_or_fail`` turns a parse error into a module failure that names
the offending path. These tests drive the real entry points, rather than the
shared helper, so a manager that reverts to the pure loader is caught.
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    factory_droid_model,
    goose_custom_provider,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
)

# ``state=absent`` reaches the read before any present-state validation, so the
# only failure these runs can produce is the parse error under test.
_MALFORMED_CASES = (
    pytest.param(
        factory_droid_model,
        {"model": "gpt-4.1", "state": "absent"},
        id="factory-droid-model",
    ),
    pytest.param(
        goose_custom_provider,
        {"name": "example", "state": "absent"},
        id="goose-custom-provider",
    ),
)


@pytest.mark.parametrize(("module", "args"), _MALFORMED_CASES)
def test_json_manager_reports_malformed_file_with_its_path(
    module: types.ModuleType, args: dict[str, object], tmp_path: Path
) -> None:
    """A malformed document fails the module naming the offending path."""
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")

    assert_module_fails(
        module, {**args, "path": str(path)}, f"Failed to parse JSON file {path}"
    )
