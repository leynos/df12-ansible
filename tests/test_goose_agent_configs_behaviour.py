"""Behaviour tests for goose agent configuration modules."""

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml
from ansible_collections.df12.agent_configs.plugins.modules import (
    goose_extension,
    goose_hints,
    goose_plugin,
    goose_recipe,
    goose_skill,
)
from ansible_module_runner import run_module
from pytest_bdd import (
    given,
    scenarios,
    then,
    when,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]

scenarios("features/goose_agent_configs.feature")


@given("an empty goose home directory", target_fixture="goose_home")
def empty_goose_home(tmp_path: Path) -> Path:
    """Create an isolated directory used as a fake goose home."""
    goose_home = tmp_path / "goose"
    goose_home.mkdir()
    return goose_home


@when("the goose modules provision a repository toolset")
def provision_repository_toolset(goose_home: Path) -> None:
    """Provision extension, hints, plugin, recipe, and skill resources."""
    run_module(
        goose_extension,
        {
            "path": str(goose_home / "config.yaml"),
            "name": "firecrawl",
            "type": "stdio",
            "cmd": "firecrawl-mcp",
            "args": ["--stdio"],
            "envs": {"LOG_LEVEL": "info"},
            "timeout": 300,
        },
    )
    run_module(
        goose_hints,
        {
            "path": str(goose_home / ".goosehints"),
            "content": "Read AGENTS.md before making changes.",
        },
    )
    run_module(
        goose_plugin,
        {
            "path": str(goose_home / "plugins" / "goose-quality-gate"),
            "name": "goose-quality-gate",
            "description": "Run the repository quality gate when a session ends.",
            "hooks": [
                {
                    "event": "SessionEnd",
                    "command": "post-turn-quality-stop-hook",
                    "timeout": 600,
                }
            ],
        },
    )
    run_module(
        goose_recipe,
        {
            "path": str(goose_home / "recipes" / "wyvern.yaml"),
            "name": "wyvern",
            "description": "Fast reconnaissance sub-agent.",
            "instructions": "You are wyvern, a fast reconnaissance agent.",
        },
    )
    run_module(
        goose_skill,
        {
            "path": str(goose_home / "skills" / "repo-reviewer"),
            "name": "Repo reviewer",
            "description": "Review repository changes.",
            "body": "Read AGENTS.md before reviewing.",
            "extra_files": {"references/checklist.md": "Check tests and docs.\n"},
        },
    )


@then("the extension is written to the goose config file")
def extension_is_written(goose_home: Path) -> None:
    """Assert the native goose extension shape is rendered to config.yaml."""
    rendered = yaml.safe_load((goose_home / "config.yaml").read_text())
    expected = {
        "extensions": {
            "firecrawl": {
                "type": "stdio",
                "name": "firecrawl",
                "cmd": "firecrawl-mcp",
                "args": ["--stdio"],
                "envs": {"LOG_LEVEL": "info"},
                "timeout": 300,
            }
        }
    }
    assert rendered == expected, (
        f"Expected config.yaml to contain firecrawl extension, got: {rendered}"
    )


@then("the hints block is written to the goosehints file")
def hints_block_is_written(goose_home: Path) -> None:
    """Assert the managed hints block is written with markers."""
    rendered = (goose_home / ".goosehints").read_text()
    assert "<!-- BEGIN ANSIBLE MANAGED BLOCK: goose-hints -->" in rendered, (
        f"Expected .goosehints to contain a managed block, got: {rendered}"
    )
    assert "Read AGENTS.md before making changes." in rendered, (
        f"Expected .goosehints to contain the hints body, got: {rendered}"
    )


@then("the plugin manifest and hooks are written to the plugin directory")
def plugin_files_are_written(goose_home: Path) -> None:
    """Assert plugin.json and hooks/hooks.json render the native shape."""
    plugin_dir = goose_home / "plugins" / "goose-quality-gate"
    manifest = json.loads((plugin_dir / "plugin.json").read_text())
    assert manifest == {
        "name": "goose-quality-gate",
        "version": "1.0.0",
        "description": "Run the repository quality gate when a session ends.",
    }, f"Expected plugin.json manifest, got: {manifest}"
    hooks = json.loads((plugin_dir / "hooks" / "hooks.json").read_text())
    assert hooks == {
        "hooks": {
            "SessionEnd": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": "post-turn-quality-stop-hook",
                            "timeout": 600,
                        }
                    ]
                }
            ]
        }
    }, f"Expected hooks.json document, got: {hooks}"


@then("the recipe is written to the goose recipes directory")
def recipe_is_written(goose_home: Path) -> None:
    """Assert the recipe YAML carries the expected identity and instructions."""
    rendered = yaml.safe_load((goose_home / "recipes" / "wyvern.yaml").read_text())
    assert rendered == {
        "id": "wyvern",
        "version": "1.0.0",
        "title": "wyvern",
        "description": "Fast reconnaissance sub-agent.",
        "instructions": "You are wyvern, a fast reconnaissance agent.",
    }, f"Expected wyvern recipe document, got: {rendered}"


@then("the skill bundle is written to the goose skills directory")
def skill_bundle_is_written(goose_home: Path) -> None:
    """Assert the skill directory contains primary and support files."""
    skill_dir = goose_home / "skills" / "repo-reviewer"
    expected_skill = (
        '---\nname: "Repo reviewer"\n'
        'description: "Review repository changes."\n---\n\n'
        "Read AGENTS.md before reviewing.\n"
    )
    assert (skill_dir / "SKILL.md").read_text() == expected_skill, (
        "Expected SKILL.md to contain expected front matter and body"
    )
    assert (
        skill_dir / "references" / "checklist.md"
    ).read_text() == "Check tests and docs.\n", (
        "Expected references/checklist.md to contain expected checklist content"
    )


def test_extension_extra_cannot_override_managed_fields(tmp_path: Path) -> None:
    """Extra extension fields must not replace managed identity fields."""
    result = run_module(
        goose_extension,
        {
            "path": str(tmp_path / "config.yaml"),
            "name": "firecrawl",
            "type": "stdio",
            "cmd": "firecrawl-mcp",
            "extra": {"custom_field": "preserved"},
        },
    )
    expected_extension = {
        "type": "stdio",
        "name": "firecrawl",
        "cmd": "firecrawl-mcp",
        "args": [],
        "envs": {},
        "custom_field": "preserved",
    }

    assert result["extension"] == expected_extension, (
        f"unexpected extension: {result['extension']!r}"
    )


def _write_goose_playbook(tmp_path: Path, goose_home: Path) -> Path:
    """Write a minimal goose provisioning playbook and return its path."""
    playbook = tmp_path / "goose.yml"
    playbook.write_text(
        f"""---
- name: Configure goose through collection modules
  hosts: localhost
  gather_facts: false
  vars:
    ansible_python_interpreter: "{sys.executable}"
  tasks:
    - name: Configure goose extension
      df12.agent_configs.goose_extension:
        path: "{goose_home / "config.yaml"}"
        name: firecrawl
        type: stdio
        cmd: firecrawl-mcp
        args:
          - --stdio

    - name: Configure goose hints
      df12.agent_configs.goose_hints:
        path: "{goose_home / ".goosehints"}"
        content: Read AGENTS.md before making changes.

    - name: Configure goose plugin
      df12.agent_configs.goose_plugin:
        path: "{goose_home / "plugins" / "goose-quality-gate"}"
        name: goose-quality-gate
        description: Run the repository quality gate when a session ends.
        hooks:
          - event: SessionEnd
            command: post-turn-quality-stop-hook
            timeout: 600

    - name: Configure goose recipe
      df12.agent_configs.goose_recipe:
        path: "{goose_home / "recipes" / "wyvern.yaml"}"
        name: wyvern
        description: Fast reconnaissance sub-agent.
        instructions: You are wyvern, a fast reconnaissance agent.

    - name: Configure goose skill
      df12.agent_configs.goose_skill:
        path: "{goose_home / "skills" / "repo-reviewer"}"
        name: Repo reviewer
        description: Review repository changes.
        body: Read AGENTS.md before reviewing.
""",
        encoding="utf-8",
    )
    return playbook


def _build_ansible_env() -> dict[str, str]:
    """Return an environment dict with Ansible collection search paths configured."""
    env = os.environ.copy()
    env["ANSIBLE_COLLECTIONS_PATH"] = str(_REPO_ROOT / "ansible/ansible_collections")
    env["ANSIBLE_LIBRARY"] = os.pathsep.join([
        str(
            _REPO_ROOT
            / "ansible/ansible_collections/df12/agent_configs/plugins/modules"
        ),
        str(_REPO_ROOT / "ansible/ansible_collections/df12/packaging/plugins/modules"),
    ])
    env["ANSIBLE_MODULE_UTILS"] = str(
        _REPO_ROOT
        / "ansible/ansible_collections/df12/agent_configs/plugins/module_utils"
    )
    return env


def _run_ansible_playbook(
    playbook: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run *playbook* via the Ansible CLI and return the completed process."""
    try:
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "ansible.cli.playbook",
                "-i",
                "localhost,",
                "-c",
                "local",
                str(playbook),
            ],
            check=False,
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired as exc:
        msg = "Ansible playbook did not complete within 120 seconds"
        raise AssertionError(msg) from exc


def _assert_goose_artifacts(
    goose_home: Path,
    result: subprocess.CompletedProcess[str],
) -> None:
    """Assert the playbook succeeded and wrote the expected goose artefacts."""
    assert result.returncode == 0, result.stderr + result.stdout
    extensions = yaml.safe_load((goose_home / "config.yaml").read_text())["extensions"]
    actual_cmd = extensions["firecrawl"]["cmd"]
    assert actual_cmd == "firecrawl-mcp", (
        f"Expected firecrawl cmd to be firecrawl-mcp, got: {actual_cmd}"
    )
    hints = (goose_home / ".goosehints").read_text()
    assert "Read AGENTS.md before making changes." in hints, (
        f"Expected .goosehints to contain the hints body, got: {hints}"
    )
    manifest_path = goose_home / "plugins" / "goose-quality-gate" / "plugin.json"
    assert manifest_path.exists(), "Expected plugin.json to exist under the plugin dir"
    recipe_path = goose_home / "recipes" / "wyvern.yaml"
    assert recipe_path.exists(), "Expected wyvern.yaml to exist under recipes"
    skill_path = goose_home / "skills" / "repo-reviewer" / "SKILL.md"
    assert skill_path.exists(), "Expected SKILL.md to exist under skills/repo-reviewer"


def test_goose_modules_run_through_ansible_playbook(tmp_path: Path) -> None:
    """Exercise goose modules through an actual Ansible playbook boundary."""
    goose_home = tmp_path / "goose"
    playbook = _write_goose_playbook(tmp_path, goose_home)
    result = _run_ansible_playbook(playbook, _build_ansible_env())
    _assert_goose_artifacts(goose_home, result)
