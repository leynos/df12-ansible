"""Contract tests for the hardened tool-installer flows.

These verify the structural guarantees added to the ``rustup``,
``node_packages``, ``uv_tools``, and ``infra_tools`` installers without
executing the roles (Molecule stubs the real binaries, so the download paths are
not exercised end to end):

- presence checks ``stat`` the exact user-scoped binary instead of probing PATH;
- downloads are pinned to a version and verified against a checksum committed in
  role defaults for integrity, with an assertion that fails loudly on an
  architecture that has no pinned build;
- architecture names are normalised to each project's release convention; and
- every download lands in a temporary file or directory that an ``always``
  section removes, with the whole flow gated on the installation decision.
"""

from __future__ import annotations

import dataclasses
import re
import typing as typ
from pathlib import Path

import pytest
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLES = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles"

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
RUSTUP_CARGO_STAT_GUARD = (
    "not (rustup_cargo_exists.stat.exists | default(false) and "
    "rustup_cargo_exists.stat.isreg | default(false) and "
    "rustup_cargo_exists.stat.executable | default(false))"
)
RUSTUP_INSTALL_WHEN = ["not ansible_check_mode", RUSTUP_CARGO_STAT_GUARD]


def _task(role: str, name: str) -> YamlTask:
    """Return the named task from *role*, recursing into block sections."""
    return find_yaml_task(load_yaml_tasks(ROLES / role / "tasks/main.yml"), name)


def _assert_stat_gate(
    role: str, task_name: str, expected_path: str, expected_register: str
) -> None:
    """Assert a named installation gate stats and registers its binary."""
    task = _task(role, task_name)
    assert "ansible.builtin.command" not in task, "Assertion condition failed"
    assert task_module(task, "ansible.builtin.stat").get("path") == expected_path, (
        "Assertion condition failed"
    )
    assert task.get("register") == expected_register, "Assertion condition failed"


def _assert_version_reinstall_gate(
    check_task_name: str,
    expected_command: str,
    install_contract: tuple[str, str, str],
) -> None:
    """Assert a version check re-runs installation after a pin change."""
    install_task_name, expected_register, pinned_version_variable = install_contract
    check = _task("infra_tools", check_task_name)
    assert (
        task_module(check, "ansible.builtin.command").get("cmd") == expected_command
    ), "Assertion condition failed"
    assert check.get("register") == expected_register, "Assertion condition failed"
    block = _task("infra_tools", install_task_name)
    when = str(block.get("when"))
    # Missing output and an older version must both re-trigger installation.
    assert f"{pinned_version_variable} not in" in when, "Assertion condition failed"
    assert f"{expected_register}.stdout" in when, "Assertion condition failed"


def _defaults(role: str) -> dict[str, object]:
    """Return the role's parsed ``defaults/main.yml`` mapping."""
    return load_yaml_mapping(ROLES / role / "defaults/main.yml")


def _always_task(block: YamlTask, name: str) -> YamlTask:
    """Return the named task from the ``always`` section of *block*."""
    always = typ.cast("list[YamlTask]", block.get("always") or [])
    match = next((task for task in always if task.get("name") == name), None)
    assert match is not None, f"expected always-block task {name!r}"
    return match


def _assert_pinned_version(role: str, key: str) -> None:
    """Assert a role default pins a concrete version string."""
    value = _defaults(role)[key]
    assert isinstance(value, str) and VERSION_RE.match(value), (
        f"{key} must pin a concrete version, got {value!r}"
    )


def _assert_committed_checksums(role: str, key: str) -> None:
    """Assert a role default maps each architecture to a sha256 digest."""
    checksums = typ.cast("dict[str, object]", _defaults(role)[key])
    assert checksums, f"{key} must commit per-architecture checksums"
    for arch, value in checksums.items():
        assert SHA256_RE.match(str(value)), (
            f"{key}[{arch}] must be a committed sha256 digest, got {value!r}"
        )


def _assert_arch_guard(role: str, name: str, checksum_var: str) -> None:
    """Assert *name* fails the play when no pinned build exists for the arch."""
    that = typ.cast(
        "list[str]", task_module(_task(role, name), "ansible.builtin.assert")["that"]
    )
    assert any(checksum_var in clause and "length" in clause for clause in that), (
        f"{name} must assert {checksum_var} is non-empty before installing"
    )


# --- rustup ---------------------------------------------------------------


def test_rustup_gate_stats_user_scoped_cargo() -> None:
    """The cargo gate stats the install path rather than probing PATH."""
    task = _task("rustup", "Check whether the user-scoped cargo binary exists")
    assert "ansible.builtin.command" not in task, (
        "cargo gate must not use ansible.builtin.command; stat the binary instead"
    )
    assert "ansible.builtin.shell" not in task, (
        "cargo gate must not use ansible.builtin.shell; stat the binary instead"
    )
    stat_config = task_module(task, "ansible.builtin.stat")
    assert stat_config.get("path") == ("{{ rustup_cargo_home }}/.cargo/bin/cargo"), (
        "cargo gate must stat {{ rustup_cargo_home }}/.cargo/bin/cargo"
    )
    assert stat_config.get("follow") is True, (
        "cargo gate must follow symlinks before checking file type and executability"
    )
    assert task.get("register") == "rustup_cargo_exists", (
        "cargo gate must register its result as rustup_cargo_exists"
    )


def test_rustup_install_uses_committed_checksum_and_cleans_up() -> None:
    """Rustup installs a pinned rustup-init verified by a committed checksum."""
    _assert_pinned_checksummed_install(
        "rustup",
        InstallerSpec(
            block_task_name="Install rustup from a pinned, checksummed rustup-init",
            when_condition=RUSTUP_INSTALL_WHEN,
            arch_guard_name=(
                "Assert a pinned rustup-init build exists for this architecture"
            ),
            checksum_var="rustup_init_checksum",
            download_task_name="Download and verify the pinned rustup-init",
            download_url_var="rustup_init_download_url",
            cleanup_task_name="Remove the rustup-init download directory",
        ),
    )
    created = _task("rustup", "Create a temporary directory for rustup-init")
    assert (
        task_module(created, "ansible.builtin.tempfile").get("state") == "directory"
    ), "Assertion condition failed"


@dataclasses.dataclass(frozen=True, slots=True)
class InstallerSpec:
    """Parameters that describe a pinned-checksummed-cleanup installer block."""

    block_task_name: str
    when_condition: object
    arch_guard_name: str
    checksum_var: str
    download_task_name: str
    download_url_var: str
    cleanup_task_name: str


@dataclasses.dataclass(frozen=True, slots=True)
class DefaultsSpec:
    """Parameters for asserting a pinned defaults block with a Rust-target arch map."""

    version_key: str
    target_map_key: str
    target_map: dict[str, str]
    checksums_key: str
    download_url_key: str
    expected_url_fragment: str
    legacy_url_fragment: str


def _assert_pinned_checksummed_install(role: str, spec: InstallerSpec) -> YamlTask:
    """Assert the standard install pattern and return its task."""
    block = _task(role, spec.block_task_name)
    assert block.get("when") == spec.when_condition, "Assertion condition failed"
    _assert_arch_guard(role, spec.arch_guard_name, spec.checksum_var)
    download = _task(role, spec.download_task_name)
    get_url = task_module(download, "ansible.builtin.get_url")
    assert get_url.get("url") == "{{ " + spec.download_url_var + " }}", (
        "Assertion condition failed"
    )
    assert get_url.get("checksum") == "{{ " + spec.checksum_var + " }}", (
        "Assertion condition failed"
    )
    cleanup = _always_task(block, spec.cleanup_task_name)
    assert task_module(cleanup, "ansible.builtin.file").get("state") == "absent", (
        "Assertion condition failed"
    )
    return block


def _assert_pinned_defaults_with_target_map(role: str, spec: DefaultsSpec) -> None:
    """Assert version, target map, checksums, and URL safety for a pinned defaults block."""
    _assert_pinned_version(role, spec.version_key)
    assert _defaults(role)[spec.target_map_key] == spec.target_map, (
        "Assertion condition failed"
    )
    _assert_committed_checksums(role, spec.checksums_key)
    url = str(_defaults(role)[spec.download_url_key])
    assert spec.expected_url_fragment in url, "Assertion condition failed"
    assert spec.legacy_url_fragment not in url, "Assertion condition failed"


# --- rustup + uv_tools: pinned defaults (parametrised) --------------------

_PINNED_DEFAULTS_CASES = [
    pytest.param(
        "rustup",
        DefaultsSpec(
            version_key="rustup_init_version",
            target_map_key="rustup_init_target_map",
            target_map={
                "x86_64": "x86_64-unknown-linux-gnu",
                "aarch64": "aarch64-unknown-linux-gnu",
            },
            checksums_key="rustup_init_checksums",
            download_url_key="rustup_init_download_url",
            expected_url_fragment="static.rust-lang.org/rustup",
            legacy_url_fragment="sh.rustup.rs",
        ),
        id="rustup",
    ),
    pytest.param(
        "uv_tools",
        DefaultsSpec(
            version_key="uv_tools_uv_version",
            target_map_key="uv_tools_uv_target_map",
            target_map={
                "x86_64": "x86_64-unknown-linux-gnu",
                "aarch64": "aarch64-unknown-linux-gnu",
            },
            checksums_key="uv_tools_uv_checksums",
            download_url_key="uv_tools_uv_download_url",
            expected_url_fragment="github.com/astral-sh/uv/releases",
            legacy_url_fragment="astral.sh/uv/install.sh",
        ),
        id="uv",
    ),
]


@pytest.mark.parametrize(("role", "spec"), _PINNED_DEFAULTS_CASES)
def test_defaults_pin_version_target_and_checksums(
    role: str, spec: DefaultsSpec
) -> None:
    """Defaults pin the tool version, Rust target-architecture map, and checksums."""
    _assert_pinned_defaults_with_target_map(role, spec)


# --- node_packages / bun  and  infra_tools / TFLint  (parametrised) --------

_CHECKSUMMED_INSTALL_CASES = [
    pytest.param(
        "node_packages",
        InstallerSpec(
            block_task_name="Install bun from a pinned, checksummed release",
            when_condition="node_packages_bun_should_install | bool and not ansible_check_mode",
            arch_guard_name="Assert a pinned bun build exists for this architecture",
            checksum_var="node_packages_bun_checksum",
            download_task_name="Download and verify the pinned bun archive",
            download_url_var="node_packages_bun_download_url",
            cleanup_task_name="Remove the bun download directory",
        ),
        id="bun",
    ),
    pytest.param(
        "infra_tools",
        InstallerSpec(
            block_task_name="Install TFLint from a pinned, checksummed release",
            when_condition=[
                "not ansible_check_mode",
                (
                    "infra_tools_tflint_version not in "
                    "(infra_tools_tflint_check.stdout | default(''))"
                ),
            ],
            arch_guard_name="Assert a pinned TFLint build exists for this architecture",
            checksum_var="infra_tools_tflint_checksum",
            download_task_name="Download and verify the pinned TFLint archive",
            download_url_var="infra_tools_tflint_download_url",
            cleanup_task_name="Remove the TFLint download directory",
        ),
        id="tflint",
    ),
]


@pytest.mark.parametrize(("role", "spec"), _CHECKSUMMED_INSTALL_CASES)
def test_installer_uses_committed_checksum_and_cleans_up(
    role: str, spec: InstallerSpec
) -> None:
    """Installer fetches a pinned archive, verifies its checksum, and cleans up."""
    _assert_pinned_checksummed_install(role, spec)


# --- node_packages / bun --------------------------------------------------


@pytest.mark.parametrize(
    ("role", "task_name", "expected_path", "expected_register"),
    [
        pytest.param(
            "node_packages",
            "Check whether the user-scoped bun binary exists",
            "{{ ansible_env.HOME }}/.bun/bin/bun",
            "node_packages_bun_check",
            id="bun",
        ),
        pytest.param(
            "uv_tools",
            "Check whether the configured uv binary exists",
            "{{ uv_tools_uv_path }}",
            "uv_tools_uv_check",
            id="uv",
        ),
    ],
)
def test_user_scoped_binary_gates_use_stat(
    role: str, task_name: str, expected_path: str, expected_register: str
) -> None:
    """User-scoped binary gates must stat the downstream binary path."""
    _assert_stat_gate(role, task_name, expected_path, expected_register)


def test_bun_defaults_pin_version_arch_and_checksums() -> None:
    """Bun's version, architecture map, and checksums are pinned in defaults."""
    _assert_pinned_version("node_packages", "node_packages_bun_version")
    assert _defaults("node_packages")["node_packages_bun_arch_map"] == {
        "x86_64": "x64",
        "aarch64": "aarch64",
    }, "Assertion condition failed"
    _assert_committed_checksums("node_packages", "node_packages_bun_checksums")
    url = str(_defaults("node_packages")["node_packages_bun_download_url"])
    assert "github.com/oven-sh/bun/releases" in url, "Assertion condition failed"
    assert "bun.sh/install" not in url, "Assertion condition failed"


# --- uv_tools / uv --------------------------------------------------------


def test_uv_install_uses_committed_checksum_and_keeps_uvx() -> None:
    """The uv install verifies a committed checksum and keeps uvx."""
    _assert_pinned_checksummed_install(
        "uv_tools",
        InstallerSpec(
            block_task_name="Install uv from a pinned, checksummed release",
            when_condition="uv_tools_uv_should_install | bool",
            arch_guard_name="Assert a pinned uv build exists for this architecture",
            checksum_var="uv_tools_uv_checksum",
            download_task_name="Download and verify the pinned uv archive",
            download_url_var="uv_tools_uv_download_url",
            cleanup_task_name="Remove the uv download directory",
        ),
    )
    install = _task("uv_tools", "Install the uv and uvx binaries")
    assert "--strip-components=1" in typ.cast(
        "list[str]", task_module(install, "ansible.builtin.unarchive").get("extra_opts")
    ), "Assertion condition failed"
