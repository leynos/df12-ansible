"""Test Cargo check-mode commands and Git source planning."""

from __future__ import annotations

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as cargo_metadata,
)
from ansible_collections.df12.packaging.plugins.modules import cargo_binstall
from ansible_collections.df12.packaging.tests.unit.plugins.modules.cargo_test_support import (
    CHECK_MODE_COMMAND_EXPECTATIONS,
    CheckModeCommandExpectation,
    assert_check_mode_command,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    assert_equal,
    assert_is,
    run_module,
)


def _patch_git_request(
    monkeypatch: pytest.MonkeyPatch,
    installed_package: cargo_metadata.InstalledPackage,
    run_failure_message: str,
) -> None:
    """Patch a Git request's installed state and reject an unexpected install."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda module, value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_metadata,
        "read_installed_package",
        lambda query, *, command_runner: installed_package,
    )
    monkeypatch.setattr(
        cargo_binstall,
        "run",
        lambda module, cmd, env=None: pytest.fail(run_failure_message),
    )


def _assert_matching_git_request_converges(
    monkeypatch: pytest.MonkeyPatch, tag: str
) -> None:
    """Assert a matching Git request needs neither a plan nor Cargo execution."""
    _patch_git_request(
        monkeypatch,
        cargo_metadata.InstalledPackage(
            version="0.6.2",
            git_url="https://github.com/avelino/mcp.git",
            git_tag=tag,
        ),
        "a matching Git source must not execute Cargo install",
    )

    result = run_module(
        cargo_binstall,
        {
            "name": "mcp",
            "git": "https://github.com/avelino/mcp.git",
            "tag": tag,
        },
    )

    assert_is(result["changed"], False, "a matching Git URL and tag must converge")


@pytest.mark.parametrize("expectation", CHECK_MODE_COMMAND_EXPECTATIONS)
def test_cargo_binstall_check_mode_commands(
    monkeypatch: pytest.MonkeyPatch,
    expectation: CheckModeCommandExpectation,
) -> None:
    """Build the expected command without executing Cargo in check mode."""
    assert_check_mode_command(monkeypatch, expectation)


def test_cargo_binstall_check_mode_installs_git_tag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Build a locked Cargo Git-install command for an exact repository tag."""
    _patch_git_request(
        monkeypatch,
        cargo_metadata.InstalledPackage(
            version="0.6.2",
            git_url="https://github.com/avelino/mcp.git",
            git_tag="v0.6.2",
        ),
        "check mode must not run cargo",
    )

    result = run_module(
        cargo_binstall,
        {
            "_ansible_check_mode": True,
            "name": "mcp",
            "git": "https://github.com/avelino/mcp.git",
            "tag": "v0.6.2",
            "locked": True,
            "force": True,
        },
    )

    assert_is(result["changed"], True, "cargo_binstall should report a Git install")
    assert_equal(
        result["cmd"],
        [
            "/usr/bin/cargo",
            "install",
            "--git",
            "https://github.com/avelino/mcp.git",
            "--tag",
            "v0.6.2",
            "--locked",
            "--force",
            "mcp",
        ],
        "cargo_binstall should build a locked, forced Git-tag install command",
    )


@pytest.mark.parametrize(
    "installed_package",
    [
        pytest.param(cargo_metadata.InstalledPackage("0.6.2"), id="registry_source"),
        pytest.param(
            cargo_metadata.InstalledPackage(
                "0.6.2",
                git_url="https://example.invalid/mcp.git",
                git_tag="v0.6.2",
            ),
            id="different_git_url",
        ),
        pytest.param(
            cargo_metadata.InstalledPackage(
                "0.6.2",
                git_url="https://github.com/avelino/mcp.git",
                git_tag="v0.6.1",
            ),
            id="different_git_tag",
        ),
    ],
)
def test_cargo_binstall_git_tag_replaces_a_different_installed_version(
    monkeypatch: pytest.MonkeyPatch,
    installed_package: cargo_metadata.InstalledPackage,
) -> None:
    """Treat every non-matching Git identity as stale in the module harness."""
    _patch_git_request(monkeypatch, installed_package, "check mode must not run cargo")

    result = run_module(
        cargo_binstall,
        {
            "_ansible_check_mode": True,
            "name": "mcp",
            "git": "https://github.com/avelino/mcp.git",
            "tag": "v0.6.2",
        },
    )

    assert_is(result["changed"], True, "a mismatched Git tag must reinstall")
    assert_equal(
        result["cmd"],
        [
            "/usr/bin/cargo",
            "install",
            "--git",
            "https://github.com/avelino/mcp.git",
            "--tag",
            "v0.6.2",
            "mcp",
        ],
        "a stale Git identity must plan the exact requested Git install command",
    )


@pytest.mark.parametrize("tag", ["v0.6.2", "main"])
def test_cargo_binstall_skips_a_matching_git_source(
    monkeypatch: pytest.MonkeyPatch,
    tag: str,
) -> None:
    """Matching version and non-version Git tags converge without installation."""
    _assert_matching_git_request_converges(monkeypatch, tag)
