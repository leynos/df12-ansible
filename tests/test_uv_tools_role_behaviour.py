"""Behaviour and snapshot tests for the uv_tools role."""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from syrupy.assertion import SnapshotAssertion
from test_uv_tools_role import FIXTURE_ROLE_VARS, REPO_ROOT

FAKE_UV = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/uv_tools/molecule/rocky10/files/fake-uv.py"
)
OPERATOR_MANPAGE_CONTENT = ".TH GIT-DONKEY 1 operator-owned\n"


def _normalised_fake_uv_log(path: Path) -> list[dict[str, object]]:
    """Read fake uv JSONL logs with volatile environment detail removed."""
    return [
        {"argv": json.loads(line)["argv"]}
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def test_fake_uv_jsonl_command_log_snapshot(
    tmp_path: Path, snapshot: SnapshotAssertion
) -> None:
    """Pin structured fake uv JSONL command logs without volatile fields."""
    log_path = tmp_path / "commands.jsonl"
    env = {
        **os.environ,
        "UV_FAKE_LOG": str(log_path),
        "UV_FAKE_STATE": str(tmp_path / "state.json"),
        "UV_FAKE_TOOL_DIR": str(tmp_path / "bin"),
        "UV_FAKE_TOOL_ROOT": str(tmp_path / "tools"),
    }
    commands = [
        (
            "tool",
            "install",
            "--with-executables-from",
            "ansible-core,ansible-lint",
            "ansible",
        ),
        ("tool", "install", "--with", "molecule-plugins[podman]", "molecule"),
        ("tool", "list"),
        ("tool", "uninstall", "ansible"),
    ]

    for command in commands:
        subprocess.run(
            [sys.executable, str(FAKE_UV), *command],
            check=True,
            env=env,
            text=True,
            capture_output=True,
        )

    assert _normalised_fake_uv_log(log_path) == snapshot, (
        "fake uv command log should match the approved JSONL snapshot"
    )


def _require_ansible_playbook() -> str:
    """Return ansible-playbook or skip when it is unavailable."""
    ansible_playbook = shutil.which("ansible-playbook")
    if ansible_playbook is None:
        pytest.skip("ansible-playbook is required for uv_tools role integration")
    return ansible_playbook


def _prepare_uv_tools_integration_workspace(
    tmp_path: Path,
) -> tuple[Path, dict[str, str]]:
    """Create the fake uv integration workspace and Ansible environment."""
    uv_path = tmp_path / "bin" / "uv"
    uv_path.parent.mkdir()
    shutil.copy2(FAKE_UV, uv_path)
    uv_path.chmod(uv_path.stat().st_mode | stat.S_IXUSR)
    playbook = tmp_path / "playbook.yml"
    # JSON is valid YAML, so each stand-in list is written as a flow value.
    role_vars = "".join(
        f"      {name}: {json.dumps(value)}\n"
        for name, value in FIXTURE_ROLE_VARS.items()
    )
    playbook.write_text(
        f"""---
- name: Exercise uv_tools role locally
  hosts: localhost
  connection: local
  gather_facts: true
  gather_subset:
    - env
  roles:
    - role: {REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/uv_tools"}
      uv_tools_uv_path: {uv_path}
      uv_tools_man1_dir: {tmp_path / "man/man1"}
{role_vars}""",
        encoding="utf-8",
    )
    ansible_cfg = tmp_path / "ansible.cfg"
    collections_path = REPO_ROOT / "ansible/ansible_collections"
    packaging_modules = collections_path / "df12/packaging/plugins/modules"
    ansible_library_path = str(packaging_modules)
    agent_configs_module_utils = (
        collections_path / "df12/agent_configs/plugins/module_utils"
    )
    ansible_cfg.write_text(
        f"""[defaults]
collections_path = {collections_path}
library = {ansible_library_path}
module_utils = {agent_configs_module_utils}
host_key_checking = False
retry_files_enabled = False
""",
        encoding="utf-8",
    )
    env = {
        **{
            key: value
            for key, value in os.environ.items()
            if not key.startswith("ANSIBLE_")
        },
        "ANSIBLE_COLLECTIONS_PATH": str(collections_path),
        "ANSIBLE_CONFIG": str(ansible_cfg),
        "ANSIBLE_LIBRARY": ansible_library_path,
        "ANSIBLE_MODULE_UTILS": str(agent_configs_module_utils),
        "UV_FAKE_LOG": str(tmp_path / "commands.jsonl"),
        "UV_FAKE_STATE": str(tmp_path / "state.json"),
        "UV_FAKE_TOOL_DIR": str(tmp_path / "shims"),
        "UV_FAKE_TOOL_ROOT": str(tmp_path / "tools"),
    }
    return playbook, env


def _assert_uv_tools_fake_uv_effects(tmp_path: Path) -> None:
    """Assert that the fake uv integration produced the expected side effects."""
    commands = _normalised_fake_uv_log(tmp_path / "commands.jsonl")
    assert {"argv": ["tool", "list"]} in commands, (
        "uv_tools role should inspect the uv-managed tool inventory"
    )
    assert {"argv": ["tool", "install", "ruff"]} in commands, (
        "uv_tools role should install ruff through fake uv"
    )
    for package_name in ("git-donkey", "lading", "nixie-cli"):
        assert {"argv": ["tool", "install", package_name]} in commands, (
            f"uv_tools role should install {package_name} directly from PyPI"
        )
    assert (tmp_path / "shims" / "ansible-playbook").is_file(), (
        "fake uv should create the ansible-playbook shim"
    )
    expected_manpages = {
        "git-donkey.1",
        "git-donkey-template.1",
        "git-fafo.1",
        "git-in.1",
        "git-incoming.1",
        "git-out.1",
        "git-outgoing.1",
        "git-plonk.1",
        "git-track.1",
    }
    man_dir = tmp_path / "man/man1"
    assert {page.name for page in man_dir.iterdir()} == expected_manpages, (
        "uv_tools should publish every git-donkey manual page"
    )
    operator_page = man_dir / "git-donkey.1"
    assert not operator_page.is_symlink(), (
        "uv_tools must preserve an operator-owned manual page"
    )
    assert operator_page.read_text(encoding="utf-8") == OPERATOR_MANPAGE_CONTENT, (
        "uv_tools must not replace operator-owned manual page content"
    )
    assert all(
        page.is_symlink() for page in man_dir.iterdir() if page != operator_page
    ), (
        "unoccupied git-donkey manual destinations should link to the uv tool "
        "environment"
    )
    assert (man_dir / "git-plonk.1").readlink() == (
        tmp_path / "tools/git-donkey/share/man/man1/git-plonk.1"
    ), "uv_tools should update a stale role-owned manual page link"


def test_uv_tools_role_executes_with_fake_uv(tmp_path: Path) -> None:
    """Run the role through ansible-playbook with fake uv, not just YAML parsing."""
    ansible_playbook = _require_ansible_playbook()
    playbook, env = _prepare_uv_tools_integration_workspace(tmp_path)
    operator_page = tmp_path / "man/man1/git-donkey.1"
    operator_page.parent.mkdir(parents=True)
    operator_page.write_text(OPERATOR_MANPAGE_CONTENT, encoding="utf-8")
    (operator_page.parent / "git-plonk.1").symlink_to(tmp_path / "stale-git-plonk.1")

    result = subprocess.run(
        [ansible_playbook, "-i", "localhost,", str(playbook)],
        check=False,
        cwd=REPO_ROOT,
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
    )

    assert result.returncode == 0, (
        "uv_tools role should execute successfully with fake uv: "
        f"stdout={result.stdout} stderr={result.stderr}"
    )
    _assert_uv_tools_fake_uv_effects(tmp_path)
