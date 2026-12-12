"""Test Markdown and skill agent configuration modules."""

from __future__ import annotations

import dataclasses
import types
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_command,
    claude_code_skill,
    codex_cli_skill,
    cursor_cli_skill,
    deepseek_tui_skill,
    factory_droid_droid,
    factory_droid_skill,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    _redact_module_result,
    assert_idempotent_then_absent,
    assert_module_fails,
    run_module,
)

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion


class MarkdownFileArguments(typ.TypedDict, total=False):
    """Optional module arguments used by Markdown file test cases."""

    body: str
    description: str
    allowed_tools: list[str]
    metadata: dict[str, str]
    model: str
    reasoning_effort: str
    tools: list[str]


class DirectorySkillArguments(typ.TypedDict, total=False):
    """Optional module arguments used by directory skill test cases."""

    description: str
    allowed_tools: list[str]
    disable_model_invocation: bool
    extra_files: dict[str, str]
    user_invocable: bool
    openai_yaml: dict[str, str | list[str]]
    metadata: dict[str, str]


@dataclasses.dataclass(frozen=True, slots=True)
class MarkdownFileModuleCase:
    """One markdown-file module create/idempotent/remove expectation."""

    module: types.ModuleType
    filename: str
    extra_args: MarkdownFileArguments
    expected_frontmatter: list[str]


@dataclasses.dataclass(frozen=True, slots=True)
class DirectorySkillModuleCase:
    """One directory-skill module create/idempotent/remove expectation."""

    module: types.ModuleType
    extra_args: DirectorySkillArguments
    primary_file: str
    extra_file: str
    expected_frontmatter: list[str] = dataclasses.field(default_factory=list)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            MarkdownFileModuleCase(
                module=claude_code_command,
                filename="command.md",
                extra_args={
                    "description": "Run the release checklist.",
                    "allowed_tools": ["Bash", "Read"],
                    "metadata": {"owner": "release"},
                },
                expected_frontmatter=[
                    'name: "Release checklist"',
                    'description: "Run the release checklist."',
                    "allowed-tools:",
                    '  - "Bash"',
                    'owner: "release"',
                ],
            ),
            id="claude-code-command",
        ),
        pytest.param(
            MarkdownFileModuleCase(
                module=factory_droid_droid,
                filename="reviewer.md",
                extra_args={
                    "body": "Review the change.",
                    "description": "Review code.",
                    "model": "gpt-5.4",
                    "reasoning_effort": "high",
                    "tools": ["Read", "Grep"],
                },
                expected_frontmatter=[
                    'name: "Release checklist"',
                    'description: "Review code."',
                    'model: "gpt-5.4"',
                    'reasoningEffort: "high"',
                    "tools:",
                ],
            ),
            id="factory-droid-droid",
        ),
    ],
)
def test_markdown_file_modules_create_idempotently_and_remove(
    tmp_path: Path,
    case: MarkdownFileModuleCase,
) -> None:
    """Verify markdown-file modules create a file, rerun idempotently, and remove it."""
    path = tmp_path / case.filename
    args = {
        "name": "Release checklist",
        "path": str(path),
        "body": case.extra_args.get("body", "Run it."),
        **case.extra_args,
    }

    result = run_module(case.module, args)

    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    assert result["path"] == str(path), (
        f"expected result['path'] to be {str(path)!r}, got {result['path']!r}"
    )
    rendered = path.read_text()
    for expected in case.expected_frontmatter:
        assert expected in rendered, (
            f"expected rendered file to contain {expected!r}, got {rendered!r}"
        )
    expected_suffix = case.extra_args.get("body", "Run it.") + "\n"
    assert rendered.endswith(expected_suffix), (
        f"expected rendered file to end with {expected_suffix!r}, "
        f"got tail {rendered[-len(expected_suffix) - 20 :]!r}"
    )

    assert_idempotent_then_absent(
        case.module,
        args,
        {"name": "Release checklist", "path": str(path), "state": "absent"},
    )
    assert not path.exists(), f"expected {path} to be removed"


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            DirectorySkillModuleCase(
                module=claude_code_skill,
                extra_args={
                    "description": "Run the release checklist.",
                    "allowed_tools": ["Bash"],
                    "disable_model_invocation": True,
                    "extra_files": {"references/release.md": "Release notes\n"},
                },
                primary_file="SKILL.md",
                extra_file="references/release.md",
                expected_frontmatter=[
                    "allowed-tools:",
                    '  - "Bash"',
                    "disable-model-invocation: true",
                ],
            ),
            id="claude-code-skill",
        ),
        pytest.param(
            DirectorySkillModuleCase(
                module=factory_droid_skill,
                extra_args={
                    "description": "Run the release checklist.",
                    "user_invocable": True,
                    "disable_model_invocation": False,
                    "extra_files": {"references/release.md": "Release notes\n"},
                },
                primary_file="SKILL.md",
                extra_file="references/release.md",
                expected_frontmatter=[
                    "user-invocable: true",
                    "disable-model-invocation: false",
                ],
            ),
            id="factory-droid-skill",
        ),
        pytest.param(
            DirectorySkillModuleCase(
                module=codex_cli_skill,
                extra_args={
                    "description": "Run the release checklist.",
                    "openai_yaml": {"tools": ["shell"], "approval": "never"},
                    "extra_files": {"references/release.md": "Release notes\n"},
                },
                primary_file="SKILL.md",
                extra_file="agents/openai.yaml",
            ),
            id="codex-cli-skill",
        ),
        pytest.param(
            DirectorySkillModuleCase(
                module=cursor_cli_skill,
                extra_args={
                    "description": "Run the release checklist.",
                    "metadata": {"owner": "release"},
                    "extra_files": {"references/release.md": "Release notes\n"},
                },
                primary_file="SKILL.md",
                extra_file="references/release.md",
            ),
            id="cursor-cli-skill",
        ),
        pytest.param(
            DirectorySkillModuleCase(
                module=deepseek_tui_skill,
                extra_args={
                    "description": "Run the release checklist.",
                    "metadata": {"owner": "release"},
                    "extra_files": {"references/release.md": "Release notes\n"},
                },
                primary_file="SKILL.md",
                extra_file="references/release.md",
            ),
            id="deepseek-tui-skill",
        ),
    ],
)
def test_directory_skill_modules_create_extra_files_and_remove(
    tmp_path: Path,
    case: DirectorySkillModuleCase,
    snapshot: SnapshotAssertion,
) -> None:
    """Verify directory skill modules write auxiliary files and remove them on absent."""
    directory = tmp_path / case.module.__name__.rsplit(".", maxsplit=1)[-1]
    args = {
        "name": "Release checklist",
        "path": str(directory),
        "body": "Run it.",
        **case.extra_args,
    }

    result = run_module(case.module, args)

    assert _redact_module_result(result, tmp_path) == snapshot, (
        "expected created directory skill result to match snapshot"
    )
    assert (directory / case.primary_file).exists(), (
        f"expected primary file {directory / case.primary_file} to exist"
    )
    assert (directory / case.extra_file).exists(), (
        f"expected extra file {directory / case.extra_file} to exist"
    )
    rendered = (directory / case.primary_file).read_text()
    for expected in case.expected_frontmatter:
        assert expected in rendered, (
            f"expected rendered {case.primary_file} to contain {expected!r}, "
            f"got {rendered!r}"
        )

    rerun_result = run_module(case.module, args)
    assert _redact_module_result(rerun_result, tmp_path) == snapshot, (
        "expected idempotent directory skill result to match snapshot"
    )
    absent_result = run_module(
        case.module,
        {"name": "Release checklist", "path": str(directory), "state": "absent"},
    )
    assert _redact_module_result(absent_result, tmp_path) == snapshot, (
        "expected removed directory skill result to match snapshot"
    )
    assert not directory.exists(), f"expected {directory} to be removed"


def test_codex_cli_skill_rejects_conflicting_openai_yaml_sources(
    tmp_path: Path,
) -> None:
    """Verify Codex CLI skill rejects conflicting ``openai.yaml`` sources."""
    assert_module_fails(
        codex_cli_skill,
        {
            "name": "Release checklist",
            "path": str(tmp_path / "skill"),
            "description": "Run it.",
            "openai_yaml": {"tools": ["shell"]},
            "openai_yaml_content": "tools: []\n",
        },
        "mutually exclusive",
    )


def test_markdown_modules_validate_required_present_fields(tmp_path: Path) -> None:
    """Verify markdown-file modules reject state=present without required fields."""
    assert_module_fails(
        claude_code_command,
        {"name": "Release checklist", "path": str(tmp_path / "command.md")},
        "description is required",
    )
    assert_module_fails(
        factory_droid_droid,
        {"name": "Reviewer", "path": str(tmp_path / "reviewer.md"), "body": ""},
        "body must be non-empty",
    )
