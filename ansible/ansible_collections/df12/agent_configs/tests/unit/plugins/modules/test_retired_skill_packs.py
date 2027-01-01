"""Exercise retired skill pack removal against real directories and Git."""

from __future__ import annotations

import json
import os
import subprocess
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    retired_skill_packs,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

_PACK: typ.Final = {
    "SKILL.md": "---\nname: old\n---\n",
    "references/options.md": "options\n",
    "scripts/run": "#!/bin/sh\nexit 0\n",
}


def _write_pack(directory: Path, files: dict[str, str] | None = None) -> Path:
    """Write one pack, the published one unless files are given."""
    for name, content in (_PACK if files is None else files).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755 if name.startswith("scripts/") else 0o644)
    return directory


def _git_tree(directory: Path) -> str:
    """Return the tree ID that Git itself records for a directory."""
    env = os.environ | {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    git_dir = directory.parent / f"{directory.name}.git"
    base = ["git", f"--git-dir={git_dir}", f"--work-tree={directory}"]
    subprocess.run([*base, "init", "--quiet"], check=True, env=env)
    subprocess.run([*base, "add", "--all"], check=True, env=env)
    result = subprocess.run(
        [*base, "write-tree"], check=True, env=env, capture_output=True, text=True
    )
    return result.stdout.strip()


@pytest.fixture
def published_tree(tmp_path: Path) -> str:
    """Tree ID of the pack as its repository once published it."""
    return _git_tree(_write_pack(tmp_path / "upstream" / "old"))


def _arguments(root: Path, tree: str, *, check_mode: bool = False) -> dict[str, object]:
    """Build the module arguments that retire the fixture pack."""
    return {
        "path": str(root),
        "retired": [{"name": "old", "trees": [tree]}],
        "_ansible_check_mode": check_mode,
    }


def test_a_published_copy_is_removed_once(tmp_path: Path, published_tree: str) -> None:
    """An exact copy goes, and a second run changes nothing."""
    root = tmp_path / "skills"
    _write_pack(root / "old")

    first = run_module(retired_skill_packs, _arguments(root, published_tree))
    second = run_module(retired_skill_packs, _arguments(root, published_tree))

    assert (first["changed"], first["removed"]) == (True, ["old"]), first
    assert (second["changed"], second["removed"]) == (False, []), second
    assert not (root / "old").exists(), "the retired pack should be gone"
    assert not list(root.glob(".agent-skills-stage-*")), "no staging should remain"


def test_owner_only_permissions_are_not_an_edit(
    tmp_path: Path, published_tree: str
) -> None:
    """Older installers wrote 0600 and 0700; Git records neither difference."""
    root = tmp_path / "skills"
    pack = _write_pack(root / "old")
    (pack / "SKILL.md").chmod(0o600)
    (pack / "scripts/run").chmod(0o700)

    result = run_module(retired_skill_packs, _arguments(root, published_tree))

    assert result["removed"] == ["old"], result


def _edit(pack: Path) -> None:
    """Change a published file."""
    (pack / "SKILL.md").write_text("mine\n", encoding="utf-8")


def _add_file(pack: Path) -> None:
    """Add a file of the owner's."""
    (pack / "notes.md").write_text("mine\n", encoding="utf-8")


def _add_empty_directory(pack: Path) -> None:
    """Add a directory Git would not record."""
    (pack / "mine").mkdir()


def _delete_file(pack: Path) -> None:
    """Remove a published file."""
    (pack / "references/options.md").unlink()


def _make_executable(pack: Path) -> None:
    """Change the mode Git records."""
    (pack / "SKILL.md").chmod(0o755)


def _add_fifo(pack: Path) -> None:
    """Add content Git cannot record."""
    os.mkfifo(pack / "pipe")


@pytest.mark.parametrize(
    "change",
    [_edit, _add_file, _add_empty_directory, _delete_file, _make_executable, _add_fifo],
)
def test_a_changed_pack_is_left_and_reported(
    tmp_path: Path, published_tree: str, change: cabc.Callable[[Path], None]
) -> None:
    """Anything the owner changed keeps the directory."""
    root = tmp_path / "skills"
    change(_write_pack(root / "old"))

    result = run_module(retired_skill_packs, _arguments(root, published_tree))

    assert result["changed"] is False, result
    assert result["kept"] == [{"name": "old", "reason": "modified"}], result
    assert (root / "old").is_dir(), "a changed pack must survive"


def test_a_linked_pack_and_its_target_are_left(
    tmp_path: Path, published_tree: str
) -> None:
    """A link is the owner's arrangement, whatever it points at."""
    root = tmp_path / "skills"
    target = _write_pack(tmp_path / "elsewhere" / "old")
    root.mkdir()
    (root / "old").symlink_to(target)

    result = run_module(retired_skill_packs, _arguments(root, published_tree))

    assert result["kept"] == [{"name": "old", "reason": "symlink"}], result
    assert (root / "old").is_symlink(), "the link must survive"
    assert (target / "SKILL.md").is_file(), "the link target must be untouched"


def test_a_manifest_owned_pack_is_left_to_the_repository_modules(
    tmp_path: Path, published_tree: str
) -> None:
    """A selected pack is not this module's to remove, even with old content."""
    root = tmp_path / "skills"
    _write_pack(root / "old")
    owned = {
        "files": {"SKILL.md": {"blob": "0" * 40, "mode": "100644"}},
        "owners": ["claude"],
        "selections": {"claude": {"source": "s", "version": "v", "commit": "c"}},
        "source": "s",
        "version": "v",
        "commit": "c",
    }
    (root / ".agent-skills-git.json").write_text(
        json.dumps({"version": 1, "packs": {"old": owned}}), encoding="utf-8"
    )

    result = run_module(retired_skill_packs, _arguments(root, published_tree))

    assert result["kept"] == [{"name": "old", "reason": "managed"}], result
    assert result["untracked"] == [], result
    assert (root / "old").is_dir(), "a managed pack must survive"


def test_untracked_packs_are_reported_and_left(
    tmp_path: Path, published_tree: str
) -> None:
    """Only directories that look like skills are reported."""
    root = tmp_path / "skills"
    _write_pack(root / "by-hand")
    _write_pack(root / ".hidden")
    (root / "not-a-skill").mkdir()

    result = run_module(retired_skill_packs, _arguments(root, published_tree))

    assert (result["changed"], result["untracked"]) == (False, ["by-hand"]), result
    assert (root / "by-hand").is_dir(), "reporting must not remove anything"


def test_check_mode_reports_the_removal_without_making_it(
    tmp_path: Path, published_tree: str
) -> None:
    """A dry run names what would go and writes nothing."""
    root = tmp_path / "skills"
    _write_pack(root / "old")

    result = run_module(
        retired_skill_packs, _arguments(root, published_tree, check_mode=True)
    )

    assert (result["changed"], result["removed"]) == (True, ["old"]), result
    assert (root / "old").is_dir(), "check mode must not remove the pack"


def test_an_absent_skills_root_is_not_created(
    tmp_path: Path, published_tree: str
) -> None:
    """Retiring from an agent that has no skills does nothing."""
    root = tmp_path / "skills"

    result = run_module(retired_skill_packs, _arguments(root, published_tree))

    assert (result["changed"], root.exists()) == (False, False), result


@pytest.mark.parametrize(
    ("name", "tree"),
    [("..", "0" * 40), ("a/b", "0" * 40), ("old", "HEAD"), ("old", "0" * 39)],
)
def test_unsafe_selections_are_rejected(tmp_path: Path, name: str, tree: str) -> None:
    """Names stay inside the root and trees are full object IDs."""
    assert_module_fails(
        retired_skill_packs,
        {"path": str(tmp_path), "retired": [{"name": name, "trees": [tree]}]},
        "Invalid",
    )
