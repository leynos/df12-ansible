"""Regression tests for the Playwright MCP deployment boundary.

The Playwright Model Context Protocol (MCP) wrapper remains deployable for
independently managed client configurations. The playbook must not add a
``playwright`` server to any managed agent MCP inventory.

The wrapper script's own stdout-cleanliness, serialisation, injection, and
observability contracts live in ``test_playwright_wrapper_script.py``.
"""

import typing as typ
from pathlib import Path

import pytest
from jinja2.nativetypes import NativeEnvironment
from test_yaml_task_utils import find_yaml_task, load_yaml_mapping, load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
AGENT_TOOLS_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/main.yml"
)
AGENT_TOOLS_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/defaults/main.yml"
)
DEEPSEEK_TUI_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/tasks/main.yml"
)
GOOSE_MOLECULE_CONVERGE = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/roles/goose"
    / "molecule/rocky10/converge.yml"
)

WRAPPER_PATH_REF = "{{ agent_tools_playwright_wrapper_path }}"
WRAPPER_PATH_LITERAL = "{{ ansible_env.HOME }}/.local/bin/playwright-mcp-podman"

CLIENT_TASKS: tuple[str, ...] = (
    "Configure Codex CLI MCP servers",
    "Configure Claude Code MCP servers",
    "Configure Cursor CLI MCP servers",
    "Configure Factory Droid MCP servers",
)


def test_codex_mcp_task_forwards_timeout_keys_to_module() -> None:
    """Verify the shared Codex MCP task forwards timeout keys to the module."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Configure Codex CLI MCP servers")
    module = typ.cast("dict[str, object]", task["df12.agent_configs.codex_cli_mcp"])
    assert module.get("startup_timeout_sec") == (
        "{{ item.startup_timeout_sec | default(omit) }}"
    ), (
        "Codex MCP task must forward each loop item's startup_timeout_sec, "
        "omitting it for entries (such as context_pack) that set none"
    )
    assert module.get("tool_timeout_sec") == (
        "{{ item.tool_timeout_sec | default(omit) }}"
    ), "Codex MCP task must forward each loop item's tool_timeout_sec"


def test_inline_podman_playwright_blob_is_gone() -> None:
    """Verify the fragile inline npx @playwright/mcp blob has been removed."""
    content = AGENT_TOOLS_TASKS.read_text(encoding="utf-8")
    assert "npx @playwright/mcp@latest --no-sandbox" not in content, (
        "the inline podman/npx Playwright bootstrap must be replaced by the "
        "shipped wrapper script"
    )
    assert "mcr.microsoft.com/playwright:latest" not in content, (
        "the tasks file must no longer pin the Playwright image inline; the "
        "wrapper owns the image choice"
    )


def test_wrapper_install_task_ships_executable_from_role_files() -> None:
    """Verify a task installs the wrapper to ~/.local/bin with mode 0755."""
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    task = find_yaml_task(tasks, "Install Playwright MCP podman wrapper")
    module = typ.cast("dict[str, object]", task["ansible.builtin.copy"])
    assert module.get("src") == "playwright-mcp-podman", (
        "the wrapper install task must copy the role files/ wrapper by name"
    )
    assert module.get("dest") == WRAPPER_PATH_REF, (
        "the wrapper install task must target the wrapper path default"
    )
    assert module.get("mode") == "0755", (
        "the wrapper must be installed executable (mode 0755)"
    )
    assert "when" not in task, (
        "the wrapper install task must run unconditionally so independently "
        "managed client configurations can resolve it regardless of the "
        "agent_tools_run_runtime_config setting"
    )


def test_defaults_define_wrapper_path() -> None:
    """Verify the role default declares the wrapper path.

    The wrapper is installed unconditionally even though no managed agent
    is wired to it, so operators can reference it from independently
    managed client configurations. The default must resolve to
    ``{{ ansible_env.HOME }}/.local/bin/playwright-mcp-podman``.
    """
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    assert defaults.get("agent_tools_playwright_wrapper_path") == (
        WRAPPER_PATH_LITERAL
    ), "the wrapper path default must resolve under ~/.local/bin"


def test_defaults_drop_the_unused_playwright_timeouts() -> None:
    """Verify the role no longer declares the Playwright timeout defaults.

    Only ``codex_cli_mcp`` ever consumed these keys, and no managed agent
    now registers Playwright, so retaining them would leave dead
    configuration that implies a wiring the role deliberately omits.
    """
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    for removed in (
        "agent_tools_playwright_startup_timeout_sec",
        "agent_tools_playwright_tool_timeout_sec",
    ):
        assert removed not in defaults, (
            f"{removed!r} must not be reintroduced; no managed agent MCP "
            "inventory registers Playwright"
        )


def test_goose_molecule_inventory_excludes_playwright() -> None:
    """Verify Goose's test inventory matches the playbook MCP policy.

    The Molecule rocky10 converge fixture's ``goose_extensions`` must not
    include a ``playwright`` extension, so the test fixture stays aligned
    with the shipped no-Playwright-by-default policy.
    """
    converge = load_yaml_tasks(GOOSE_MOLECULE_CONVERGE)
    variables = typ.cast("dict[str, object]", converge[0]["vars"])
    extensions = typ.cast("list[dict[str, object]]", variables["goose_extensions"])
    assert all(extension.get("name") != "playwright" for extension in extensions), (
        "the Goose Molecule inventory must not enable the Playwright MCP server"
    )


@pytest.mark.parametrize(
    ("variables", "expected_servers"),
    [
        (
            {"codewhale_mcp_servers": [{"name": "canonical"}]},
            [{"name": "canonical"}],
        ),
        (
            {"deepseek_tui_mcp_servers": [{"name": "legacy"}]},
            [{"name": "legacy"}],
        ),
        (
            {
                "codewhale_mcp_servers": [{"name": "canonical"}],
                "deepseek_tui_mcp_servers": [{"name": "legacy"}],
            },
            [{"name": "canonical"}],
        ),
    ],
    ids=("canonical-only", "legacy-only", "canonical-wins-conflict"),
)
def test_legacy_role_mcp_boundary_renders_canonical_precedence(
    variables: dict[str, list[dict[str, str]]],
    expected_servers: list[dict[str, str]],
) -> None:
    """Verify the legacy role renders the effective canonical server inventory."""
    task = find_yaml_task(
        load_yaml_tasks(DEEPSEEK_TUI_TASKS), "Configure DeepSeek-TUI MCP servers"
    )
    loop = task.get("loop")
    assert isinstance(loop, str), "the legacy MCP role task must use a Jinja loop"

    rendered_servers = (
        NativeEnvironment(autoescape=True).from_string(loop).render(variables)
    )

    assert isinstance(rendered_servers, list), (
        "the legacy MCP role boundary must render a server list"
    )
    assert rendered_servers == expected_servers, (
        "the legacy MCP boundary must prefer canonical codewhale_mcp_servers; "
        f"got {rendered_servers!r}"
    )


def test_playwright_is_excluded_from_managed_agent_mcp_inventories() -> None:
    """Verify no managed client MCP inventory enables Playwright.

    Across the managed client MCP tasks and the "Configure goose MCP
    extensions" task, no static loop item may be named ``playwright``,
    confirming Playwright stays unconfigured for every managed agent.
    """
    tasks = load_yaml_tasks(AGENT_TOOLS_TASKS)
    for task_name in (*CLIENT_TASKS, "Configure goose MCP extensions"):
        task = find_yaml_task(tasks, task_name)
        loop = typ.cast("list[dict[str, object]]", task["loop"])
        names = {item["name"] for item in loop}
        assert "playwright" not in names, (
            f"{task_name!r} must not enable the Playwright MCP server"
        )
