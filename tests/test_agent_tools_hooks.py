"""Regression tests for agent_tools post-turn quality hook contracts.

Verifies that the post-turn-quality-stop-hook is delivered exclusively
as a uv-managed console script, is never copied from the agent helper
scripts tree, is registered only as a Stop hook (never SessionStart) for
Claude Code, Codex CLI, and Factory Droid, and that DeepSeek-TUI and
Cursor are not wired to the hook.
"""

import typing as typ
from pathlib import Path

from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
# The site wrappers stayed under ansible/roles; the public roles moved into the
# df12.workstation collection. A hook copy in either tree breaks the contract.
ROLES_ROOTS = (
    REPO_ROOT / "ansible/roles",
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles",
)
DEEPSEEK_TUI_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/defaults/main.yml"
)
DEEPSEEK_TUI_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/tasks/main.yml"
)
_HOOK_MODULE_NAMES = (
    "df12.agent_configs.claude_code_hook",
    "df12.agent_configs.codex_cli_hook",
    "df12.agent_configs.factory_droid_hook",
)


def _agent_tools_hook_tasks(tasks: list[dict[str, object]]) -> list[dict[str, object]]:
    """Return agent_tools tasks that configure hook modules."""
    return [
        task
        for task in tasks
        if any(module_name in task for module_name in _HOOK_MODULE_NAMES)
    ]


def _hook_module_args(task: dict[str, object]) -> list[dict[str, object]]:
    """Return hook module argument mappings from one Ansible task."""
    return [
        typ.cast("dict[str, object]", task[module_name])
        for module_name in _HOOK_MODULE_NAMES
        if module_name in task
    ]


def test_post_turn_quality_hook_is_not_copied_from_agent_helper_scripts() -> None:
    """Verify agent_tools does not install the hook as a copied Python script."""
    content = AGENT_TOOLS_TASKS.read_text(encoding="utf-8")
    assert all(
        fragment not in content
        for fragment in (
            "agent_helper }}/hooks/post-turn-quality-stop-hook.py",
            "hooks/post-turn-quality-stop-hook.py",
            ".claude/hooks/post-turn-quality-stop-hook.py",
            ".codex/hooks/post-turn-quality-stop-hook.py",
            "install-hook-cmd",
        )
    ), "Forbidden fragments must be absent"


def test_no_role_copies_post_turn_quality_hook_into_agent_hook_dirs() -> None:
    """Verify roles do not copy the post-turn hook into Claude or Codex dirs."""
    copied_hook_destinations: list[str] = []

    for tasks_path in (
        p for root in ROLES_ROOTS for p in root.glob("*/tasks/**/*.yml")
    ):
        content = tasks_path.read_text(encoding="utf-8")
        has_post_turn_hook_script = "post-turn-quality-stop-hook.py" in content
        targets_agent_hook_dir = any(
            hook_dir in content for hook_dir in (".claude/hooks", ".codex/hooks")
        )
        if has_post_turn_hook_script and targets_agent_hook_dir:
            copied_hook_destinations.append(str(tasks_path.relative_to(REPO_ROOT)))

    assert not copied_hook_destinations, (
        "roles must not copy post-turn-quality-stop-hook.py into ~/.claude/hooks "
        f"or ~/.codex/hooks: {copied_hook_destinations}"
    )


def test_post_turn_quality_hook_registrations_use_console_script() -> None:
    """Verify agent hook registrations invoke the uv-managed console script."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    expected_command = "post-turn-quality-stop-hook"

    claude_task = find_yaml_task(tasks, "Configure Claude Code Stop hook")
    claude_module = typ.cast(
        "dict[str, object]", claude_task["df12.agent_configs.claude_code_hook"]
    )
    assert claude_module["event"] == "Stop", (
        f"Claude Stop hook must use event='Stop', got {claude_module['event']!r}"
    )
    assert claude_module["command"] == expected_command, (
        "Claude Stop hook must invoke the post-turn quality command, got "
        f"{claude_module['command']!r}"
    )

    codex_task = find_yaml_task(tasks, "Configure Codex Stop hook")
    codex_module = typ.cast(
        "dict[str, object]", codex_task["df12.agent_configs.codex_cli_hook"]
    )
    assert codex_module["event"] == "Stop", (
        f"Codex Stop hook must use event='Stop', got {codex_module['event']!r}"
    )
    assert codex_module["command"] == expected_command, (
        "Codex Stop hook must invoke the post-turn quality command, got "
        f"{codex_module['command']!r}"
    )
    assert codex_module["status_message"] == "Running post-turn quality gate", (
        "Codex Stop hook must announce the quality gate, got "
        f"{codex_module['status_message']!r}"
    )

    droid_task = find_yaml_task(tasks, "Configure Factory Droid hooks")
    droid_module = typ.cast(
        "dict[str, object]", droid_task["df12.agent_configs.factory_droid_hook"]
    )
    assert droid_module["event"] == "Stop", (
        f"Factory Droid hook must use event='Stop', got {droid_module['event']!r}"
    )
    assert droid_module["command"] == expected_command, (
        "Factory Droid Stop hook must invoke the post-turn quality command, got "
        f"{droid_module['command']!r}"
    )


def test_post_turn_quality_hook_is_not_registered_for_session_start() -> None:
    """Verify the post-turn quality hook remains a Stop hook only."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)

    for task in _agent_tools_hook_tasks(tasks):
        task_name = typ.cast("str", task["name"])
        for module_args in _hook_module_args(task):
            if module_args.get("command") == "post-turn-quality-stop-hook":
                assert module_args.get("event") != "SessionStart", (
                    f"{task_name} must not register post-turn QC as SessionStart"
                )


def test_post_turn_quality_hook_has_no_session_start_wiring_for_any_agent() -> None:
    """Verify no supported agent runs post-turn QC on session start."""
    agent_tools_content = AGENT_TOOLS_TASKS.read_text(encoding="utf-8")
    deepseek_defaults = load_yaml_mapping(DEEPSEEK_TUI_DEFAULTS)
    deepseek_tasks_content = DEEPSEEK_TUI_TASKS.read_text(encoding="utf-8")

    assert "post-turn-quality-stop-hook.py" not in agent_tools_content, (
        "agent_tools must not keep legacy Python-script session-start wiring "
        "for the post-turn QC hook"
    )

    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    hook_tasks = _agent_tools_hook_tasks(tasks)
    assert hook_tasks, "agent_tools must still register Stop hooks"

    for task in hook_tasks:
        task_name = typ.cast("str", task["name"])
        for module_args in _hook_module_args(task):
            if module_args.get("command") == "post-turn-quality-stop-hook":
                assert module_args.get("event") != "SessionStart", (
                    f"{task_name} must not register post-turn QC as SessionStart"
                )
                assert not str(module_args.get("command", "")).endswith(".py"), (
                    f"{task_name} must not register the legacy copied Python hook"
                )

    assert "df12.agent_configs.cursor_cli_hook:" not in agent_tools_content.lower(), (
        "Cursor must not have post-turn QC session-start hook registration"
    )
    deepseek_tui_hooks = typ.cast(
        "list[object]", deepseek_defaults["deepseek_tui_hooks"]
    )
    assert all(
        "post-turn-quality-stop-hook" not in str(hook) for hook in deepseek_tui_hooks
    ), "DeepSeek-TUI defaults must not register the post-turn QC hook by default"
    assert "post-turn-quality-stop-hook" not in deepseek_tasks_content, (
        "DeepSeek-TUI role tasks must not hard-code post-turn QC hook wiring"
    )
