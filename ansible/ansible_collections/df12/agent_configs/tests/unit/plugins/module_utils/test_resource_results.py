"""Tests for neutral result helpers shared by slug-addressed resources."""

from __future__ import annotations

from unittest import mock

from ansible_collections.df12.agent_configs.plugins.module_utils.resource_results import (
    addressed_resource_fields,
    report_markdown_result,
)


def test_addressed_resource_fields_returns_the_common_address() -> None:
    """The shared address contains scope, effective slug, and resource name."""
    module = mock.Mock()
    module.params = {"scope": "project", "name": "Review Bot"}

    fields = addressed_resource_fields(module, slug="review-bot")

    assert fields == {
        "scope": "project",
        "slug": "review-bot",
        "name": "Review Bot",
    }, "all addressed resources must report the same fields"


def test_report_markdown_result_emits_the_single_file_payload() -> None:
    """Single-file Markdown resources use the neutral result boundary."""
    module = mock.Mock()
    module.params = {"scope": "user", "name": "Command"}

    report_markdown_result(
        module,
        path="/home/agent/.claude/commands/command.md",
        changed=True,
        slug="command",
    )

    module.exit_json.assert_called_once_with(
        changed=True,
        path="/home/agent/.claude/commands/command.md",
        scope="user",
        slug="command",
        name="Command",
    )
