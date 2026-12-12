"""Static contracts for the rust_crates role's pinned mcp CLI Git install.

`test_rust_crates_role.py` keeps the cargo-binstall and Weave contracts; the
mcp CLI's tagged Git install lives here so each module stays within the
repository's module-size limit.

Run with `pytest -q tests/test_rust_crates_mcp_install.py`.
"""

import typing as typ

from test_rust_crates_role import (
    RUST_CRATES_TASKS,
    _assert_install_pattern_skips_only_matching_tagged_source,
    _render_install_pattern,
    find_rust_crates_task,
)
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

# The generic install-list query stays in main.yml; the Weave-specific
# provenance query lives in weave.yml.
MCP_QUERY_TASK = "Query installed Cargo packages for pinned Git installs"


def _render_mcp_install_pattern() -> str:
    """Render the role's install-detection regex for the mcp CLI."""
    return _render_install_pattern(
        "Install the pinned mcp CLI from GitHub",
        "rust_crates_mcp_install_pattern",
    )


# Representative ``cargo install --list`` lines for the mcp CLI. Each rejected
# line isolates a way an overly broad guard could wrongly skip installation:
# wrong repository, wrong tag, a crates.io registry install, a rev-pinned
# source, a missing trailing commit hash, and another crate whose name merely
# ends in "mcp".
MCP_MATCHING_INSTALL_LINES = (
    "mcp v0.6.2 (https://github.com/avelino/mcp.git?tag=v0.6.2#abc1234):",
    "mcp v0.6.2 (https://github.com/avelino/mcp?tag=v0.6.2#abc1234):",
)

MCP_MISMATCHED_INSTALL_LINES = (
    "mcp v0.6.2 (https://github.com/SomeOtherOrg/mcp.git?tag=v0.6.2#abc1234):",
    "mcp v0.6.2 (https://github.com/avelino/mcp.git?tag=v0.6.1#abc1234):",
    "mcp v0.6.2:",
    "mcp v0.6.2 (https://github.com/avelino/mcp.git?rev=abc1234#abc1234):",
    "mcp v0.6.2 (https://github.com/avelino/mcp.git?tag=v0.6.2):",
    "other-mcp v0.6.2 (https://github.com/avelino/mcp.git?tag=v0.6.2#abc1234):",
)


def test_mcp_cli_is_installed_from_tagged_github_source() -> None:
    """Ensure the mcp CLI uses the reusable Git-tag installation module."""
    task = find_rust_crates_task("Install the pinned mcp CLI from GitHub")
    module = task_module(task, "df12.packaging.cargo_binstall")
    task_vars = typ.cast("dict[str, object]", task.get("vars"))

    expected_mcp_module = {
        "name": "mcp",
        "cargo_path": "{{ ansible_env.HOME }}/.cargo/bin/cargo",
        "git": "https://github.com/avelino/mcp.git",
        "tag": "v0.6.2",
        "locked": True,
        "force": True,
    }
    assert module == expected_mcp_module, (
        "mcp must use the module's locked, forced Git-tag installation path"
    )
    assert "v0[.]6[.]2" in str(task_vars.get("rust_crates_mcp_install_pattern")), (
        "install-detection pattern must pin the v0.6.2 version"
    )
    assert "avelino/mcp" in str(task_vars.get("rust_crates_mcp_install_pattern")), (
        "install-detection pattern must pin the avelino/mcp repository"
    )
    query_task = find_yaml_task(load_yaml_tasks(RUST_CRATES_TASKS), MCP_QUERY_TASK)
    query_command = task_module(query_task, "ansible.builtin.command")

    assert query_command.get("argv") == [
        "{{ ansible_env.HOME }}/.cargo/bin/cargo",
        "install",
        "--list",
    ], "mcp install guard requires the install list read by `cargo install --list`"
    assert query_task.get("register") == "rust_crates_installed_packages", (
        "mcp install guard inspects rust_crates_installed_packages, so its query "
        "must register that variable"
    )
    assert task.get("when") == (
        "rust_crates_installed_packages.stdout is not "
        "regex(rust_crates_mcp_install_pattern)"
    ), (
        "mcp install task must be guarded by a regex check against the queried "
        "install list so it is skipped when already installed"
    )


def test_mcp_install_pattern_skips_only_matching_tagged_source() -> None:
    """Skip reinstall only for the exact tagged mcp source; reinstall otherwise."""
    _assert_install_pattern_skips_only_matching_tagged_source(
        _render_mcp_install_pattern(),
        MCP_MATCHING_INSTALL_LINES,
        MCP_MISMATCHED_INSTALL_LINES,
        "mcp",
    )
