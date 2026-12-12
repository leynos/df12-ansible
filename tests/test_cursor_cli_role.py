"""Regression tests for Cursor CLI role wiring."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CURSOR_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/cursor_cli/tasks/main.yml"
)


def test_cursor_cli_role_installs_official_agent_binary() -> None:
    """Verify that cursor cli role installs official agent binary."""
    content = CURSOR_TASKS.read_text()

    assert (
        "cursor_cli_install_url: https://cursor.com/install"
        in (
            REPO_ROOT
            / "ansible/ansible_collections/df12/workstation/roles/cursor_cli/defaults/main.yml"
        ).read_text()
    ), "Cursor CLI installation must default to the official Linux/WSL installer"
    assert "curl {{ cursor_cli_install_url | quote }}" in content, (
        "Cursor CLI installation must use the configured installer URL"
    )
    assert "--retry 3 --connect-timeout 10 -fsS | bash" in content, (
        "Cursor CLI installation must retain the official installer curl options"
    )
    assert "https://cursor.com/install" not in content, (
        "Cursor CLI role tasks must use the configurable installer URL rather "
        "than hard-coding the official URL"
    )
    assert all(
        fragment in content
        for fragment in (
            'creates: "{{ ansible_env.HOME }}/.local/bin/cursor-agent"',
            "set -o pipefail",
            "executable: /bin/bash",
        )
    ), "Required fragments must be present"


def test_cursor_cli_role_has_debug_task_for_install_output() -> None:
    """Verify that cursor cli role has debug task for install output."""
    content = CURSOR_TASKS.read_text()

    assert "Debug Cursor CLI install output" in content, (
        "Cursor CLI role must include a debug task for install output"
    )
    assert "cursor_cli_install_result" in content, (
        "Cursor CLI debug task must reference cursor_cli_install_result"
    )
