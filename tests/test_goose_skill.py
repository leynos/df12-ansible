"""Unit tests for the goose_skill module."""

import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.modules import goose_skill
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_module_runner import run_module

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
        _ModuleEntryPoint,
    )


class TestGooseSkill:
    """Exercise the goose skill contract."""

    def test_skill_present_writes_bundle(self, tmp_path: Path) -> None:
        """A present skill writes SKILL.md and extra files."""
        skill_dir = tmp_path / "repo-reviewer"
        result = run_module(
            goose_skill,
            {
                "path": str(skill_dir),
                "name": "Repo reviewer",
                "description": "Review repository changes.",
                "body": "Read AGENTS.md before reviewing.",
                "extra_files": {"references/checklist.md": "Check tests and docs.\n"},
            },
        )
        assert result["changed"] is True, "Assertion condition failed"
        expected_skill_document = (
            '---\nname: "Repo reviewer"\n'
            'description: "Review repository changes."\n---\n\n'
            "Read AGENTS.md before reviewing.\n"
        )
        assert (skill_dir / "SKILL.md").read_text(
            encoding="utf-8"
        ) == expected_skill_document, "Assertion condition failed"
        assert (skill_dir / "references" / "checklist.md").read_text(
            encoding="utf-8"
        ) == "Check tests and docs.\n", "Assertion condition failed"

    def test_skill_is_idempotent(self, tmp_path: Path) -> None:
        """A second identical run reports no change."""
        skill_dir = tmp_path / "s"
        args: dict[str, object] = {
            "path": str(skill_dir),
            "name": "S",
            "description": "d",
            "body": "b",
        }
        assert run_module(goose_skill, args)["changed"] is True, (
            "Assertion condition failed"
        )
        assert run_module(goose_skill, args)["changed"] is False, (
            "Assertion condition failed"
        )

    def test_skill_requires_description(self, tmp_path: Path) -> None:
        """A present skill without a description fails."""
        skill_dir = tmp_path / "s"
        module_test_utils.assert_module_fails(
            typ.cast("_ModuleEntryPoint", goose_skill),
            {"path": str(skill_dir), "name": "S"},
            "description",
        )

    def test_absent_skill_removes_bundle_idempotently(self, tmp_path: Path) -> None:
        """Remove an existing skill bundle and leave a second removal unchanged."""
        skill_dir = tmp_path / "review-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("existing\n", encoding="utf-8")
        args: dict[str, object] = {
            "path": str(skill_dir),
            "name": "Review skill",
            "state": "absent",
        }

        first = run_module(goose_skill, args)
        second = run_module(goose_skill, args)

        assert first["changed"] is True, "an existing skill must be removed"
        assert not skill_dir.exists(), "the skill directory must be removed"
        assert second["changed"] is False, "removing an absent skill must be a no-op"
