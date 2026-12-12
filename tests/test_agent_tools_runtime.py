"""Regression tests for MCP servers, runtime hooks, and other live-configuration tasks.

Most of the coverage this module previously carried has moved into the
provider-specific suites it was split from (``test_agent_tools_mcp.py``,
``test_agent_tools_skills.py``, ``test_agent_tools_droid.py``, and
``test_agent_tools_codex.py``); those tests were exact or subsumed
duplicates of tests defined here and have been removed from this module.
This module now keeps only the one assertion with no home elsewhere: the
Claude Code Stop hook's ``scope`` requirement is not covered by
``test_agent_tools_hooks.py``'s
``test_post_turn_quality_hook_registrations_use_console_script``, which
checks the hook's ``event`` and ``command`` but not its ``scope``.
"""

import typing as typ

from conftest import AGENT_TOOLS_TASKS
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks


def test_claude_stop_hook_is_managed_through_collection_module() -> None:
    """The Claude Stop hook is now provisioned via the claude_code_hook module."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure Claude Code Stop hook")
    module_args = typ.cast(
        "dict[str, object]", task["df12.agent_configs.claude_code_hook"]
    )

    assert module_args["event"] == "Stop", (
        "Claude Stop hook must target the Stop lifecycle event"
    )
    assert module_args["command"] == "post-turn-quality-stop-hook", (
        "Claude Stop hook must invoke the uv-managed post-turn-quality-stop-hook "
        "console command rather than a copied script"
    )
    assert module_args["scope"] == "user", (
        "Claude Stop hook must live in the user-scope settings file"
    )
