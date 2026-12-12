"""Test Cargo package state and install command contracts."""

from __future__ import annotations

import dataclasses as dc

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as cargo_metadata,
)
from ansible_collections.df12.packaging.plugins.module_utils import cargo_package_state
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    MissingBinaryModule,
    assert_equal,
    assert_is,
)


def _cargo_binstall_context(
    params: dict[str, object],
    installed_version: str | None,
    *,
    installed_git_url: str | None = None,
    installed_git_tag: str | None = None,
) -> cargo_metadata.HandlerContext:
    """Build a Cargo-binstall handler context for command-helper tests."""
    default_params: dict[str, object] = {
        "name": "cargo-nextest",
        "version": None,
        "git": None,
        "tag": None,
        "locked": False,
        "no_confirm": True,
        "force": False,
    }
    default_params.update(params)
    return cargo_metadata.HandlerContext(
        module=MissingBinaryModule(),
        params=default_params,
        cargo_bin="/usr/bin/cargo",
        env={},
        installed_version=installed_version,
        installed_git_url=installed_git_url,
        installed_git_tag=installed_git_tag,
    )


@dc.dataclass(frozen=True, slots=True)
class _InstalledPackageSatisfactionCase:
    """Inputs and expected result for one Cargo installed-state decision."""

    params: dict[str, object]
    installed_version: str | None
    installed_git_url: str | None
    installed_git_tag: str | None
    expected: bool


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _InstalledPackageSatisfactionCase(
                params={"version": "0.9.100"},
                installed_version=None,
                installed_git_url=None,
                installed_git_tag=None,
                expected=False,
            ),
            id="missing_installed_package",
        ),
        pytest.param(
            _InstalledPackageSatisfactionCase(
                params={"version": "0.9.100"},
                installed_version="0.9.100",
                installed_git_url="https://example.invalid/other.git",
                installed_git_tag="v9.9.9",
                expected=True,
            ),
            id="matching_registry_version",
        ),
        pytest.param(
            _InstalledPackageSatisfactionCase(
                params={
                    "name": "mcp",
                    "git": "https://github.com/avelino/mcp.git",
                    "tag": "v0.6.2",
                },
                installed_version="0.6.2",
                installed_git_url="https://example.invalid/mcp.git",
                installed_git_tag="v0.6.2",
                expected=False,
            ),
            id="mismatched_git_url",
        ),
        pytest.param(
            _InstalledPackageSatisfactionCase(
                params={
                    "name": "mcp",
                    "git": "https://github.com/avelino/mcp.git",
                    "tag": "v0.6.2",
                },
                installed_version="0.6.2",
                installed_git_url="https://github.com/avelino/mcp.git",
                installed_git_tag="v0.6.1",
                expected=False,
            ),
            id="alternate_git_tag",
        ),
        pytest.param(
            _InstalledPackageSatisfactionCase(
                params={
                    "name": "mcp",
                    "git": "https://github.com/avelino/mcp.git",
                    "tag": "main",
                },
                installed_version="0.6.2",
                installed_git_url="https://github.com/avelino/mcp.git",
                installed_git_tag="main",
                expected=True,
            ),
            id="matching_non_version_git_tag",
        ),
        pytest.param(
            _InstalledPackageSatisfactionCase(
                params={"version": "0.9.100", "force": True},
                installed_version="0.9.100",
                installed_git_url=None,
                installed_git_tag=None,
                expected=False,
            ),
            id="forced_matching_version",
        ),
    ],
)
def test_cargo_binstall_installed_version_satisfies_request(
    case: _InstalledPackageSatisfactionCase,
) -> None:
    """Verify present-state idempotence decisions for installed packages."""
    ctx = _cargo_binstall_context(
        case.params,
        case.installed_version,
        installed_git_url=case.installed_git_url,
        installed_git_tag=case.installed_git_tag,
    )

    assert_is(
        cargo_package_state._installed_version_satisfies_request(
            ctx, cargo_package_state._desired_version(ctx.params)
        ),
        case.expected,
        "cargo_binstall should make the expected idempotence decision",
    )


@pytest.mark.parametrize(
    ("locked", "expected_cmd"),
    [
        pytest.param(
            True,
            [
                "/usr/bin/cargo",
                "install",
                "--git",
                "https://github.com/avelino/mcp.git",
                "--tag",
                "v0.6.2",
                "--locked",
                "mcp",
            ],
            id="locked",
        ),
        pytest.param(
            False,
            [
                "/usr/bin/cargo",
                "install",
                "--git",
                "https://github.com/avelino/mcp.git",
                "--tag",
                "v0.6.2",
                "mcp",
            ],
            id="unlocked",
        ),
    ],
)
def test_cargo_binstall_builds_git_tag_install_command(
    locked: bool, expected_cmd: list[str]
) -> None:
    """Build Git-tag commands with the requested lock behaviour."""
    ctx = _cargo_binstall_context(
        {
            "name": "mcp",
            "git": "https://github.com/avelino/mcp.git",
            "tag": "v0.6.2",
            "locked": locked,
        },
        None,
    )

    target, cmd = cargo_package_state._build_present_install_command(ctx)

    assert_equal(target, "mcp", "cargo_binstall should retain the Git target")
    assert_equal(cmd, expected_cmd, "cargo_binstall should build the Git command")


@pytest.mark.parametrize(
    ("version", "no_confirm", "expected_target", "expected_cmd"),
    [
        pytest.param(
            "0.9.100",
            True,
            "cargo-nextest@0.9.100",
            [
                "/usr/bin/cargo",
                "binstall",
                "--no-confirm",
                "cargo-nextest@0.9.100",
            ],
            id="versioned_confirmed",
        ),
        pytest.param(
            None,
            False,
            "cargo-nextest",
            ["/usr/bin/cargo", "binstall", "cargo-nextest"],
            id="unversioned_unconfirmed",
        ),
    ],
)
def test_cargo_binstall_builds_registry_install_command(
    version: str | None,
    no_confirm: bool,
    expected_target: str,
    expected_cmd: list[str],
) -> None:
    """Build crates.io commands with the requested target and confirmation mode."""
    ctx = _cargo_binstall_context({"version": version, "no_confirm": no_confirm}, None)

    target, cmd = cargo_package_state._build_present_install_command(ctx)

    assert_equal(
        target, expected_target, "cargo_binstall should build the registry target"
    )
    assert_equal(cmd, expected_cmd, "cargo_binstall should build the registry command")


def test_cargo_binstall_appends_force_once_before_target() -> None:
    """Place the force flag once immediately before a registry target."""
    ctx = _cargo_binstall_context({"version": "0.9.100", "force": True}, None)

    target, cmd = cargo_package_state._build_present_install_command(ctx)

    assert_equal(
        cmd,
        [
            "/usr/bin/cargo",
            "binstall",
            "--no-confirm",
            "--force",
            "cargo-nextest@0.9.100",
        ],
        "cargo_binstall should append force once before the target",
    )
    assert_equal(cmd.count("--force"), 1, "cargo_binstall should append force once")
    assert_equal(cmd[-1], target, "cargo_binstall should append the target last")
