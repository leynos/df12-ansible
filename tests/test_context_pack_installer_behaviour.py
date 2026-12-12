"""Exercise the context_pack installer guard through the production Ansible tasks."""

from __future__ import annotations

import typing as typ

import yaml
from conftest import AGENT_TOOLS_TASKS
from role_harness import RoleHarness, RoleHarnessConfig
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

if typ.TYPE_CHECKING:
    from pathlib import Path

ROLE = "dev_env_rocky_tests.role_harness.context_pack_installer"
INSTALLER_SCRIPT = """#!/usr/bin/env bash
printf 'called\\n' >> "$HOME/.local/tmp/context_pack_calls"
mkdir -p "$HOME/.local/bin"
printf '#!/usr/bin/env bash\\n' > "$HOME/.local/bin/mcp-context-pack"
chmod +x "$HOME/.local/bin/mcp-context-pack"
"""


def _installer_harness(tmp_path: Path) -> tuple[RoleHarness, Path]:
    """Mount the two production tasks in a temporary collection role."""
    collections = tmp_path / "collections"
    task_dir = (
        collections
        / "ansible_collections/dev_env_rocky_tests/role_harness/roles"
        / "context_pack_installer/tasks"
    )
    task_dir.mkdir(parents=True)
    source_tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    selected_tasks = [
        find_yaml_task(source_tasks, name)
        for name in (
            "Install context_pack tool",
            "Report context_pack installation result",
        )
    ]
    selected_tasks[1]["register"] = "context_pack_test_diagnostic"
    selected_tasks.append({
        "name": "Require the reported context_pack executable path",
        "ansible.builtin.assert": {
            "that": [
                "(ansible_env.HOME ~ '/.local/bin/mcp-context-pack') in context_pack_test_diagnostic.msg"
            ]
        },
    })
    (task_dir / "main.yml").write_text(yaml.safe_dump(selected_tasks), encoding="utf-8")
    runner_root = tmp_path / "runner"
    home = runner_root / "home"
    installer = home / ".local/tmp/context_pack_install.sh"
    installer.parent.mkdir(parents=True)
    installer.write_text(INSTALLER_SCRIPT, encoding="utf-8")
    harness = RoleHarness(
        runner_root,
        ROLE,
        config=RoleHarnessConfig(repo_root=tmp_path, collections_path=collections),
    )
    return harness, home


def _role_vars(home: Path) -> dict[str, object]:
    """Enable installation with a successful synthetic download result."""
    return {
        "ansible_env": {"HOME": str(home)},
        "agent_tools_run_runtime_config": True,
        "agent_tools_install_context_pack": True,
        "agent_tools_context_pack_installer_download": {"failed": False},
    }


def test_existing_context_pack_binary_skips_installer(tmp_path: Path) -> None:
    """An installed executable prevents an installer failure and any change."""
    harness, home = _installer_harness(tmp_path)
    binary = home / ".local/bin/mcp-context-pack"
    binary.parent.mkdir(parents=True)
    binary.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    binary.chmod(0o755)
    calls = home / ".local/tmp/context_pack_calls"
    installer = home / ".local/tmp/context_pack_install.sh"
    installer.write_text(
        "#!/usr/bin/env bash\nprintf 'called\\n' >> \"$HOME/.local/tmp/context_pack_calls\"\nexit 23\n",
        encoding="utf-8",
    )

    result = harness.converge(_role_vars(home))

    assert result.is_successful(), result
    assert result.changed_count == 0, "an existing binary must skip installation"
    assert binary.is_file(), "the existing context_pack executable must remain"
    assert not calls.exists(), "the installer must not run when the binary exists"


def test_missing_context_pack_binary_installs_once(tmp_path: Path) -> None:
    """A missing executable installs once and a second converge is unchanged."""
    harness, home = _installer_harness(tmp_path)
    binary = home / ".local/bin/mcp-context-pack"
    calls = home / ".local/tmp/context_pack_calls"

    first_result = harness.converge(_role_vars(home))

    assert first_result.is_successful(), first_result
    assert first_result.changed_count == 1, (
        "the first installation must report one change"
    )
    assert binary.is_file(), "the installer must create the context_pack executable"
    assert binary.stat().st_mode & 0o111, "the installed binary must be executable"
    assert calls.read_text(encoding="utf-8") == "called\n", (
        "the first converge must invoke the installer exactly once"
    )

    second_result = harness.converge(_role_vars(home))

    assert second_result.is_successful(), second_result
    assert second_result.changed_count == 0, "the second converge must be unchanged"
    assert calls.read_text(encoding="utf-8") == "called\n", (
        "the second converge must not invoke the installer again"
    )
