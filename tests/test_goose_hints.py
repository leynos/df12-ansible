"""Unit tests for the goose_hints module."""

from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.modules import goose_hints
from ansible_module_runner import run_module


class TestGooseHints:
    """Exercise the goose hints contract."""

    def test_hints_present_writes_managed_block(self, tmp_path: Path) -> None:
        """A present hints block is written with markers around the content."""
        hints = tmp_path / ".goosehints"
        result = run_module(
            goose_hints,
            {"path": str(hints), "content": "Read AGENTS.md before changes."},
        )
        assert result["changed"] is True, "Assertion condition failed"
        text = hints.read_text(encoding="utf-8")
        assert all(
            fragment in text
            for fragment in (
                "<!-- BEGIN ANSIBLE MANAGED BLOCK: goose-hints -->",
                "Read AGENTS.md before changes.",
                "<!-- END ANSIBLE MANAGED BLOCK: goose-hints -->",
            )
        ), "Required fragments must be present"

    def test_hints_is_idempotent(self, tmp_path: Path) -> None:
        """A second identical run reports no change."""
        hints = tmp_path / ".goosehints"
        args: dict[str, object] = {"path": str(hints), "content": "Be concise."}
        assert run_module(goose_hints, args)["changed"] is True, (
            "Assertion condition failed"
        )
        assert run_module(goose_hints, args)["changed"] is False, (
            "Assertion condition failed"
        )

    def test_hints_preserves_operator_content(self, tmp_path: Path) -> None:
        """Operator-authored content outside the block is preserved."""
        hints = tmp_path / ".goosehints"
        hints.write_text("My own hint\n", encoding="utf-8")
        run_module(goose_hints, {"path": str(hints), "content": "Managed hint"})
        text = hints.read_text(encoding="utf-8")
        assert text.startswith("My own hint\n"), "Assertion condition failed"
        assert "Managed hint" in text, "Assertion condition failed"

    def test_hints_block_is_replaced_not_duplicated(self, tmp_path: Path) -> None:
        """Updating the content replaces the existing block in place."""
        hints = tmp_path / ".goosehints"
        run_module(goose_hints, {"path": str(hints), "content": "First"})
        run_module(goose_hints, {"path": str(hints), "content": "Second"})
        text = hints.read_text(encoding="utf-8")
        assert text.count("BEGIN ANSIBLE MANAGED BLOCK") == 1, (
            "Assertion condition failed"
        )
        assert "First" not in text, "Assertion condition failed"
        assert "Second" in text, "Assertion condition failed"

    def test_hints_absent_removes_block_but_keeps_operator_content(
        self,
        tmp_path: Path,
    ) -> None:
        """Removing the block keeps operator content."""
        hints = tmp_path / ".goosehints"
        hints.write_text("Keep me\n", encoding="utf-8")
        run_module(goose_hints, {"path": str(hints), "content": "Managed"})
        result = run_module(goose_hints, {"path": str(hints), "state": "absent"})
        assert result["changed"] is True, "Assertion condition failed"
        text = hints.read_text(encoding="utf-8")
        assert "Keep me" in text, "Assertion condition failed"
        assert "MANAGED BLOCK" not in text, "Assertion condition failed"

    def test_hints_absent_removes_file_when_only_managed(self, tmp_path: Path) -> None:
        """Removing the block deletes the file when nothing else remains."""
        hints = tmp_path / ".goosehints"
        run_module(goose_hints, {"path": str(hints), "content": "Managed"})
        run_module(goose_hints, {"path": str(hints), "state": "absent"})
        assert not hints.exists(), "Assertion condition failed"
