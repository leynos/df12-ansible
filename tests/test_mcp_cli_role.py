"""Structural contracts for the mcp_cli Ansible role."""

import json
import re
import subprocess
import sys
import typing as typ
from pathlib import Path
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_types,
)
from conftest import McpCliRegistryTransactionOptions, update_mcp_cli_registry
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_CLI_ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/mcp_cli"
MCP_CLI_DEFAULTS = MCP_CLI_ROLE / "defaults/main.yml"
MCP_CLI_TASKS = MCP_CLI_ROLE / "tasks/main.yml"
MCP_CLI_MOLECULE = MCP_CLI_ROLE / "molecule/rocky10"
MAKEFILE = REPO_ROOT / "Makefile"
TRANSACTION_TASK = "Transactionally merge the mcp CLI server registry"


def _make_target_recipe(target: str) -> str:
    """Return the tab-indented recipe body for one Make target.

    The target line is matched by its ``target:`` prefix so prerequisites and
    trailing comments can change without hiding the recipe from this helper.
    """
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    target_prefix = f"{target}:"
    target_index = next(
        index for index, line in enumerate(lines) if line.startswith(target_prefix)
    )
    recipe_lines: list[str] = []
    for line in lines[target_index + 1 :]:
        if line and not line.startswith("\t"):
            break
        recipe_lines.append(line)
    return "\n".join(recipe_lines)


@pytest.fixture(scope="module")
def defaults() -> dict[str, object]:
    """Return the parsed role defaults."""
    return load_yaml_mapping(MCP_CLI_DEFAULTS)


@pytest.fixture(scope="module")
def tasks() -> list[YamlTask]:
    """Return the parsed role task list."""
    return load_yaml_tasks(MCP_CLI_TASKS)


@pytest.fixture(scope="module")
def transaction_task(tasks: list[YamlTask]) -> YamlTask:
    """Return the task that runs the full registry transaction."""
    return find_yaml_task(tasks, TRANSACTION_TASK)


def test_mcp_cli_defaults_declare_the_managed_registry_path(
    defaults: dict[str, object],
) -> None:
    """The registry uses its owner-wide configuration path."""
    assert defaults.get("mcp_cli_config_dir") == "{{ ansible_env.HOME }}/.config/mcp", (
        "mcp_cli must keep its registry in the owner configuration directory"
    )
    assert (
        defaults.get("mcp_cli_servers_path") == "{{ mcp_cli_config_dir }}/servers.json"
    ), "mcp_cli must derive the registry path from its configuration directory"
    assert (
        defaults.get("mcp_cli_registry_lock_path") == "{{ mcp_cli_servers_path }}.lock"
    ), "mcp_cli must use a narrow lock for its one registry"


def test_mcp_cli_defaults_limit_registry_size(defaults: dict[str, object]) -> None:
    """Bound preserved operator configuration before the role decodes it."""
    assert defaults.get("mcp_cli_max_registry_bytes") == 1048576, (
        "mcp_cli must set a documented positive registry size limit"
    )
    assert defaults.get("mcp_cli_lock_timeout_seconds") == 10, (
        "mcp_cli must bound registry-lock acquisition"
    )


def test_mcp_cli_defaults_declare_the_managed_servers(
    defaults: dict[str, object],
) -> None:
    """DeepWiki is reached over HTTP and CodeGraph over a local command."""
    servers = defaults.get("mcp_cli_servers")
    assert isinstance(servers, dict), "mcp_cli must declare its shared server map"
    assert set(servers) == {"deepwiki", "codegraph"}, (
        "mcp_cli must retain DeepWiki and CodeGraph server names"
    )
    deepwiki = servers.get("deepwiki")
    assert isinstance(deepwiki, dict), "DeepWiki must remain an HTTP server"
    assert deepwiki.get("url") == "https://mcp.deepwiki.com/mcp", (
        "DeepWiki must retain its upstream URL"
    )
    codegraph = servers.get("codegraph")
    assert isinstance(codegraph, dict), "CodeGraph must remain configured"
    assert codegraph.get("command") == "{{ mcp_cli_codegraph_launcher_path }}", (
        "CodeGraph must use the role's launcher path variable"
    )
    assert codegraph.get("args") == [], "CodeGraph must retain an empty argument list"
    environment = codegraph.get("env")
    assert environment == {"CODEGRAPH_ENGINE": "1"}, (
        "CodeGraph must require resident-engine client mode"
    )


def test_mcp_cli_creates_the_configuration_directory(tasks: list[YamlTask]) -> None:
    """The registry directory must exist before the transaction helper runs."""
    task = find_yaml_task(tasks, "Ensure the mcp CLI configuration directory exists")
    file_config = task_module(task, "ansible.builtin.file")
    assert file_config.get("path") == "{{ mcp_cli_config_dir }}", (
        "mcp_cli must create its declared configuration directory"
    )
    assert file_config.get("state") == "directory", (
        "mcp_cli configuration path must be a directory"
    )
    assert file_config.get("mode") == "0700", (
        "mcp_cli configuration directory must not expose operator credentials"
    )


def test_mcp_cli_reads_an_existing_registry_before_writing(
    transaction_task: YamlTask,
) -> None:
    """One module owns the locked read-validate-merge-write sequence."""
    module = task_module(transaction_task, "df12.agent_configs.mcp_cli_registry")
    assert module.get("path") == "{{ mcp_cli_servers_path }}", (
        "the transaction must read and write the declared registry path"
    )
    assert module.get("lock_path") == "{{ mcp_cli_registry_lock_path }}", (
        "the transaction must acquire the registry-specific lock"
    )
    assert "no_log" not in transaction_task, (
        "module failure categories must remain visible to operators"
    )
    assert transaction_task.get("diff") is False, (
        "the transaction must not expose registry content through diffs"
    )
    assert transaction_task.get("register") == "mcp_cli_registry_transaction", (
        "the task must retain bounded module metadata for diagnostics"
    )


def test_mcp_cli_passes_the_configured_registry_size_bound(
    transaction_task: YamlTask,
) -> None:
    """The role supplies the module's size bound to its transaction."""
    module = task_module(transaction_task, "df12.agent_configs.mcp_cli_registry")
    assert module.get("max_bytes") == "{{ mcp_cli_max_registry_bytes }}", (
        "the transaction must receive the configured size bound"
    )


def test_mcp_cli_writes_pretty_printed_json_content(
    registry_helper: ModuleType,
    tmp_path: Path,
    transaction_task: YamlTask,
) -> None:
    """The helper writes private pretty JSON through atomic replacement."""
    path = tmp_path / "servers.json"
    path.write_text(json.dumps({"zebra": True, "mcpServers": {}}), encoding="utf-8")
    original_inode = path.stat().st_ino

    update_mcp_cli_registry(
        registry_helper,
        path,
        {"zeta": {"command": "zeta"}, "alpha": {"command": "alpha"}},
    )

    content = path.read_text(encoding="utf-8")
    assert (
        content == json.dumps(json.loads(content), indent=2, sort_keys=True) + "\n"
    ), "mcp_cli must write indented, key-sorted JSON"
    assert path.stat().st_mode & 0o777 == 0o600, (
        "mcp_cli must write the registry with owner-only permissions"
    )
    assert path.stat().st_ino != original_inode, (
        "mcp_cli must atomically replace an updated registry"
    )
    assert transaction_task.get("diff") is False, (
        "mcp_cli must suppress merged registry content from diffs"
    )


def test_mcp_cli_keeps_the_complete_transaction_under_one_lock(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """The lock must span the read, merge, and atomic replacement operations."""
    path = tmp_path / "servers.json"
    lock_path = path.with_suffix(path.suffix + ".lock")
    holder_script = """
import fcntl
import os
import sys
import time

descriptor = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(descriptor, fcntl.LOCK_EX)
print("locked", flush=True)
time.sleep(10)
"""
    with subprocess.Popen(
        [sys.executable, "-c", holder_script, str(lock_path)],
        stdout=subprocess.PIPE,
        text=True,
    ) as lock_holder:
        assert lock_holder.stdout is not None, "the lock holder must expose stdout"
        assert lock_holder.stdout.readline() == "locked\n", (
            "the lock holder must acquire the registry lock before the transaction"
        )
        with pytest.raises(registry_types.RegistryError, match=r"lock-timeout"):
            update_mcp_cli_registry(
                registry_helper,
                path,
                {"managed": {"command": "managed"}},
                options=McpCliRegistryTransactionOptions(lock_timeout_seconds=0.1),
            )
        lock_holder.terminate()


def test_mcp_cli_has_rocky10_molecule_coverage() -> None:
    """The transaction behaviour is exercised by a Rocky 10 Podman scenario."""
    for filename in ("molecule.yml", "prepare.yml", "converge.yml", "verify.yml"):
        assert (MCP_CLI_MOLECULE / filename).is_file(), (
            f"mcp_cli must define its Rocky 10 {filename} scenario input"
        )
    scheduler_recipe = _make_target_recipe("molecule")
    assert "$(MOLECULE_SCENARIO_TARGETS)" in scheduler_recipe, (
        "the molecule target must schedule the scenario targets that include "
        "the mcp_cli scenario"
    )
    scenario_recipe = _make_target_recipe("molecule-scenario-mcp-cli-rocky10")
    command = re.compile(
        r"cd ansible/ansible_collections/df12/workstation/roles/mcp_cli && \\\n"
        r"\s+MOLECULE_INSTANCE_SUFFIX=\$\(MOLECULE_INSTANCE_SUFFIX\) \\\n"
        r"\s+CONTAINER_DRIVER=\$\(MOLECULE_DRIVER\) \\\n"
        r"\s+\$\(MOLECULE\) test -s rocky10 -d \$\(MOLECULE_DRIVER\)"
    )
    assert command.search(scenario_recipe), (
        "the mcp_cli scenario target must run the Rocky 10 scenario with the "
        "configured instance suffix and container driver"
    )


def test_mcp_cli_molecule_verifies_private_registry_permissions() -> None:
    """The Rocky 10 scenario protects the registry and its transaction lock."""
    verify_play = load_yaml_tasks(MCP_CLI_MOLECULE / "verify.yml")[0]
    verify_tasks = typ.cast("list[YamlTask]", verify_play.get("tasks"))
    assertion = find_yaml_task(
        verify_tasks,
        "Assert the registry, lock, and directory remain private",
    )
    conditions = typ.cast(
        "list[str]", task_module(assertion, "ansible.builtin.assert").get("that")
    )
    assert "mcp_cli_registry_stat.stat.mode == '0600'" in conditions, (
        "Molecule must assert the registry is owner-private"
    )
    assert "mcp_cli_registry_lock_stat.stat.mode == '0600'" in conditions, (
        "Molecule must assert the lock is owner-private"
    )


def test_mcp_cli_molecule_exercises_the_managed_tool_stack() -> None:
    """The Rocky 10 scenario runs the roles that provide both executables."""
    converge_play = load_yaml_tasks(MCP_CLI_MOLECULE / "converge.yml")[0]
    roles = typ.cast("list[str]", converge_play.get("roles"))
    assert "df12.workstation.node_packages" in roles, (
        "Molecule must install CodeGraph via node_packages"
    )
    assert "df12.workstation.rust_crates" in roles, (
        "Molecule must install mcp via rust_crates"
    )


def test_mcp_cli_converge_verifies_weave_attributes_on_every_pass() -> None:
    """The batched Weave checks run after converge and again for idempotence."""
    converge_play = load_yaml_tasks(MCP_CLI_MOLECULE / "converge.yml")[0]
    post_tasks = typ.cast("list[YamlTask]", converge_play.get("post_tasks"))
    imported = [
        task["ansible.builtin.import_tasks"]
        for task in post_tasks
        if "ansible.builtin.import_tasks" in task
    ]
    assert imported == ["verify-weave.yml"], (
        "converge must run the Weave attribute verification as its only import"
    )
