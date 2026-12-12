"""Regression tests for the rust_crates Ansible role.

Validates the ``rust_crates`` role's Cargo installation paths: its
unconstrained ``cargo-binstall`` loop and bootstrap, plus the tagged Git
install for Weave. These fast role-contract tests complement the mcp_cli
Molecule fixture, which exercises the Cargo mcp installation decision and
resulting executable end-to-end. The mcp CLI's own install contracts live in
``test_rust_crates_mcp_install.py``.
"""

import re
import typing as typ
from pathlib import Path

import pytest
from jinja2 import Environment
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks, task_module
from weave_pin import WEAVE_PIN

REPO_ROOT = Path(__file__).resolve().parents[1]
RUST_CRATES_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/rust_crates/tasks/main.yml"
)
WEAVE_TASKS = RUST_CRATES_TASKS.with_name("weave.yml")


def rust_crate_install_task() -> YamlTask:
    """Return the structured Cargo crate installation task."""
    return find_yaml_task(
        load_yaml_tasks(RUST_CRATES_TASKS),
        "Install Rust crates via cargo-binstall",
    )


def find_rust_crates_task(task_name: str) -> YamlTask:
    """Return the named rust_crates role task."""
    return find_yaml_task(
        load_yaml_tasks(RUST_CRATES_TASKS) + load_yaml_tasks(WEAVE_TASKS), task_name
    )


# The generic install-list query lives in main.yml; the Weave-specific
# provenance query lives in weave.yml and reads the canonical root.
WEAVE_QUERY_TASK = "Query Weave installation provenance at the canonical Cargo root"


def _render_install_pattern(task_name: str, variable: str, item: str = "") -> str:
    """Render a role install-detection regex from its Jinja source."""
    task = find_rust_crates_task(task_name)
    task_vars = typ.cast("dict[str, object]", task.get("vars"))
    template = str(task_vars.get(variable))
    # The rendered value is a regex, not HTML, so escaping is immaterial;
    # autoescape is enabled only to satisfy the S701 lint rule.
    return (
        Environment(autoescape=True)
        .from_string(template)
        .render(item=item, rust_crates_weave_version=WEAVE_PIN)
    )


def _render_weave_install_pattern(item: str) -> str:
    """Render the role's install-detection regex for one Weave crate."""
    return _render_install_pattern(
        "Install pinned Weave crates from GitHub",
        "rust_crates_weave_install_pattern",
        item,
    )


def _assert_weave_install_decision_reporting() -> None:
    """Verify Weave decision diagnostics match the install guard."""
    decision_task = find_rust_crates_task("Report Weave crate install decision")
    decision_debug = task_module(decision_task, "ansible.builtin.debug")
    decision_vars = typ.cast("dict[str, object]", decision_task.get("vars"))
    install_task = find_rust_crates_task("Install pinned Weave crates from GitHub")
    install_vars = typ.cast("dict[str, object]", install_task.get("vars"))

    assert decision_task.get("loop") == ["weave-cli", "weave-driver"], (
        "Weave decision reporting must cover both source-aware install gates"
    )
    assert decision_debug.get("verbosity") == 1, (
        "Weave decision reporting must stay opt-in at verbose log levels"
    )
    decision_message = str(decision_debug.get("msg"))
    normalized_decision_message = " ".join(decision_message.split())
    assert "{{ item }}" in decision_message, (
        "Weave decision reporting must identify the crate"
    )
    # Pin the branch order, not just the presence of both outcome strings.
    # The guard is true when the queried list does *not* show the pinned
    # tagged source, so the true branch must be the install outcome; swapping
    # the arguments would invert every reported decision.
    assert (
        "| ternary('install tagged Git source', 'keep installed tagged Git source')"
        in normalized_decision_message
    ), "Weave decision reporting must map the unmatched guard to the install outcome"
    assert str(install_task.get("when")) in normalized_decision_message, (
        "Weave decision reporting must match the install guard"
    )
    assert decision_vars.get("rust_crates_weave_install_pattern") == install_vars.get(
        "rust_crates_weave_install_pattern"
    ), "Weave decision reporting must use the install guard pattern"
    assert "rust_crates_installed_packages.stdout }}" not in decision_message, (
        "Weave decision reporting must not interpolate the complete package list"
    )


def _assert_install_pattern_skips_only_matching_tagged_source(
    pattern: str,
    matching_lines: tuple[str, ...],
    mismatched_lines: tuple[str, ...],
    crate_name: str,
) -> None:
    """Assert an install pattern recognises only the tagged crate source."""
    matcher = re.compile(pattern)

    for line in matching_lines:
        assert matcher.search(line), (
            "install guard must recognise the tagged "
            f"{crate_name} source as installed and skip reinstall: {line!r}"
        )

    for line in mismatched_lines:
        assert not matcher.search(line), (
            "install guard must treat a mismatched source as not installed and "
            f"trigger reinstall: {line!r}"
        )


@pytest.fixture
def crates() -> list[str]:
    """Return the crates installed by the rust_crates role."""
    return installed_crates()


def installed_crates() -> list[str]:
    """Return the crates installed by the rust_crates role."""
    task = rust_crate_install_task()
    module_args = next(
        value
        for key, value in task.items()
        if key.endswith("cargo_binstall") and isinstance(value, dict)
    )
    crates = module_args.get("names")
    assert isinstance(crates, list), "Rust crate install task must list crate names"
    assert all(isinstance(crate, str) for crate in crates), (
        "Rust crate install task loop entries must be crate names"
    )
    return typ.cast("list[str]", crates)


@pytest.mark.parametrize(
    ("expected_crate", "message"),
    [
        ("git-delta", "rust_crates must install git-delta"),
        ("srgn", "rust_crates must install srgn"),
        ("eza", "rust_crates must install eza"),
        ("hyperfine", "rust_crates must install hyperfine"),
        ("flamegraph", "rust_crates must install flamegraph"),
        ("inferno", "rust_crates must install inferno"),
        ("merman-cli", "rust_crates must install merman-cli"),
    ],
)
def test_rust_crates_include_tools_unavailable_from_rocky10_dnf(
    crates: list[str],
    expected_crate: str,
    message: str,
) -> None:
    """Ensure requested Cargo tools are installed on managed hosts."""
    assert expected_crate in crates, message


def test_rust_crates_exclude_shellcheck(crates: list[str]) -> None:
    """Ensure ShellCheck is not installed via cargo-binstall.

    ShellCheck is not a Rust crate, so it must not drift into the
    cargo-binstall loop; the ``shellcheck`` role installs a pinned upstream
    binary release instead.
    """
    assert "shellcheck" not in crates, (
        "rust_crates must not install shellcheck via cargo-binstall"
    )


def test_rust_crates_exclude_agent_browser(crates: list[str]) -> None:
    """Verify agent-browser remains under the Bun package role's ownership.

    Parameters
    ----------
    crates : list of str
        Crate names declared in the cargo-binstall installation loop.

    Notes
    -----
    The test completes without returning a value. It confirms the Rust crate
    loop excludes agent-browser because ``node_packages`` owns its pinned Bun
    installation.
    """
    assert "agent-browser" not in crates, (
        "rust_crates must not install agent-browser; node_packages owns it"
    )


def test_rust_crates_remove_legacy_agent_browser_installation() -> None:
    """Verify the role removes its previously managed Cargo package.

    Notes
    -----
    The test completes without returning a value. It confirms the migration
    uses the Cargo module's absent state and the managed user's Cargo
    executable, preserving Cargo metadata integrity.
    """
    task = find_rust_crates_task("Remove legacy Cargo agent-browser installation")
    arguments = task_module(task, "df12.packaging.cargo_binstall")

    assert arguments["name"] == "agent-browser", (
        "the migration must target the Cargo-installed agent-browser package"
    )
    assert arguments["state"] == "absent", (
        "the migration must remove the legacy Cargo package idempotently"
    )
    assert arguments["cargo_path"] == "{{ ansible_env.HOME }}/.cargo/bin/cargo", (
        "the migration must use the managed user's Cargo executable"
    )


def test_cargo_binstall_crates_do_not_pin_versions(crates: list[str]) -> None:
    """Ensure registry-installed Rust tools follow their current releases."""
    assert all("@" not in crate for crate in crates), (
        "cargo-binstall loop entries must not include version constraints"
    )


def test_weave_crates_are_installed_from_tagged_github_source() -> None:
    """Ensure both Weave executables come from the requested Git tag."""
    query_task = find_yaml_task(load_yaml_tasks(WEAVE_TASKS), WEAVE_QUERY_TASK)
    query_command = task_module(query_task, "ansible.builtin.command")
    task = find_rust_crates_task("Install pinned Weave crates from GitHub")
    command = task_module(task, "ansible.builtin.command")
    task_vars = typ.cast("dict[str, object]", task.get("vars"))

    assert query_command.get("argv") == [
        "{{ ansible_env.HOME }}/.cargo/bin/cargo",
        "install",
        "--list",
        "--root",
        "{{ ansible_env.HOME }}/.cargo",
    ], (
        "Weave provenance query must run `cargo install --list --root "
        "$HOME/.cargo` so the guard reads the root the install writes to"
    )
    assert query_task.get("register") == "rust_crates_weave_installed_packages", (
        "Weave provenance query must register rust_crates_weave_installed_packages, "
        "the variable the Weave install guard inspects"
    )
    assert query_task.get("check_mode") is False, (
        "Weave provenance query must run even in check mode (check_mode: false) so "
        "a dry run still reports installed provenance"
    )
    assert query_task.get("changed_when") is False, (
        "Weave provenance query must be read-only (changed_when: false)"
    )

    _assert_weave_install_decision_reporting()

    expected_weave_install_argv = [
        "{{ ansible_env.HOME }}/.cargo/bin/cargo",
        "install",
        "--git",
        "https://github.com/Ataraxy-Labs/weave.git",
        "--tag",
        "v{{ rust_crates_weave_version }}",
        "--locked",
        "--force",
        "--root",
        "{{ ansible_env.HOME }}/.cargo",
        "{{ item }}",
    ]
    assert command.get("argv") == expected_weave_install_argv, (
        "Weave install task must run a locked, forced `cargo install --git ... "
        f"--tag v{WEAVE_PIN} --force` against the Ataraxy-Labs/weave repository so a "
        "wrong-source binary is actually replaced when the guard reinstalls"
    )
    assert task.get("loop") == ["weave-cli", "weave-driver"], (
        "Weave install task must loop over both weave-cli and weave-driver"
    )
    assert "rust_crates_weave_version" in str(
        task_vars.get("rust_crates_weave_install_pattern")
    ), "install-detection pattern must derive from the single Weave pin"
    assert "Ataraxy-Labs/weave" in str(
        task_vars.get("rust_crates_weave_install_pattern")
    ), "install-detection pattern must pin the Ataraxy-Labs/weave repository"
    assert str(task.get("when")).startswith(
        "rust_crates_weave_installed_packages.stdout is not "
        "regex(rust_crates_weave_install_pattern)"
    ), "Weave must retain its source-aware guard alongside executable checks"


# Representative ``cargo install --list`` lines the guard must treat as an
# already-installed match (so installation is skipped). The ``.git`` suffix is
# optional in cargo's recorded source URL.
WEAVE_MATCHING_INSTALL_LINES = (
    f"weave-cli v{WEAVE_PIN} (https://github.com/Ataraxy-Labs/weave.git?tag=v{WEAVE_PIN}#abc1234):",
    f"weave-cli v{WEAVE_PIN} (https://github.com/Ataraxy-Labs/weave?tag=v{WEAVE_PIN}#abc1234):",
)

# Lines the guard must reject (so installation is triggered). Each isolates a
# way a malformed or overly broad pattern could wrongly skip installation:
# wrong repository, wrong tag, a crates.io registry install, a rev-pinned
# source, and a missing trailing commit hash.
WEAVE_MISMATCHED_INSTALL_LINES = (
    f"weave-cli v{WEAVE_PIN} (https://github.com/SomeOtherOrg/weave.git?tag=v{WEAVE_PIN}#abc1234):",
    f"weave-cli v{WEAVE_PIN} (https://github.com/Ataraxy-Labs/weave.git?tag=v0.3.7#abc1234):",
    f"weave-cli v{WEAVE_PIN}:",
    f"weave-cli v{WEAVE_PIN} (https://github.com/Ataraxy-Labs/weave.git?rev=abc1234#abc1234):",
    f"weave-cli v{WEAVE_PIN} (https://github.com/Ataraxy-Labs/weave.git?tag=v{WEAVE_PIN}):",
)


def test_weave_install_pattern_skips_only_matching_tagged_source() -> None:
    """Skip reinstall only for the exact tagged weave source; reinstall otherwise."""
    _assert_install_pattern_skips_only_matching_tagged_source(
        _render_weave_install_pattern("weave-cli"),
        WEAVE_MATCHING_INSTALL_LINES,
        WEAVE_MISMATCHED_INSTALL_LINES,
        "weave-cli",
    )


def test_weave_install_pattern_is_anchored_to_the_crate_name() -> None:
    """Anchor the rendered pattern to its own crate name, not another crate's."""
    driver = re.compile(_render_weave_install_pattern("weave-driver"))

    assert driver.search(
        f"weave-driver v{WEAVE_PIN} "
        f"(https://github.com/Ataraxy-Labs/weave.git?tag=v{WEAVE_PIN}#abc1234):"
    ), "weave-driver guard must match its own correctly tagged install line"
    assert not driver.search(WEAVE_MATCHING_INSTALL_LINES[0]), (
        "weave-driver guard must not be satisfied by a weave-cli install line"
    )


def test_cargo_binstall_check_uses_canonical_install_path() -> None:
    """Ensure cargo-binstall detection does not depend on PATH."""
    task = find_rust_crates_task("Check if cargo-binstall is installed")
    stat_config = task_module(task, "ansible.builtin.stat")

    assert (
        stat_config.get("path") == "{{ ansible_env.HOME }}/.cargo/bin/cargo-binstall"
    ), (
        "cargo-binstall detection must use its canonical Cargo path; "
        f"got {stat_config.get('path')!r}"
    )
    assert task.get("register") == "rust_crates_cargo_binstall_check", (
        "cargo-binstall detection must register its stat result; "
        f"got {task.get('register')!r}"
    )


def test_cargo_binstall_bootstrap_has_no_version_constraint() -> None:
    """Install cargo-binstall without selecting a specific release."""
    task = find_rust_crates_task("Install cargo-binstall via Cargo")
    command = task_module(task, "ansible.builtin.command")

    assert command.get("argv") == [
        "{{ ansible_env.HOME }}/.cargo/bin/cargo",
        "install",
        "--locked",
        "cargo-binstall",
    ], (
        "cargo-binstall bootstrap must use the expected argv, "
        f"got {command.get('argv')!r}"
    )
    assert task.get("when") == "not rust_crates_cargo_binstall_check.stat.exists", (
        "cargo-binstall bootstrap must be guarded by the canonical stat result; "
        f"got {task.get('when')!r}"
    )
    assert task.get("changed_when") is True, (
        "cargo-binstall bootstrap must report changed after installation; "
        f"got {task.get('changed_when')!r}"
    )
