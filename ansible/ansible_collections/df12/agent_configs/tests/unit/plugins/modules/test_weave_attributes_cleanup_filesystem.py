"""Filesystem contract tests for the one-pass Weave legacy cleanup.

These tests cover metadata, symbolic links and the error paths. They share
the vectors and sample content with the reporting tests, but assert the
chosen filesystem behaviour directly rather than through planner output.
"""

from __future__ import annotations

import stat
import typing as typ
from pathlib import Path

from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.plugins.modules import (
    weave_attributes_cleanup,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.weave_cleanup_test_support import (
    MIXED_AFTER_BYTES,
    MIXED_BYTES,
    cleanup_args,
    seed_attributes,
)

if typ.TYPE_CHECKING:
    import pytest


def test_mode_and_ownership_semantics_are_preserved(tmp_path: Path) -> None:
    """A rewrite keeps the target's permission bits."""
    path = seed_attributes(tmp_path / "attributes")
    path.chmod(0o640)

    run_module(weave_attributes_cleanup, cleanup_args(path))

    assert stat.S_IMODE(path.stat().st_mode) == 0o640, (
        "the rewrite must preserve the file's mode"
    )


def test_symlink_target_is_rewritten_and_the_link_survives(tmp_path: Path) -> None:
    """The link stays a link; its target is replaced with its mode intact."""
    target = seed_attributes(tmp_path / "dotfiles" / "attributes")
    target.chmod(0o600)
    link = tmp_path / "linked-attributes"
    link.symlink_to(target)

    run_module(weave_attributes_cleanup, cleanup_args(link))

    assert link.is_symlink(), "the attributes symlink must be preserved"
    assert link.readlink() == target, "the link must keep its target"
    assert target.read_bytes() == MIXED_AFTER_BYTES, (
        "the link target must receive the cleaned content"
    )
    assert stat.S_IMODE(target.stat().st_mode) == 0o600, (
        "the target's mode must survive the rewrite"
    )


def test_parent_component_after_a_symlink_addresses_the_link_target(
    tmp_path: Path,
) -> None:
    """A ``..`` after a link resolves against the link's target, not its parent.

    Collapsing ``..`` lexically would address ``<tmp>/attributes``, which is a
    different file, so the target's obsolete lines would survive.
    """
    target = seed_attributes(tmp_path / "dotfiles" / "attributes")
    child = tmp_path / "dotfiles" / "child"
    child.mkdir()
    link = tmp_path / "linked-attributes"
    link.symlink_to(child)
    addressed = link / ".." / "attributes"
    collapsed = tmp_path / "attributes"

    run_module(weave_attributes_cleanup, cleanup_args(addressed))

    assert target.read_bytes() == MIXED_AFTER_BYTES, (
        f"the link target must be cleaned: {target.read_bytes()!r}"
    )
    assert not collapsed.exists(), (
        f"the lexically collapsed path {collapsed} must not be created"
    )
    assert addressed.resolve() == target, (
        "the case must distinguish lexical collapsing from real resolution"
    )


def test_symlink_retargeted_during_the_run_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link retargeted after the read is refused, not written."""
    first = seed_attributes(tmp_path / "first" / "attributes")
    second = seed_attributes(tmp_path / "second" / "attributes")
    link = tmp_path / "linked-attributes"
    link.symlink_to(first)
    original_read = Path.read_bytes

    def read_then_retarget(self: Path) -> bytes:
        """Read the target, then point the link at another file."""
        content = original_read(self)
        if self == first.resolve():
            link.unlink()
            link.symlink_to(second)
        return content

    monkeypatch.setattr(Path, "read_bytes", read_then_retarget)

    assert_module_fails(
        weave_attributes_cleanup,
        cleanup_args(link),
        "now resolves to",
    )
    assert second.read_bytes() == MIXED_BYTES, (
        "the retargeted file must not receive the cleaned content"
    )
    assert link.readlink() == second, "the retargeted link must be left alone"


def test_symlink_retargeted_during_the_replacement_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link retargeted while the file is replaced fails after the rewrite."""
    first = seed_attributes(tmp_path / "first" / "attributes")
    second = seed_attributes(tmp_path / "second" / "attributes")
    link = tmp_path / "linked-attributes"
    link.symlink_to(first)
    original_move = basic.AnsibleModule.atomic_move

    def move_then_retarget(self: basic.AnsibleModule, src: str, dest: str) -> None:
        """Replace the file, then point the link at another target."""
        original_move(self, src, dest)
        link.unlink()
        link.symlink_to(second)

    monkeypatch.setattr(basic.AnsibleModule, "atomic_move", move_then_retarget)

    assert_module_fails(
        weave_attributes_cleanup,
        cleanup_args(link),
        "now resolves to",
    )
    assert first.read_bytes() == MIXED_AFTER_BYTES, (
        "the file that was replaced must hold the cleaned content"
    )
    assert second.read_bytes() == MIXED_BYTES, (
        "the newly named file must not be reported as cleaned"
    )


def test_read_failure_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A read error names the file and the failed action."""
    path = seed_attributes(tmp_path / "attributes")

    def deny_read(self: Path) -> bytes:
        """Raise a permission failure for read error coverage."""
        message = "permission denied"
        raise PermissionError(message)

    monkeypatch.setattr(Path, "read_bytes", deny_read)

    assert_module_fails(
        weave_attributes_cleanup,
        cleanup_args(path),
        "Failed to read the global Git attributes file",
    )


def test_rewrite_failure_is_reported_and_staging_is_cleaned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rewrite error is reported and leaves no staging file behind."""
    path = seed_attributes(tmp_path / "attributes")

    def deny_move(self: basic.AnsibleModule, src: str, dest: str) -> None:
        """Raise a write failure for rewrite error coverage."""
        message = "disk full"
        raise OSError(message)

    monkeypatch.setattr(basic.AnsibleModule, "atomic_move", deny_move)

    assert_module_fails(
        weave_attributes_cleanup,
        cleanup_args(path),
        "Failed to rewrite the global Git attributes file",
    )
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["attributes"], (
        "the staged temporary file must be removed after a failed rewrite"
    )
    assert path.read_bytes() == MIXED_BYTES, (
        "a failed rewrite must leave the original content intact"
    )
