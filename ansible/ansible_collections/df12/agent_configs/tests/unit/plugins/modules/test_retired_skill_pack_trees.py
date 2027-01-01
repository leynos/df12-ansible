"""Compare pack fingerprints with Git, and hold removal to the publication lock."""

from __future__ import annotations

import dataclasses
import os
import subprocess
import tempfile
import threading
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_inventory,
    skill_pack_publish,
    skill_retirement,
)
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import pytest

# Short names over a tiny alphabet, so that files and directories often share
# prefixes: Git sorts "a.b" before the directory "a" but after the file "a".
# The words the fingerprint's own records use are names a pack may well hold.
_NAMES = st.one_of(
    st.text(alphabet="a.-b_é", min_size=1, max_size=3).filter(
        lambda name: name not in {".", ".."}
    ),
    st.sampled_from(["blob", "mode", "tree", "directory"]),
)
_LEAVES = st.one_of(
    st.tuples(
        st.sampled_from(["100644", "100755", "120000"]),
        st.text(alphabet="xy\n", min_size=1, max_size=4),
    ),
    # Links that may resolve to a directory: itself, its parent or a neighbour.
    st.tuples(st.just("120000"), st.one_of(st.sampled_from([".", ".."]), _NAMES)),
)
_TREES = st.recursive(
    st.dictionaries(_NAMES, _LEAVES, min_size=1, max_size=4),
    lambda children: st.dictionaries(
        _NAMES, st.one_of(_LEAVES, children), min_size=1, max_size=4
    ),
    max_leaves=10,
)


def _write(directory: Path, tree: dict) -> None:
    """Materialize one generated tree."""
    directory.mkdir()
    for name, node in tree.items():
        path = directory / name
        if isinstance(node, dict):
            _write(path, node)
            continue
        mode, content = node
        if mode == "120000":
            path.symlink_to(content)
            continue
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755 if mode == "100755" else 0o644)


def test_an_entry_named_blob_is_an_ordinary_file(tmp_path: Path) -> None:
    """A directory holding ``blob`` is still a directory."""
    pack = tmp_path / "pack"
    _write(pack, {"scripts": {"blob": ("100644", "x")}})

    assert skill_pack_inventory.pack_tree_id(pack) is not None, "must fingerprint"


def _assert_agrees_with_git(tree: dict) -> None:
    """Materialize a tree and compare its fingerprint with ``git write-tree``."""
    env = os.environ | {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    with tempfile.TemporaryDirectory() as scratch:
        pack = Path(scratch) / "pack"
        _write(pack, tree)
        base = ["git", f"--git-dir={scratch}/repo", f"--work-tree={pack}"]
        for command in (["init", "--quiet"], ["add", "--all", "--force"]):
            subprocess.run([*base, *command], check=True, env=env)
        written = subprocess.run(
            [*base, "write-tree"], check=True, env=env, capture_output=True, text=True
        ).stdout.strip()

        assert skill_pack_inventory.pack_tree_id(pack) == written, tree


@settings(max_examples=40, deadline=None)
@given(tree=_TREES)
def test_the_fingerprint_is_the_tree_git_writes(tree: dict) -> None:
    """Ordering, nesting, links and modes all agree with ``git write-tree``."""
    _assert_agrees_with_git(tree)


def test_a_link_to_a_directory_is_recorded_as_a_link() -> None:
    """Git records the link itself, never what lies behind it."""
    _assert_agrees_with_git({
        "references": {"options.md": ("100644", "x")},
        "alias": ("120000", "references"),
    })


@dataclasses.dataclass(slots=True)
class _Module:
    """The part of an Ansible module that retirement needs."""

    check_mode: bool = False


def test_removal_waits_for_the_publication_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A publisher holding the root's lock cannot have a pack removed under it."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = (tmp_path / "skills").resolve()
    (root / "old").mkdir(parents=True)
    (root / "old/SKILL.md").write_text("old\n", encoding="utf-8")
    tree = skill_pack_inventory.pack_tree_id(root / "old")
    assert tree is not None, "the fixture pack must be fingerprintable"
    results: list[dict] = []
    worker = threading.Thread(
        target=lambda: results.append(
            skill_retirement.retire_skill_packs(
                _Module(), str(root), [{"name": "old", "trees": [tree]}]
            )
        )
    )

    with skill_pack_publish.destination_lock(_Module(), root):
        worker.start()
        worker.join(timeout=1)
        assert worker.is_alive(), "retirement must wait for the publisher"
        assert (root / "old").is_dir(), "nothing may move while the lock is held"

    worker.join(timeout=30)
    assert [result["removed"] for result in results] == [["old"]], results
