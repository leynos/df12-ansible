"""Regression tests for the node_packages Ansible role.

Check Bun package definitions for Droid, pi, and the version-gated CodeGraph
MCP server. The Molecule contract verifies those decisions at the role's Bun
command boundary.
"""

import re
from pathlib import Path

import yaml
from ansible_test_utils import extract_task
from test_yaml_task_utils import (
    find_yaml_task,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
NODE_PACKAGES_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/node_packages/tasks/main.yml"
)
NODE_PACKAGES_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/node_packages/defaults/main.yml"
)
NODE_PACKAGES_MOLECULE = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/node_packages/molecule/rocky10"
)


def extract_loop_item(content: str, package_name: str) -> str:
    """Extract the loop item body for package_name from the provided content."""
    match = re.search(
        rf'(?ms)^\s+- name: "{re.escape(package_name)}"\n'
        rf"(?P<body>.*?)(?=^\s+- name: |\Z)",
        content,
    )
    assert match, f"expected package {package_name!r} to exist in the Bun loop"
    return match.group("body")


def test_firecrawl_mcp_is_installed_globally() -> None:
    """Verify that firecrawl mcp is installed globally."""
    tasks_content = NODE_PACKAGES_TASKS.read_text()

    assert 'name: "firecrawl-mcp"' in tasks_content, (
        "node_packages must install the firecrawl-mcp executable globally"
    )


def test_firecrawl_mcp_is_linked_into_local_bin() -> None:
    """Verify that firecrawl mcp is linked into local bin."""
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    task = extract_task(tasks_content, "Link firecrawl-mcp into ~/.local/bin")

    expected_link_fragments = (
        'src: "{{ ansible_env.HOME }}/.bun/bin/firecrawl-mcp"',
        'dest: "{{ ansible_env.HOME }}/.local/bin/firecrawl-mcp"',
        "state: link",
        "force: true",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_link_fragments if fragment not in task
    )
    assert not missing_fragments, (
        "node_packages must publish the Bun firecrawl-mcp executable as a forced "
        f"local symlink; missing={missing_fragments!r}"
    )


def test_pi_coding_agent_is_installed_globally() -> None:
    """Verify that the pi coding agent is installed globally."""
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    task = extract_task(tasks_content, "Install Node packages globally via bun")

    assert 'name: "@earendil-works/pi-coding-agent"' in task, (
        "node_packages must install the pi coding agent globally"
    )


def test_codegraph_mcp_is_pinned_with_trusted_postinstall() -> None:
    """Keep CodeGraph on the relay contract version and trust its postinstall."""
    codegraph = extract_loop_item(
        NODE_PACKAGES_TASKS.read_text(), "@astudioplus/codegraph-mcp"
    )
    assert 'version: "0.21.0"' in codegraph, (
        "codegraph-mcp must match the launcher's verified 0.21.0 relay contract"
    )
    assert "trust_postinstall: true" in codegraph, (
        "codegraph-mcp postinstall must be trusted so its native setup runs"
    )
    reason = re.search(r"(?m)^\s+trust_postinstall_reason:\s*\S", codegraph)
    assert reason is not None, "CodeGraph must document why its postinstall is trusted"


def test_node_packages_molecule_verifies_pi_and_codegraph_install_commands() -> None:
    """The Rocky 10 scenario observes the Bun commands for both MCP tools."""
    verify_play = load_yaml_tasks(NODE_PACKAGES_MOLECULE / "verify.yml")[0]
    verify_tasks = verify_play.get("tasks")
    assert isinstance(verify_tasks, list), "Node Molecule verify play must define tasks"
    assert all(isinstance(task, dict) for task in verify_tasks), (
        "Node Molecule verify tasks must be mappings"
    )
    assertion = find_yaml_task(
        [task for task in verify_tasks if isinstance(task, dict)],
        "Assert pi and CodeGraph installed through Bun",
    )
    assertion_config = task_module(assertion, "ansible.builtin.assert")
    conditions = assertion_config.get("that")
    assert isinstance(conditions, list), (
        "Bun installation assertion must list conditions"
    )
    assert "node_packages_pi_installs | length == 1" in conditions, (
        "Molecule must fail when the pi coding agent install is absent"
    )
    assert "node_packages_codegraph_installs | length == 1" in conditions, (
        "Molecule must fail when the CodeGraph install is absent"
    )

    pi_task = find_yaml_task(
        [task for task in verify_tasks if isinstance(task, dict)],
        "Locate pi coding agent install command",
    )
    pi_expression = str(task_module(pi_task, "ansible.builtin.set_fact"))
    assert "@earendil-works/pi-coding-agent" in pi_expression, (
        "Molecule must observe the pi coding agent Bun install command"
    )

    codegraph_task = find_yaml_task(
        [task for task in verify_tasks if isinstance(task, dict)],
        "Locate CodeGraph install and trust commands",
    )
    codegraph_expression = str(task_module(codegraph_task, "ansible.builtin.set_fact"))
    assert "@astudioplus/codegraph-mcp" in codegraph_expression, (
        "Molecule must observe the CodeGraph Bun install command"
    )


def test_trusted_bun_packages_document_postinstall_reason() -> None:
    """Verify that trusted bun packages document postinstall reason."""
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    task = extract_task(tasks_content, "Install Node packages globally via bun")

    trusted_packages = re.findall(
        r'(?ms)^\s+- name: "([^"]+)"\n(?:(?!^\s+- name: ).)*?'
        r"^\s+trust_postinstall: true$",
        task,
    )

    assert trusted_packages, "expected at least one trusted Bun package"
    for package_name in trusted_packages:
        package = extract_loop_item(task, package_name)
        reason_match = re.search(
            r"^\s+trust_postinstall_reason: (?P<reason>.+)$",
            package,
            re.MULTILINE,
        )
        reason = reason_match.group("reason").strip() if reason_match else None
        assert isinstance(reason, str) and reason.strip("\"'").strip(), (
            f"{package_name} trust_postinstall_reason must be a non-empty string"
        )


def test_bun_packages_only_pin_approved_tools() -> None:
    """Verify only approved Bun tools use fixed sources.

    Notes
    -----
    The test completes without returning a value. It confirms agent-browser
    uses the shared exact version, while CodeGraph remains on its verified relay
    version and other Bun packages stay unpinned. The role's built-in set
    carries no Git source: a site supplies any immutable one through
    ``node_packages_extra_bun_packages``.
    """
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    task = extract_task(tasks_content, "Install Node packages globally via bun")

    assert re.findall(r'^\s+version: "([^"]+)"$', task, re.MULTILINE) == [
        "{{ node_packages_agent_browser_version }}",
        "0.21.0",
    ], "only agent-browser and verified CodeGraph may use exact Bun versions"
    assert re.findall(r'^\s+spec: "([^"]+)"$', task, re.MULTILINE) == [], (
        "the built-in Bun set must not install a package from a pinned source"
    )


def test_agent_browser_uses_shared_pinned_version() -> None:
    """Verify the Bun package takes its release from one role variable.

    Notes
    -----
    A site pairs the repository skill pack's v-prefixed release tag with the
    same value; the role itself only reads its own variable.
    """
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    agent_browser = extract_loop_item(tasks_content, "agent-browser")

    assert 'version: "{{ node_packages_agent_browser_version }}"' in agent_browser, (
        "the Bun package must use the role's agent-browser version variable"
    )


def test_agent_browser_restores_browser_assets_on_every_converge() -> None:
    """Verify agent-browser repairs browser assets on every convergence.

    Notes
    -----
    The test completes without returning a value. It confirms the installer is
    independent of Bun package-change reporting and does not claim a
    configuration change when browser assets already exist.
    """
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    task = extract_task(
        tasks_content,
        "Ensure agent-browser browser assets are installed",
    )

    required_fragments = (
        '"{{ ansible_env.HOME }}/.bun/bin/agent-browser"',
        "- install",
        "changed_when: false",
    )
    missing_fragments = tuple(
        fragment for fragment in required_fragments if fragment not in task
    )
    assert not missing_fragments, (
        "agent-browser browser assets must be checked independently of Bun "
        f"package changes; missing={missing_fragments!r}"
    )
    assert re.search(r"(?m)^  when:", task) is None, (
        "agent-browser browser assets must recover even when Bun reports no "
        "package change"
    )


def test_bun_global_install_result_is_registered() -> None:
    """Verify the Bun installation result remains available to later roles.

    Notes
    -----
    The test completes without returning a value. It confirms the global
    package task registers its result so dependent agent tooling can react to
    changed Bun packages.
    """
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    task = extract_task(tasks_content, "Install Node packages globally via bun")

    assert "register: node_packages_bun_global_install" in task, (
        "agent_tools needs the global Bun loop result to restart Lody only "
        "when its package changed"
    )


def test_node_packages_molecule_recovers_agent_browser_browser_assets() -> None:
    """Verify Molecule removes and restores the agent-browser asset marker.

    Notes
    -----
    The test completes without returning a value. It confirms the scenario
    deletes browser assets after the initial installation, reapplies the role
    with unchanged package metadata, and verifies the installer restores them.
    """
    verify_play = load_yaml_tasks(NODE_PACKAGES_MOLECULE / "verify.yml")[0]
    verify_tasks = verify_play.get("tasks")
    assert isinstance(verify_tasks, list), "Node Molecule verify play must define tasks"
    assert all(isinstance(task, dict) for task in verify_tasks), (
        "Node Molecule verify tasks must be mappings"
    )

    task_names = tuple(task.get("name") for task in verify_tasks)
    assert (
        task_names.index("Remove agent-browser browser-install marker for recovery")
        < (
            task_names.index(
                "Reapply node_packages to restore agent-browser browser assets"
            )
        )
        < task_names.index(
            "Assert agent-browser browser assets recover without package change"
        )
    ), (
        "Molecule must delete the asset marker before reapplying node_packages "
        "and assert the recovered browser assets afterwards"
    )


def test_extra_bun_packages_join_the_same_bun_run() -> None:
    """Install caller-supplied packages in the one batched Bun run, after the set."""
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    task = extract_task(tasks_content, "Install Node packages globally via bun")
    defaults = yaml.safe_load(NODE_PACKAGES_DEFAULTS.read_text())

    assert (
        'packages: "{{ node_packages_bun_packages + node_packages_extra_bun_packages }}"'
        in task
    ), "the extra packages must be appended to the built-in set in one run"
    assert defaults["node_packages_extra_bun_packages"] == [], (
        "the role must add no extra Bun package of its own"
    )


def test_optional_browser_and_acp_packages_are_gated() -> None:
    """Verify that optional browser and acp packages are gated."""
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    defaults_content = NODE_PACKAGES_DEFAULTS.read_text()

    puppeteer = extract_loop_item(tasks_content, "puppeteer")
    acp_extension = extract_loop_item(
        tasks_content, "@zed-industries/codex-acp-linux-x64"
    )

    assert "node_packages_install_puppeteer: false" in defaults_content, (
        "Assertion condition failed"
    )
    assert "node_packages_install_acp_extension_codex: false" in defaults_content, (
        "Assertion condition failed"
    )
    assert "acp-extension-codex-linux-x64" not in tasks_content, (
        "Assertion condition failed"
    )
    assert 'enabled: "{{ node_packages_install_puppeteer | bool }}"' in puppeteer, (
        "Assertion condition failed"
    )
    expected_acp_fragments = (
        "node_packages_install_acp_extension_codex | bool",
        "ansible_facts['system'] == 'Linux'",
        "ansible_facts['architecture'] == 'x86_64'",
    )
    missing_fragments = tuple(
        fragment for fragment in expected_acp_fragments if fragment not in acp_extension
    )
    assert not missing_fragments, (
        "the ACP extension must remain opt-in and Linux x86_64-only; "
        f"missing={missing_fragments!r}"
    )


def test_droid_package_uses_consolidated_install_flags() -> None:
    """Verify Droid installs for local or server mode without the retired CLI flag."""
    tasks_content = NODE_PACKAGES_TASKS.read_text()
    droid = extract_loop_item(tasks_content, "droid")

    assert "dev_env_install_droid_cli" not in tasks_content, (
        "Assertion condition failed"
    )
    assert not re.search(r"\bdev_env_enable_droid\b", tasks_content), (
        "Assertion condition failed"
    )
    assert 'enabled: "{{ node_packages_install_droid | bool }}"' in droid, (
        "the role must gate Droid on its own single flag"
    )
