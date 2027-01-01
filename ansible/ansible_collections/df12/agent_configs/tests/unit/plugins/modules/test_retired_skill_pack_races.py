"""Change the skills root, or a pack's path, while retirement is under way."""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_inventory,
    skill_pack_publish,
    skill_retirement,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dataclasses.dataclass(slots=True)
class _Module:
    """The part of an Ansible module that retirement needs."""

    check_mode: bool = False


def _pack(directory: Path) -> str:
    """Write a one-file pack and return its tree ID."""
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text("old\n", encoding="utf-8")
    tree = skill_pack_inventory.pack_tree_id(directory)
    assert tree is not None, "the fixture pack must be fingerprintable"
    return tree


def _contents(directory: Path) -> dict[str, str]:
    """Every file below a directory, with its text."""
    return {
        path.relative_to(directory).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def test_a_root_swapped_for_an_outside_link_is_refused_under_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing outside the root's parent is removed, however late it moves."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "agent/skills").resolve()
    tree = _pack(root / "old")
    outside = tmp_path / "outside"
    _pack(outside / "old")
    before = _contents(outside)
    real_lock = skill_pack_publish.destination_lock

    def lock_after_a_swap(module: _Module, locked: Path) -> object:
        """Replace the root with a link while the lock is awaited."""
        root.rename(tmp_path / "agent/aside")
        root.symlink_to(outside, target_is_directory=True)
        return real_lock(module, locked)

    monkeypatch.setattr(skill_pack_publish, "destination_lock", lock_after_a_swap)

    with pytest.raises(ValueError, match="not strictly inside"):
        skill_retirement.retire_skill_packs(
            _Module(), str(root), [{"name": "old", "trees": [tree]}]
        )

    assert _contents(outside) == before, "the outside directory must be untouched"
    assert sorted(path.name for path in outside.iterdir()) == ["old"], "no staging"


def _new_directory(path: Path) -> None:
    """Put a directory with a file of its own there."""
    path.mkdir()
    (path / "new.md").write_text("new\n", encoding="utf-8")


def _dangling_link(path: Path) -> None:
    """Put a link to nothing there."""
    path.symlink_to("nowhere")


@pytest.mark.parametrize(
    "occupy",
    # rename() would replace an empty directory without a word.
    [_new_directory, Path.mkdir, _dangling_link],
    ids=["directory", "empty directory", "dangling link"],
)
def test_a_path_taken_during_staging_is_never_overwritten(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    occupy: cabc.Callable[[Path], None],
) -> None:
    """The newcomer stays, the staged copy stays, and the run fails."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "skills").resolve()
    tree = _pack(root / "old")
    real_tree_id = skill_pack_inventory.pack_tree_id

    def change_once_staged(path: Path) -> str | None:
        """Edit the staged copy, so it must go back, and take its old path."""
        if path.parent.name.startswith(".agent-skills-stage-"):
            (path / "late.md").write_text("late\n", encoding="utf-8")
            occupy(root / "old")
        return real_tree_id(path)

    monkeypatch.setattr(skill_pack_inventory, "pack_tree_id", change_once_staged)

    with pytest.raises(OSError, match="reappeared"):
        skill_retirement.retire_skill_packs(
            _Module(), str(root), [{"name": "old", "trees": [tree]}]
        )

    (staging,) = root.glob(".agent-skills-stage-*")
    staged = _contents(staging / "old")
    assert staged == {"SKILL.md": "old\n", "late.md": "late\n"}, "the copy stays"
    newcomer = root / "old"
    assert newcomer.is_symlink() or newcomer.is_dir(), "the newcomer must stay"
    expected = {"new.md": "new\n"} if occupy is _new_directory else {}
    assert _contents(newcomer) == expected, "and keep what it held"
