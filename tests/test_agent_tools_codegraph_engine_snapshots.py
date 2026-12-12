"""Snapshot tests for rendered CodeGraph client and engine artefacts.

The suite renders the CodeGraph MCP entry from every managed client source (the
five agent client tasks, the CodeWhale entry and mcp CLI defaults) plus the
resident engine's system unit for both supported host architectures, with and
without shared Lody storage and with the default and an empty index-exclusion
list, and its resource-control drop-in for default, tuned and unset CPU,
descriptor and memory limits. Syrupy pins that projection so unintended changes
are visible in review; semantic assertions state the contracts it must keep.
"""

import json
import typing as typ

from codegraph_daemon_unit_utils import exec_start_arguments
from codegraph_engine_unit_render import (
    UNIT_OWNER_HOME,
    UNIT_STORAGE_ROOT,
    normalized,
    render,
    rendered_unit,
    task_value,
)
from conftest import WORKSTATION_ROLES
from syrupy.assertion import SnapshotAssertion
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
)

AGENT_TOOLS_TASKS = WORKSTATION_ROLES / "agent_tools/tasks/main.yml"
AGENT_TOOLS_DEFAULTS = WORKSTATION_ROLES / "agent_tools/defaults/main.yml"
CODEGRAPH_CLIENT_TASKS = {
    "claude-code": "Configure Claude Code MCP servers",
    "codex": "Configure Codex CLI MCP servers",
    "cursor": "Configure Cursor CLI MCP servers",
    "factory-droid": "Configure Factory Droid MCP servers",
    "goose": "Configure goose MCP extensions",
}
MCP_CLI_DEFAULTS = WORKSTATION_ROLES / "mcp_cli/defaults/main.yml"
CODEWHALE_CLIENT = "codewhale"
# A site's CodeWhale inventory holds this shape; the snapshot renders it.
CODEWHALE_CODEGRAPH_ENTRY = {
    "name": "codegraph",
    "transport": "stdio",
    "command": "{{ agent_tools_codegraph_launcher_path }}",
    "args": [],
    "env": {"CODEGRAPH_ENGINE": "1"},
}
CODEGRAPH_DROPIN_TASK = "Install the CodeGraph engine resource-control drop-in"
# Host paths become named placeholders: the snapshot pins the unit's shape and
# the semantic tests pin each path. Longer paths come first so no prefix wins.
SNAPSHOT_PATHS = (
    ("/run/codegraph/cg-engine.sock", "<engine-socket>"),
    ("/etc/codegraph/gitconfig", "<engine-git-config>"),
    ("/opt/codegraph/bin", "<engine-install-dir>"),
    ("/var/lib/codegraph", "<engine-home>"),
    (f"{UNIT_OWNER_HOME}/.lody", "<owner-lody-dir>"),
    (UNIT_STORAGE_ROOT, "<lody-storage-root>"),
)
SNAPSHOT_LAUNCHER = "<managed-codegraph-launcher>"
DROPIN_VARIABLES = (
    "agent_tools_codegraph_daemon_cpu_weight",
    "agent_tools_codegraph_daemon_cpu_quota",
    "agent_tools_codegraph_daemon_nofile_limit",
    "agent_tools_codegraph_daemon_memory_high",
    "agent_tools_codegraph_daemon_memory_max",
    "agent_tools_codegraph_daemon_memory_swap_max",
)
# Each case is (weight, quota, nofile, memory high, memory max, swap max);
# ``None`` keeps the role default.
type DropinLimits = tuple[object, object, object, object, object, object]
DROPIN_LIMITS: dict[str, DropinLimits | None] = {
    "default": None,
    "tuned": (50, "200%", 512, "4G", "6G", "1G"),
    "idle-unquoted": ("idle", "", None, None, None, None),
    "unset": ("", "", "", "", "", ""),
    "nofile-only-unset": (None, None, "", None, None, None),
    "memory-ceiling-only": (None, None, None, "", "80%", None),
    # A swap control can be omitted on its own, set to infinity, or handed a
    # numeric zero. The last case matters because zero is falsy in Python but
    # must still render `MemorySwapMax=0`.
    "swap-unset": (None, None, None, None, None, ""),
    "swap-infinity": (None, None, None, None, None, "infinity"),
    "swap-numeric-zero": (None, None, None, None, None, 0),
}
SUPPORTED_ARCHITECTURES = ("x86_64", "aarch64")
CLIENT_VARIABLES: dict[str, object] = {
    "ansible_env": {"HOME": "/home/operator"},
    "agent_tools_codegraph_launcher_path": "/home/operator/.local/bin/codegraph-mcp",
    "agent_tools_playwright_wrapper_path": (
        "/home/operator/.local/bin/playwright-mcp-podman"
    ),
}


def _tasks() -> list[YamlTask]:
    """Return the agent_tools task catalogue."""
    return load_yaml_tasks(AGENT_TOOLS_TASKS)


def _codegraph_entry(task: YamlTask) -> dict[str, object]:
    """Return the CodeGraph loop entry of one client configuration task."""
    loop = typ.cast("list[dict[str, object]]", task["loop"])
    return next(item for item in loop if item.get("name") == "codegraph")


def _rendered_client_entry(
    client: str, variables: dict[str, object] | None = None
) -> dict[str, object]:
    """Return the rendered CodeGraph entry for one client configuration task."""
    task = find_yaml_task(_tasks(), CODEGRAPH_CLIENT_TASKS[client])
    return {
        key: render(value, variables or CLIENT_VARIABLES)
        for key, value in _codegraph_entry(task).items()
    }


def _rendered_codewhale_entry(
    variables: dict[str, object] | None = None,
) -> dict[str, object]:
    """Return the rendered CodeGraph entry of the canonical CodeWhale inventory."""
    scope = variables or CLIENT_VARIABLES
    return {
        key: render(value, scope) for key, value in CODEWHALE_CODEGRAPH_ENTRY.items()
    }


def _rendered_mcp_cli_entry(
    variables: dict[str, object] | None = None,
) -> dict[str, object]:
    """Return the rendered CodeGraph entry configured by the mcp CLI role."""
    defaults = load_yaml_mapping(MCP_CLI_DEFAULTS)
    servers = typ.cast("dict[str, dict[str, object]]", defaults["mcp_cli_servers"])
    entry = servers["codegraph"]
    scope = variables or CLIENT_VARIABLES
    # The site maps the shared launcher path onto the role's own variable.
    scope = {
        **scope,
        "mcp_cli_codegraph_launcher_path": scope["agent_tools_codegraph_launcher_path"],
    }
    return {key: render(value, scope) for key, value in entry.items()}


def _rendered_entries(
    variables: dict[str, object] | None = None,
) -> dict[str, dict[str, object]]:
    """Return every managed CodeGraph client entry."""
    render_variables = variables or CLIENT_VARIABLES
    entries = {
        client: _rendered_client_entry(client, render_variables)
        for client in sorted(CODEGRAPH_CLIENT_TASKS)
    }
    entries[CODEWHALE_CLIENT] = _rendered_codewhale_entry(render_variables)
    entries["mcp-cli"] = _rendered_mcp_cli_entry(render_variables)
    return entries


def _entry_env(entry: dict[str, object]) -> dict[str, str]:
    """Return the environment mapping of a rendered client entry."""
    env = entry.get("env", entry.get("envs", {}))
    assert isinstance(env, dict), f"client entry environment must be a mapping: {env!r}"
    return typ.cast("dict[str, str]", env)


def _rendered_dropin(limits: DropinLimits | None) -> str:
    """Return the resource-control drop-in for *limits* or the role defaults."""
    defaults = load_yaml_mapping(AGENT_TOOLS_DEFAULTS)
    values = limits or (None,) * len(DROPIN_VARIABLES)
    variables = {
        name: defaults[name] if value is None else value
        for name, value in zip(DROPIN_VARIABLES, values, strict=True)
    }
    copy_args = task_value(CODEGRAPH_DROPIN_TASK, "ansible.builtin.copy")
    return normalized(render(copy_args["content"], variables))


def _placeholders(text: str) -> str:
    """Replace the fixed host paths in *text* with their snapshot names."""
    for path, placeholder in SNAPSHOT_PATHS:
        text = text.replace(path, placeholder)
    return text


def _projection() -> dict[str, str]:
    """Return the stable rendered projection pinned by the snapshot."""
    projection: dict[str, str] = {}
    for client, entry in _rendered_entries().items():
        normalized_entry = dict(entry)
        for command_key in ("command", "cmd"):
            if command_key in normalized_entry:
                normalized_entry[command_key] = SNAPSHOT_LAUNCHER
        projection[f"managed/{client}"] = json.dumps(
            normalized_entry, indent=2, sort_keys=True
        )
    for architecture in SUPPORTED_ARCHITECTURES:
        projection[f"unit/{architecture}"] = _placeholders(rendered_unit(architecture))
    projection["unit/x86_64-without-shared-storage"] = _placeholders(
        rendered_unit("x86_64", shared_storage=False)
    )
    projection["unit/no-excludes"] = _placeholders(
        rendered_unit("x86_64", exclude_dirs=[])
    )
    for name, limits in DROPIN_LIMITS.items():
        projection[f"dropin/{name}"] = _rendered_dropin(limits)
    return projection


def test_codegraph_rendered_artefacts_match_snapshot(
    snapshot: SnapshotAssertion,
) -> None:
    """Pin the rendered CodeGraph client entries, engine unit, and drop-in."""
    assert _projection() == snapshot, (
        "the rendered CodeGraph client entries, engine system unit, and "
        "resource-control drop-in must match the approved snapshot"
    )


def test_codegraph_client_entries_use_the_shared_managed_launcher() -> None:
    """Require every client to use the shared managed launcher.

    Every configured client must point to the absolute launcher installed under
    the operator's home and request the resident engine. The test passes when
    all rendered entries have the same command, fixed engine mode and no bare
    upstream executable.

    """
    entries = _rendered_entries()
    expected_launcher = "/home/operator/.local/bin/codegraph-mcp"
    for client in sorted(entries):
        entry = entries[client]
        command = entry.get("command", entry.get("cmd"))
        assert command == expected_launcher, (
            f"{client} must use the shared absolute launcher; got {entry!r}"
        )
        assert command != "codegraph-mcp", (
            f"{client} must not resolve a bare upstream command"
        )
        assert _entry_env(entry) == {"CODEGRAPH_ENGINE": "1"}, (
            f"{client} must request the resident CodeGraph engine; got {entry!r}"
        )


def test_codegraph_launcher_path_override_reaches_every_client() -> None:
    """Every client catalogue must honour one non-default launcher setting."""
    override = "/opt/managed tools/codegraph-mcp"
    variables = {
        **CLIENT_VARIABLES,
        "agent_tools_codegraph_launcher_path": override,
    }
    entries = _rendered_entries(variables)

    for client, entry in entries.items():
        command = entry.get("command", entry.get("cmd"))
        assert command == override, f"{client} ignored the shared path override"


def test_codegraph_unit_selects_a_supported_binary() -> None:
    """Require the rendered unit to launch the staged binary of each host.

    The test passes when the unit rendered for ``x86_64`` and ``aarch64`` runs
    the matching binary from the root-owned install directory, in serve mode,
    on the fixed socket the managed launcher checks.

    """
    for architecture, suffix in (("x86_64", "x64"), ("aarch64", "arm64")):
        unit = rendered_unit(architecture)
        expected_exec = [
            f"/opt/codegraph/bin/codegraph-server-linux-{suffix}",
            "--serve",
            "--socket",
            "/run/codegraph/cg-engine.sock",
        ]
        assert exec_start_arguments(unit)[: len(expected_exec)] == expected_exec, (
            f"the {architecture} unit must launch the {suffix} server; got {unit!r}"
        )


def test_codegraph_unit_isolates_the_engine_identity() -> None:
    """Require the unit to run the engine under its own UID, read-only.

    The dedicated UID is what charges inotify watches away from the owner;
    the group grants read access to the Lody tree and the runtime directory;
    and the sandbox keeps the engine from writing anywhere but its own home.
    The test passes when every isolating directive is present.

    """
    lines = rendered_unit("x86_64").splitlines()
    for directive in (
        "User=codegraph",
        "Group=lody",
        "UMask=0007",
        "RuntimeDirectory=codegraph",
        "RuntimeDirectoryMode=0750",
        "WorkingDirectory=/var/lib/codegraph",
        "Restart=always",
        "OOMPolicy=stop",
        "StartLimitIntervalSec=300",
        "StartLimitBurst=5",
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "ReadWritePaths=/var/lib/codegraph",
        "PrivateTmp=yes",
        "WantedBy=multi-user.target",
    ):
        assert directive in lines, f"the engine unit must set {directive}"


def test_codegraph_unit_keeps_the_owner_home_private() -> None:
    """Require the engine to reach the Lody tree without a grant on the home.

    With shared storage the engine must not see the owner's home at all: a
    host-side traverse ACL would let its UID open every world-readable file
    under a private home by name. The bind puts the tree back at the path the
    agents already use, read-only. The test passes when the enabled unit
    replaces the home and binds only the repository subtree, and the disabled unit
    keeps the plain read-only home.

    """
    with_shared = rendered_unit("x86_64").splitlines()
    assert "ProtectHome=tmpfs" in with_shared, (
        "the shared-storage unit must replace the owner's home"
    )
    assert (
        f"BindReadOnlyPaths={UNIT_STORAGE_ROOT}/repos:{UNIT_OWNER_HOME}/.lody/repos"
        in with_shared
    ), "the engine must see only repositories at the paths the agents use"
    assert "ProtectHome=read-only" not in with_shared, (
        "a readable home would widen the engine's access beyond the Lody tree"
    )
    without_shared = rendered_unit("x86_64", shared_storage=False).splitlines()
    assert "ProtectHome=read-only" in without_shared, (
        "without shared storage the home keeps its plain read-only view"
    )
    assert not any(line.startswith("BindReadOnlyPaths") for line in without_shared), (
        "without shared storage there is no Lody tree to bind"
    )


def test_codegraph_unit_waits_for_shared_storage_only_when_enabled() -> None:
    """Require the mount dependency to follow the shared-storage switch.

    With shared storage the engine must not start before the bind mount it
    indexes through; without it there is no mount to wait for. The test passes
    when ``RequiresMountsFor=`` names both paths only in the enabled case.

    """
    expected = f"RequiresMountsFor={UNIT_OWNER_HOME}/.lody {UNIT_STORAGE_ROOT}"
    assert expected in rendered_unit("x86_64").splitlines(), (
        "the engine must wait for the Lody bind mount and its storage root"
    )
    assert "RequiresMountsFor" not in rendered_unit("x86_64", shared_storage=False), (
        "without shared storage the unit must not wait for a mount"
    )


def test_codegraph_dropin_renders_only_the_set_resource_controls() -> None:
    """Require the drop-in to carry exactly the resource controls that are set.

    The defaults must render the CPU, descriptor and memory controls under a
    ``[Service]`` section, a tuned set must replace the values, and an empty
    string must omit its directive so systemd leaves that control unset. A
    numeric zero is not false: it must render ``MemorySwapMax=0``, the value
    that disables swap. The test passes when each rendering holds exactly the
    expected directives.

    """
    cpu = ["CPUWeight=25", "CPUQuota=800%"]
    cap = "LimitNOFILE=4096"
    memory = ["MemoryMax=32G", "MemorySwapMax=0"]
    defaults = [*cpu, cap, *memory]
    cases = {
        "default": defaults,
        "tuned": [
            "CPUWeight=50",
            "CPUQuota=200%",
            "LimitNOFILE=512",
            "MemoryHigh=4G",
            "MemoryMax=6G",
            "MemorySwapMax=1G",
        ],
        "idle-unquoted": ["CPUWeight=idle", cap, *memory],
        "unset": [],
        "nofile-only-unset": [*cpu, *memory],
        "memory-ceiling-only": [*cpu, cap, "MemoryMax=80%", "MemorySwapMax=0"],
        "swap-unset": [*cpu, cap, "MemoryMax=32G"],
        "swap-infinity": [*cpu, cap, "MemoryMax=32G", "MemorySwapMax=infinity"],
        "swap-numeric-zero": defaults,
    }
    for name, expected in cases.items():
        lines = _rendered_dropin(DROPIN_LIMITS[name]).splitlines()
        directives = [
            line for line in lines if line.startswith(("CPU", "Limit", "Memory"))
        ]
        assert "[Service]" in lines, f"the {name} drop-in needs a [Service] section"
        assert directives == expected, (
            f"the {name} drop-in must set {expected!r}; got {directives!r}"
        )
