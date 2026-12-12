"""Share Cargo command expectations across module-entrypoint tests."""

from __future__ import annotations

import dataclasses as dc

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as cargo_metadata,
)
from ansible_collections.df12.packaging.plugins.modules import cargo_binstall
from ansible_collections.df12.packaging.tests.unit.plugins.modules import (
    module_test_utils,
)


@dc.dataclass(frozen=True, slots=True)
class CheckModeCommandExpectation:
    """Expected result for one cargo_binstall check-mode command.

    Attributes
    ----------
    module_args
        Arguments passed to cargo_binstall for the planned operation.
    installed_version
        Version returned by installed-package discovery, or None when absent.
    expected_cmd
        Command the module should plan without executing Cargo.
    expected_target
        Optional target string that should accompany the command.
    """

    module_args: dict[str, object]
    installed_version: str | None
    expected_cmd: list[str]
    expected_target: str | None = None


CHECK_MODE_COMMAND_EXPECTATIONS = (
    pytest.param(
        CheckModeCommandExpectation(
            module_args={
                "name": "cargo-nextest",
                "version": "0.9.100",
                "root": "/opt/cargo-tools",
                "force": True,
            },
            installed_version=None,
            expected_cmd=[
                "/usr/bin/cargo",
                "binstall",
                "--no-confirm",
                "--force",
                "cargo-nextest@0.9.100",
            ],
            expected_target="cargo-nextest@0.9.100",
        ),
        id="installs-requested-version",
    ),
    pytest.param(
        CheckModeCommandExpectation(
            module_args={
                "name": "cargo-nextest",
                "state": "absent",
                "root": "/opt/cargo-tools",
            },
            installed_version="1.0.0",
            expected_cmd=[
                "/usr/bin/cargo",
                "uninstall",
                "--package",
                "cargo-nextest",
                "--root",
                "/opt/cargo-tools",
            ],
        ),
        id="uninstalls-existing-package",
    ),
)


def assert_check_mode_command(
    monkeypatch: pytest.MonkeyPatch,
    expectation: CheckModeCommandExpectation,
) -> None:
    """Assert check mode returns its planned command without executing Cargo.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Patcher for binary resolution, metadata reads and command execution.
    expectation : CheckModeCommandExpectation
        Module arguments, installed-package state, and the expected command
        and target.
    """
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda module, value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_metadata,
        "read_installed_package",
        lambda query, *, command_runner: (
            cargo_metadata.InstalledPackage(expectation.installed_version)
            if expectation.installed_version
            else None
        ),
    )
    monkeypatch.setattr(
        cargo_binstall,
        "run",
        lambda module, cmd, env=None: pytest.fail("check mode must not run cargo"),
    )

    result = module_test_utils.run_module(
        cargo_binstall,
        {"_ansible_check_mode": True, **expectation.module_args},
    )

    module_test_utils.assert_is(
        result["changed"],
        expected=True,
        context="check mode must report a pending change",
    )
    module_test_utils.assert_equal(
        result["cmd"], expectation.expected_cmd, "check mode must build the command"
    )
    if expectation.expected_target is not None:
        module_test_utils.assert_equal(
            result["target"],
            expectation.expected_target,
            "check mode must build the target",
        )
