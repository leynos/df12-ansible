"""Unit tests for Codex and Claude Code hook contracts."""

import json
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_hook,
    codex_cli_hook,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleExitJsonError,
    assert_module_fails,
    run_module,
    set_module_args,
)


@pytest.mark.parametrize(
    ("extra_args", "expected_hook", "check_feature_flag"),
    [
        (
            {
                "event": "PostToolUse",
                "matcher": "Bash",
                "command": "run-checks",
                "timeout": 60,
                "status_message": "Checking",
            },
            {
                "type": "command",
                "command": "run-checks",
                "timeout": 60,
                "async": False,
                "statusMessage": "Checking",
            },
            True,
        ),
        (
            {
                "event": "SessionStart",
                "command": "session-start",
                "timeout": 30,
                "async_hook": True,
            },
            {
                "type": "command",
                "command": "session-start",
                "timeout": 30,
                "async": True,
            },
            False,
        ),
    ],
)
def test_codex_cli_hook_writes_hook(
    tmp_path: Path,
    extra_args: dict,
    expected_hook: dict,
    check_feature_flag: bool,
) -> None:
    """Verify Codex CLI hook writes the hook, enables its feature, and is idempotent."""
    hooks_path = tmp_path / "hooks.json"
    config_path = tmp_path / "config.toml"
    full_args = {
        "agent_executable": "/bin/sh",
        "path": str(hooks_path),
        "config_path": str(config_path),
        **extra_args,
    }

    result = run_module(codex_cli_hook, full_args)

    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    assert result["hook"] == expected_hook, (
        f"expected result['hook'] to be {expected_hook!r}, got {result['hook']!r}"
    )
    event = extra_args["event"]
    rendered_hooks = json.loads(hooks_path.read_text())
    assert rendered_hooks["hooks"][event][0]["hooks"] == [result["hook"]], (
        f"expected {event} hooks to be {[result['hook']]!r}, "
        f"got {rendered_hooks['hooks'][event][0]['hooks']!r}"
    )
    if check_feature_flag:
        rendered_config = config_path.read_text()
        assert "[features]\nhooks = true" in rendered_config, (
            f"expected Codex hook feature flag in config, got {rendered_config!r}"
        )
    rerun_result = run_module(codex_cli_hook, full_args)
    assert rerun_result["changed"] is False, (
        f"expected idempotent rerun to report changed=False, "
        f"got {rerun_result['changed']!r}"
    )


def test_codex_cli_hook_check_mode_does_not_write(tmp_path: Path) -> None:
    """Verify Codex CLI hook check mode reports a change without writing files."""
    hooks_path = tmp_path / "hooks.json"
    config_path = tmp_path / "config.toml"

    set_module_args({
        "_ansible_check_mode": True,
        "agent_executable": "/bin/sh",
        "path": str(hooks_path),
        "config_path": str(config_path),
        "event": "PostToolUse",
        "command": "run-checks",
    })
    with pytest.raises(AnsibleExitJsonError) as exc:
        codex_cli_hook.main()

    result = exc.value.args[0]
    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    assert not hooks_path.exists(), f"expected check mode not to create {hooks_path}"
    assert not config_path.exists(), f"expected check mode not to create {config_path}"


def test_validate_agent_executable_rejects_missing_path(tmp_path: Path) -> None:
    """Verify subagent validation fails when the agent executable path is absent."""
    assert_module_fails(
        claude_code_hook,
        {
            "agent_executable": str(tmp_path / "missing"),
            "validate_agent_executable": True,
            "path": str(tmp_path / "settings.json"),
            "event": "Stop",
            "command": "run-checks",
        },
        "Executable not found",
    )
