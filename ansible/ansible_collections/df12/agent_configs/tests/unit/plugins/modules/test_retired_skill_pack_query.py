"""Surveying a skills root writes nothing and takes no lock."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_inventory,
    skill_pack_publish,
    skill_retirement,
)


class _Module:
    """Stand in for the Ansible module the retirement command reads."""

    check_mode = False


def _skill(directory: Path) -> Path:
    """Write a one-file skill pack."""
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text("x\n", encoding="utf-8")
    return directory


@pytest.mark.parametrize("listed", [False, True], ids=["report only", "all kept"])
def test_a_run_that_removes_nothing_leaves_the_home_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, listed: bool
) -> None:
    """No cache directory and no lock file appear for a report."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    _skill(tmp_path / "skills/old")
    retired = [{"name": "old", "trees": ["0" * 40]}] if listed else []

    result = skill_retirement.retire_skill_packs(
        _Module(), str(tmp_path / "skills"), retired
    )

    assert result["untracked"] == ["old"], result
    assert not list(home.iterdir()), "nothing may be written"


def test_a_report_answers_while_the_publication_lock_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A query does not queue behind a publisher."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "skills").resolve()
    _skill(root / "old")
    results: list[dict] = []
    worker = threading.Thread(
        target=lambda: results.append(
            skill_retirement.retire_skill_packs(_Module(), str(root), [])
        )
    )

    with skill_pack_publish.destination_lock(_Module(), root):
        worker.start()
        worker.join(timeout=10)
        assert not worker.is_alive(), "the report must not wait for the lock"

    assert [result["untracked"] for result in results] == [["old"]], results


def test_removal_surveys_again_under_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pack changed while waiting for the lock is judged as it then is."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "skills").resolve()
    pack = _skill(root / "old")
    tree = skill_pack_inventory.pack_tree_id(pack)
    other = _skill(tmp_path / "elsewhere/other")
    real_lock = skill_pack_publish.destination_lock

    def lock_after_an_edit(module: _Module, locked: Path) -> object:
        """Edit the pack as a publisher might before releasing the lock."""
        (pack / "late.md").write_text("late\n", encoding="utf-8")
        # Only a second survey can see a skill that arrived meanwhile.
        other.rename(root / "other")
        return real_lock(module, locked)

    monkeypatch.setattr(skill_pack_publish, "destination_lock", lock_after_an_edit)

    result = skill_retirement.retire_skill_packs(
        _Module(), str(root), [{"name": "old", "trees": [tree]}]
    )

    assert result["kept"] == [{"name": "old", "reason": "modified"}], result
    assert (result["changed"], result["removed"]) == (False, []), result
    assert result["untracked"] == ["old", "other"], result
    assert not list(root.glob(".agent-skills-stage-*")), "nothing is staged"
