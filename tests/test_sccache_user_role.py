"""Regression tests for the sccache user role task definitions."""

import json
import tomllib
import typing as typ
from pathlib import Path

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from ansible_test_utils import extract_task
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
SCCACHE_USER_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/sccache_user/tasks/main.yml"
)
SCCACHE_USER_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/sccache_user/defaults/main.yml"
)
EXPECTED_ENV = {
    "RUSTC_WRAPPER": "{{ ansible_env.HOME }}/.local/bin/notdeadyet",
    "RUSTC_HEARTBEAT_SECS": "45",
    "SCCACHE_DIR": "{{ ansible_env.HOME }}/.cache/sccache",
    "SCCACHE_CACHE_SIZE": "120G",
}
EXPECTED_CLAUDE_EXTRA_ENV = {
    "PATH": "{{ ansible_env.HOME }}/.cargo/bin:{{ ansible_env.HOME }}/.local/bin:{{ ansible_env.HOME }}/.bun/bin:/usr/local/bin:/usr/bin:/usr/sbin",
}


def test_sccache_user_role_uses_structured_config_modules() -> None:
    """Verify that sccache user role uses structured config modules."""
    content = SCCACHE_USER_TASKS.read_text()
    codex_task = extract_task(content, "Configure sccache environment in Codex config")
    claude_task = extract_task(
        content, "Configure sccache environment in Claude settings"
    )

    assert "ansible.builtin.blockinfile" not in content, (
        "sccache_user must manage Codex and Claude settings with structured "
        "file modules instead of fragile text blocks"
    )
    assert "df12.agent_configs.codex_cli_env" in codex_task, (
        "sccache_user must manage Codex's environment through codex_cli_env"
    )
    assert "df12.agent_configs.json_file" in claude_task, (
        "sccache_user must manage Claude settings.json through the json_file module"
    )
    assert "{{ ansible_env.HOME }}/.codex/config.toml" in codex_task, (
        "sccache_user must write Codex environment settings to config.toml"
    )
    assert "{{ ansible_env.HOME }}/.claude/settings.json" in claude_task, (
        "sccache_user must write Claude environment settings to settings.json"
    )


def test_sccache_user_role_creates_local_bin_before_copying_helper() -> None:
    """Verify that sccache user role creates local bin before copying helper."""
    tasks = load_yaml_tasks(SCCACHE_USER_TASKS)
    ensure_task = find_yaml_task(tasks, "Ensure local bin directory exists")
    copy_task = find_yaml_task(tasks, "Copy notdeadyet script to ~/.local/bin")
    ensure_file = ensure_task.get("ansible.builtin.file")
    copy_file = copy_task.get("ansible.builtin.copy")

    assert tasks.index(ensure_task) < tasks.index(copy_task), (
        "sccache_user must create ~/.local/bin before copying helper scripts"
    )
    assert isinstance(ensure_file, dict), (
        "sccache_user must create ~/.local/bin with the file module"
    )
    assert isinstance(copy_file, dict), (
        "sccache_user must copy notdeadyet with the copy module"
    )
    assert ensure_file.get("path") == "{{ ansible_env.HOME }}/.local/bin", (
        "sccache_user must create the same local bin directory it copies into"
    )
    assert ensure_file.get("state") == "directory", (
        "sccache_user must create ~/.local/bin as a directory"
    )
    assert ensure_file.get("mode") == "0755", (
        "sccache_user must give ~/.local/bin executable directory permissions"
    )
    assert copy_file.get("dest") == "{{ ansible_env.HOME }}/.local/bin/notdeadyet", (
        "sccache_user must copy notdeadyet into the ensured local bin directory"
    )


def test_sccache_user_role_writes_expected_environment_structure() -> None:
    """Verify that sccache user role writes expected environment structure."""
    content = SCCACHE_USER_TASKS.read_text()
    defaults = SCCACHE_USER_DEFAULTS.read_text()
    codex_task = extract_task(content, "Configure sccache environment in Codex config")
    claude_task = extract_task(
        content, "Configure sccache environment in Claude settings"
    )
    codex_toml = "[shell_environment_policy.set]\n" + "\n".join(
        f'{key} = "{value}"' for key, value in EXPECTED_ENV.items()
    )
    expected_claude_env = EXPECTED_ENV | EXPECTED_CLAUDE_EXTRA_ENV
    claude_json = json.dumps({"env": expected_claude_env})

    codex_policy = tomllib.loads(codex_toml)["shell_environment_policy"]
    assert codex_policy["set"] == EXPECTED_ENV, (
        "expected sccache_user Codex values to form a valid TOML table"
    )
    assert json.loads(claude_json)["env"] == expected_claude_env, (
        "expected sccache_user Claude values to form a valid JSON env object"
    )
    assert "sccache_user_env_vars" in codex_task, (
        "expected Codex task to use the shared sccache_user_env_vars role default"
    )
    assert (
        'loop: "{{ sccache_user_env_vars + sccache_user_claude_extra_env_vars }}"'
        in claude_task
    ), "expected Claude task to use shared sccache env plus Claude-only extras"
    for key, value in EXPECTED_ENV.items():
        expected_key = f"- key: {key}"
        expected_value = f'value: "{value}"'
        assert expected_key in defaults, (
            f"expected sccache_user_env_vars default to include {expected_key!r}"
        )
        assert expected_value in defaults, (
            f"expected sccache_user_env_vars default to include {expected_value!r}"
        )
    for key, value in EXPECTED_CLAUDE_EXTRA_ENV.items():
        expected_key = f"- key: {key}"
        expected_value = f'value: "{value}"'
        assert expected_key in defaults, (
            "expected sccache_user_claude_extra_env_vars default to include "
            f"{expected_key!r}"
        )
        assert expected_value in defaults, (
            "expected sccache_user_claude_extra_env_vars default to include "
            f"{expected_value!r}"
        )


def test_sccache_user_role_removes_obsolete_claude_toml_config() -> None:
    """Verify that sccache user role removes obsolete claude toml config."""
    content = SCCACHE_USER_TASKS.read_text()
    task = extract_task(content, "Remove obsolete Claude TOML config")

    assert "{{ ansible_env.HOME }}/.claude/config.toml" in task, (
        "sccache_user must clean up the obsolete invalid Claude TOML config"
    )
    assert "state: absent" in task, (
        "sccache_user must remove the obsolete Claude config.toml"
    )


def test_sccache_user_role_yields_the_wrapper_to_compile_admission() -> None:
    """While admission is enabled, only the handover role writes RUSTC_WRAPPER."""
    tasks = load_yaml_tasks(SCCACHE_USER_TASKS)
    guard = "item.key != 'RUSTC_WRAPPER' or sccache_user_manages_rustc_wrapper | bool"
    name = "Configure sccache environment in Claude settings"
    assert find_yaml_task(tasks, name).get("when") == guard, (
        f"{name} must skip RUSTC_WRAPPER while admission owns it"
    )
    assert (
        yaml.safe_load(SCCACHE_USER_DEFAULTS.read_text())[
            "sccache_user_manages_rustc_wrapper"
        ]
        is True
    ), "the role owns the wrapper by default; the site yields it explicitly"


@pytest.mark.parametrize("owned", [True, False], ids=("role-owns", "handed-over"))
def test_codex_gets_rustc_wrapper_only_while_the_role_owns_it(*, owned: bool) -> None:
    """The Codex variables drop ``RUSTC_WRAPPER`` while admission manages it."""
    (task,) = [
        task
        for task in load_yaml_tasks(SCCACHE_USER_TASKS)
        if task.get("name") == "Configure sccache environment in Codex config"
    ]
    defaults = yaml.safe_load(SCCACHE_USER_DEFAULTS.read_text(encoding="utf-8"))
    templar = Templar(
        loader=DataLoader(),
        variables={
            "ansible_env": {"HOME": "/h"},
            "sccache_user_env_vars": defaults["sccache_user_env_vars"],
            "sccache_user_manages_rustc_wrapper": owned,
        },
    )

    module = typ.cast("dict[str, str]", task["df12.agent_configs.codex_cli_env"])
    written = templar.template(module["variables"])

    expected = {key for key in EXPECTED_ENV if owned or key != "RUSTC_WRAPPER"}
    assert set(written) == expected, written
