"""Unit tests for the goose_recipe module."""

import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.modules import goose_recipe
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_module_runner import run_module
from test_yaml_task_utils import load_yaml_mapping

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
        _ModuleEntryPoint,
    )


class TestGooseRecipe:
    """Exercise the goose recipe contract."""

    def test_recipe_present_writes_document(self, tmp_path: Path) -> None:
        """A present recipe writes the expected document."""
        recipe = tmp_path / "wyvern.yaml"
        result = run_module(
            goose_recipe,
            {
                "path": str(recipe),
                "name": "wyvern",
                "description": "Fast reconnaissance sub-agent.",
                "instructions": "You are wyvern.",
            },
        )
        assert result["changed"] is True, (
            f"creating a recipe must report changed, got {result!r}"
        )
        expected_recipe = {
            "id": "wyvern",
            "version": "1.0.0",
            "title": "wyvern",
            "description": "Fast reconnaissance sub-agent.",
            "instructions": "You are wyvern.",
        }
        assert load_yaml_mapping(recipe) == expected_recipe, (
            "present recipe must render the expected YAML document"
        )

    def test_recipe_is_idempotent(self, tmp_path: Path) -> None:
        """A second identical run reports no change."""
        recipe = tmp_path / "wyvern.yaml"
        args: dict[str, object] = {
            "path": str(recipe),
            "name": "wyvern",
            "description": "d",
            "instructions": "i",
        }
        assert run_module(goose_recipe, args)["changed"] is True, (
            "the initial recipe write must report changed"
        )
        assert run_module(goose_recipe, args)["changed"] is False, (
            "an identical recipe write must report unchanged"
        )

    def test_recipe_requires_instructions(self, tmp_path: Path) -> None:
        """A present recipe without instructions fails."""
        recipe = tmp_path / "wyvern.yaml"
        module_test_utils.assert_module_fails(
            typ.cast("_ModuleEntryPoint", goose_recipe),
            {"path": str(recipe), "name": "wyvern", "description": "d"},
            "instructions",
        )

    def test_recipe_extra_cannot_override_managed_fields(self, tmp_path: Path) -> None:
        """The extra mapping may not replace managed recipe keys."""
        recipe = tmp_path / "wyvern.yaml"
        module_test_utils.assert_module_fails(
            typ.cast("_ModuleEntryPoint", goose_recipe),
            {
                "path": str(recipe),
                "name": "wyvern",
                "description": "d",
                "instructions": "i",
                "extra": {"instructions": "evil"},
            },
            "extra cannot override managed recipe fields",
        )

    def test_recipe_absent_removes_file(self, tmp_path: Path) -> None:
        """Removing a recipe deletes the file."""
        recipe = tmp_path / "wyvern.yaml"
        run_module(
            goose_recipe,
            {
                "path": str(recipe),
                "name": "wyvern",
                "description": "d",
                "instructions": "i",
            },
        )
        result = run_module(
            goose_recipe, {"path": str(recipe), "name": "wyvern", "state": "absent"}
        )
        assert result["changed"] is True, (
            f"removing a recipe must report changed, got {result!r}"
        )
        assert not recipe.exists(), (
            f"absent recipe must remove {recipe}, which still exists"
        )
