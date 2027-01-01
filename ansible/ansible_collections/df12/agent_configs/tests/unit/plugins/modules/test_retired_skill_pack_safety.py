"""Keep any pack whose content cannot be established in full."""

from __future__ import annotations

import os
import shutil
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_inventory,
)
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_pack_publish import (
    manage_skill_repository_packs,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    retired_skill_packs,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    GitModule,
    upstream,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_skill_repo_fixtures import (
    snapshot as filesystem_snapshot,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    run_module,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_NOT_ROOT = pytest.mark.skipif(
    os.geteuid() == 0, reason="root reads directories whatever their mode"
)


def _published(root: Path) -> tuple[Path, str]:
    """Install a pack and return it with the tree ID of that exact content."""
    pack = root / "old"
    pack.mkdir(parents=True)
    (pack / "SKILL.md").write_text("old\n", encoding="utf-8")
    (pack / "SKILL.md").chmod(0o644)
    tree = skill_pack_inventory.pack_tree_id(pack)
    assert tree is not None, "the fixture pack must be fingerprintable"
    return pack, tree


def _retire(root: Path, tree: str, **extra: object) -> dict[str, object]:
    """Run the module against the fixture root."""
    return run_module(
        retired_skill_packs,
        {"path": str(root), "retired": [{"name": "old", "trees": [tree]}], **extra},
    )


@_NOT_ROOT
@pytest.mark.parametrize("mode", [0o000, 0o600], ids=["unlisted", "unsearchable"])
def test_an_unreadable_directory_keeps_the_pack(tmp_path: Path, mode: int) -> None:
    """Hidden content must not leave the visible rest matching a published tree."""
    pack, tree = _published(tmp_path / "skills")
    (pack / "mine").mkdir()
    (pack / "mine/notes.md").write_text("mine\n", encoding="utf-8")
    (pack / "mine").chmod(mode)
    try:
        result = _retire(tmp_path / "skills", tree)
    finally:
        (pack / "mine").chmod(0o755)

    assert result["kept"] == [{"name": "old", "reason": "unreadable"}], result
    assert (result["changed"], result["removed"]) == (False, []), result
    assert (pack / "mine/notes.md").is_file(), "the pack must stay where it was"


def _failing_scandir(
    monkeypatch: pytest.MonkeyPatch, broken: Path
) -> cabc.Callable[..., object]:
    """Make listing one directory fail as a disk or permission fault would."""
    real = os.scandir

    def scandir(path: str | os.PathLike[str] = ".") -> object:
        """Fail for the broken directory only."""
        if Path(path) == broken:
            raise OSError(5, "Input/output error", str(path))
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    return real


def test_a_listing_error_keeps_the_pack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A traversal error is never read as an empty directory."""
    pack, tree = _published(tmp_path / "skills")
    (pack / "mine").mkdir()
    (pack / "mine/notes.md").write_text("mine\n", encoding="utf-8")
    _failing_scandir(monkeypatch, pack / "mine")

    result = _retire(tmp_path / "skills", tree)

    assert result["kept"] == [{"name": "old", "reason": "unreadable"}], result
    assert (pack / "SKILL.md").is_file(), "the pack must stay where it was"


def test_publication_refuses_a_pack_it_cannot_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The publisher must not replace a pack it has only partly seen."""
    url = upstream(tmp_path / "source")
    root = tmp_path / "installed"
    options = {"repositories": [url], "cache_dir": str(tmp_path / "cache")}
    module = GitModule()
    manage_skill_repository_packs(module, str(root), "codex", **options)
    (root / "demo/mine").mkdir()
    before = filesystem_snapshot(root)
    _failing_scandir(monkeypatch, root / "demo/mine")

    with pytest.raises(OSError, match="Input/output error"):
        manage_skill_repository_packs(module, str(root), "codex", **options)

    monkeypatch.undo()
    assert filesystem_snapshot(root) == before, "the installed pack must not change"


@_NOT_ROOT
def test_a_pack_that_cannot_be_deleted_whole_is_left_whole(tmp_path: Path) -> None:
    """A read-only directory would stop deletion halfway."""
    pack = tmp_path / "skills/old"
    (pack / "refs").mkdir(parents=True)
    (pack / "SKILL.md").write_text("old\n", encoding="utf-8")
    (pack / "refs/a.md").write_text("a\n", encoding="utf-8")
    tree = skill_pack_inventory.pack_tree_id(pack)
    (pack / "refs").chmod(0o500)
    try:
        result = _retire(tmp_path / "skills", str(tree))
    finally:
        (pack / "refs").chmod(0o755)

    assert result["kept"] == [{"name": "old", "reason": "read-only"}], result
    assert (pack / "SKILL.md").is_file(), "the pack must stay where it was"


def test_a_failed_deletion_leaves_the_rest_in_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What could not be deleted goes back, and the run fails."""
    pack, tree = _published(tmp_path / "skills")

    def rmtree(path: Path) -> None:
        """Fail as a disk fault would."""
        raise OSError(5, "Input/output error", str(path))

    monkeypatch.setattr(shutil, "rmtree", rmtree)

    with pytest.raises(AnsibleFailJsonError, match="Input/output error"):
        _retire(tmp_path / "skills", tree)

    assert (pack / "SKILL.md").is_file(), "the pack must be back in place"
    assert not list((tmp_path / "skills").glob(".agent-skills-stage-*")), (
        "nothing may be left hidden"
    )


def test_a_pack_that_changes_on_its_way_out_is_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Content written between the survey and the move survives."""
    pack, tree = _published(tmp_path / "skills")
    for name in ("mine", "zed"):
        (tmp_path / "skills" / name).mkdir()
        (tmp_path / "skills" / name / "SKILL.md").write_text("x\n", encoding="utf-8")
    real_rename = Path.rename

    def rename(source: Path, target: Path) -> Path:
        """Add a file just before the pack is moved aside."""
        if source == pack:
            (pack / "late.md").write_text("late\n", encoding="utf-8")
        return real_rename(source, target)

    monkeypatch.setattr(Path, "rename", rename)

    result = run_module(
        retired_skill_packs,
        {
            "path": str(tmp_path / "skills"),
            "retired": [
                {"name": "old", "trees": [tree]},
                {"name": "zed", "trees": [tree]},
            ],
        },
    )

    # The pack put back is listed like any other, in its sorted place.
    kept = [(entry["name"], entry["reason"]) for entry in result["kept"]]
    assert kept == [("old", "modified"), ("zed", "modified")], result
    assert result["untracked"] == ["mine", "old", "zed"], result
    assert (result["changed"], result["removed"]) == (False, []), result
    assert (pack / "late.md").is_file(), "the late file must be back in place"
    assert not list((tmp_path / "skills").glob(".agent-skills-stage-*")), (
        "no staging directory may remain"
    )


def test_a_pack_put_back_without_its_skill_file_is_not_a_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is still kept, but there is no untracked skill to report."""
    pack, tree = _published(tmp_path / "skills")
    real_rename = Path.rename

    def rename(source: Path, target: Path) -> Path:
        """Remove the skill file just before the pack is moved aside."""
        if source == pack:
            (pack / "SKILL.md").rename(pack / "notes.md")
        return real_rename(source, target)

    monkeypatch.setattr(Path, "rename", rename)

    result = _retire(tmp_path / "skills", tree)

    assert result["kept"] == [{"name": "old", "reason": "modified"}], result
    assert result["untracked"] == [], result
    assert (pack / "notes.md").is_file(), "the pack must be back in place"


def test_check_mode_leaves_the_whole_tree_untouched(tmp_path: Path) -> None:
    """A dry run writes nothing: no removal, no staging, no timestamp change."""
    _, tree = _published(tmp_path / "skills")
    before = filesystem_snapshot(tmp_path / "skills")

    result = _retire(tmp_path / "skills", tree, _ansible_check_mode=True)

    assert result["removed"] == ["old"], result
    assert filesystem_snapshot(tmp_path / "skills") == before, "nothing may change"


def _hide_os_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``Path.is_file`` answer False on any error, as Python 3.14 does."""
    real = Path.is_file

    def is_file(path: Path) -> bool:
        """Answer False where older releases raise."""
        try:
            return real(path)
        except OSError:
            return False

    monkeypatch.setattr(Path, "is_file", is_file)


@_NOT_ROOT
@pytest.mark.parametrize("hides_errors", [False, True], ids=["native", "python-3.14"])
def test_a_skill_that_cannot_be_searched_is_still_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, hides_errors: bool
) -> None:
    """An untracked directory that may hold a skill is named, not left out."""
    root = tmp_path / "skills"
    hidden = root / "hidden"
    hidden.mkdir(parents=True)
    (root / "empty").mkdir()
    (hidden / "SKILL.md").write_text("x\n", encoding="utf-8")
    hidden.chmod(0o600)
    if hides_errors:
        _hide_os_errors(monkeypatch)
    try:
        result = run_module(retired_skill_packs, {"path": str(root), "retired": []})
    finally:
        hidden.chmod(0o755)

    assert result["untracked"] == ["hidden"], result
