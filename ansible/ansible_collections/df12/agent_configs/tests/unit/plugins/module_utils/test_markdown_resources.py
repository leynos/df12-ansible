"""Tests for Markdown rendering and directory-resource helpers.

Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_markdown_resources.py
"""

from __future__ import annotations

from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
    assert_equal,
    assert_is,
)


def test_render_markdown_normalizes_body_and_frontmatter() -> None:
    """render_markdown should normalize frontmatter and body line endings."""
    rendered = common.render_markdown(
        {"name": "Release", "enabled": True, "tools": ["Bash", "Read"]},
        "Body\r\n",
    )

    assert_equal(
        rendered,
        '---\nname: "Release"\nenabled: true\ntools:\n  - "Bash"\n  - "Read"\n---\n\nBody\n',
        "common.render_markdown should normalize frontmatter and body",
    )


def test_manage_directory_markdown_resource_handles_extra_files_and_absent(
    tmp_path: Path,
) -> None:
    """manage_directory_markdown_resource should manage primary and extra files."""
    module = FakeModule()
    directory = tmp_path / "skill"

    changes = common.manage_directory_markdown_resource(
        module,
        str(directory),
        primary_filename="SKILL.md",
        frontmatter={"name": "Skill"},
        body="Use this skill.",
        state="present",
        extra_files={"references/detail.md": "Details\n"},
    )

    assert_is(
        changes.changed, True, "manage_directory_markdown_resource should report writes"
    )
    assert_equal(
        (directory / "SKILL.md").read_text(),
        '---\nname: "Skill"\n---\n\nUse this skill.\n',
        "manage_directory_markdown_resource should write primary file",
    )
    assert_equal(
        (directory / "references/detail.md").read_text(),
        "Details\n",
        "manage_directory_markdown_resource should write extra file",
    )

    changes = common.manage_directory_markdown_resource(
        module,
        str(directory),
        primary_filename="SKILL.md",
        frontmatter={"name": "Skill"},
        body="Use this skill.",
        state="present",
    )

    assert_is(
        changes.changed,
        False,
        "manage_directory_markdown_resource should be idempotent",
    )

    changes = common.manage_directory_markdown_resource(
        module,
        str(directory),
        primary_filename="SKILL.md",
        frontmatter={},
        body="",
        state="absent",
    )

    assert_is(
        changes.changed,
        True,
        "manage_directory_markdown_resource should remove directory",
    )
    assert not directory.exists(), (
        "manage_directory_markdown_resource should delete directory"
    )


def test_check_mode_directory_resource_reports_without_writing(tmp_path: Path) -> None:
    """Directory resource check mode should report changes without writing."""
    directory = tmp_path / "skill"

    changes = common.manage_directory_markdown_resource(
        FakeModule(check_mode=True),
        str(directory),
        primary_filename="SKILL.md",
        frontmatter={"name": "Skill"},
        body="Use this skill.",
        state="present",
    )

    assert_is(
        changes.changed,
        True,
        "manage_directory_markdown_resource check mode should report change",
    )
    assert not directory.exists(), (
        "manage_directory_markdown_resource check mode should not write"
    )
