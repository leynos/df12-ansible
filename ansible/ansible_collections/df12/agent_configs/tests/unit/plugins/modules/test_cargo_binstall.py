"""Test agent_configs cargo-binstall module behaviour.

This module validates installed-version parsing and check-mode command
construction for the ``cargo_binstall`` Ansible module. Run it with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_cargo_binstall.py
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import cargo_binstall
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)


def test_cargo_binstall_parses_installed_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the installed version is parsed from ``cargo install --list``."""

    def fake_run(
        module: object, cmd: list[str], env: dict[str, str] | None = None
    ) -> tuple[int, str, str]:
        """Return a canned ``cargo install --list`` listing."""
        return 0, "cargo-nextest v0.9.100:\n    nextest\nother v1.0.0:\n", ""

    monkeypatch.setattr(cargo_binstall, "run", fake_run)

    assert_equal(
        cargo_binstall.read_installed_version(
            object(), "/usr/bin/cargo", "cargo-nextest", {}
        ),
        "0.9.100",
        "cargo_binstall should parse installed version",
    )
    assert_is(
        cargo_binstall.read_installed_version(
            object(), "/usr/bin/cargo", "missing", {}
        ),
        None,
        "cargo_binstall should return None for missing package",
    )


def test_cargo_binstall_fails_when_install_list_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a failed ``cargo install --list`` fails the module with its output."""

    class FakeModule:
        """Minimal module stub that raises on ``fail_json``."""

        def fail_json(self, **kwargs: object) -> None:
            """Raise the failure payload as an exception."""
            kwargs["failed"] = True
            raise AnsibleFailJsonError(kwargs)

    monkeypatch.setattr(
        cargo_binstall, "run", lambda module, cmd, env=None: (1, "", "boom")
    )

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.read_installed_version(
            FakeModule(), "/usr/bin/cargo", "tool", {}
        )

    assert_equal(
        exc.value.args[0]["cmd"],
        ["/usr/bin/cargo", "install", "--list"],
        "cargo_binstall should report failed install-list command",
    )
    assert_equal(
        exc.value.args[0]["stderr"], "boom", "cargo_binstall should surface stderr"
    )


def test_cargo_binstall_check_mode_installs_requested_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify check mode reports the versioned binstall command without running it."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_binstall, "read_installed_version", lambda module, cargo, name, env: None
    )
    monkeypatch.setattr(
        cargo_binstall,
        "run",
        lambda module, cmd, env=None: pytest.fail("check mode must not run cargo"),
    )

    result = run_module(
        cargo_binstall,
        {
            "_ansible_check_mode": True,
            "name": "cargo-nextest",
            "version": "0.9.100",
            "root": "/opt/cargo-tools",
            "force": True,
        },
    )

    assert_is(result["changed"], True, "cargo_binstall should report install change")
    assert_equal(
        result["target"], "cargo-nextest@0.9.100", "cargo_binstall should build target"
    )
    assert_equal(
        result["cmd"],
        [
            "/usr/bin/cargo",
            "binstall",
            "--no-confirm",
            "--force",
            "cargo-nextest@0.9.100",
        ],
        "cargo_binstall should build install command",
    )


def test_cargo_binstall_check_mode_uninstalls_existing_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify check mode reports the uninstall command for an installed package."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_binstall,
        "read_installed_version",
        lambda module, cargo, name, env: "1.0.0",
    )
    monkeypatch.setattr(
        cargo_binstall,
        "run",
        lambda module, cmd, env=None: pytest.fail("check mode must not run cargo"),
    )

    result = run_module(
        cargo_binstall,
        {
            "_ansible_check_mode": True,
            "name": "cargo-nextest",
            "state": "absent",
            "root": "/opt/cargo-tools",
        },
    )

    assert_is(result["changed"], True, "cargo_binstall should report uninstall change")
    assert_equal(
        result["cmd"],
        [
            "/usr/bin/cargo",
            "uninstall",
            "--package",
            "cargo-nextest",
            "--root",
            "/opt/cargo-tools",
        ],
        "cargo_binstall should build uninstall command",
    )


def test_cargo_binstall_force_reinstalls_present_crate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify ``force`` reinstalls a crate already at the requested version."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_binstall,
        "read_installed_version",
        lambda module, cargo, name, env: "0.9.100",
    )
    commands: list[list[str]] = []

    def fake_run(
        module: object, cmd: list[str], env: dict[str, str] | None = None
    ) -> tuple[int, str, str]:
        """Record the command and report a successful install."""
        commands.append(cmd)
        return 0, "installed", ""

    monkeypatch.setattr(cargo_binstall, "run", fake_run)

    result = run_module(
        cargo_binstall,
        {"name": "cargo-nextest", "version": "0.9.100", "force": True},
    )

    assert_is(result["changed"], True, "force should reinstall an existing crate")
    assert "--force" in result["cmd"], (
        f"cargo_binstall should pass --force, got {result['cmd']!r}"
    )
    assert commands, "cargo_binstall should run the install command under force"


def test_cargo_binstall_fails_when_crate_absent_after_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the module fails when the crate is not visible after installing."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_binstall, "read_installed_version", lambda module, cargo, name, env: None
    )
    monkeypatch.setattr(
        cargo_binstall, "run", lambda module, cmd, env=None: (0, "ok", "")
    )

    set_module_args({"name": "cargo-nextest", "version": "0.9.100"})
    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.main()

    payload = exc.value.args[0]
    assert_is(payload["failed"], True, "missing post-install crate must fail")
    assert "not visible" in payload["msg"], (
        f"failure should explain the missing crate, got {payload['msg']!r}"
    )


@pytest.mark.parametrize(
    ("listing", "expected"),
    [
        ("tool v1.2.3:\n    tool\n", "1.2.3"),
        ("tool v1.2.3 (https://example.test/tool?tag=v1.2.3#abc123):\n", None),
        ("tool v1.2.3 (/srv/local-tool):\n", None),
    ],
)
def test_legacy_cargo_query_preserves_registry_only_visibility(
    monkeypatch: pytest.MonkeyPatch,
    listing: str,
    expected: str | None,
) -> None:
    """Sharing the richer parser must retain the legacy listing boundary."""
    monkeypatch.setattr(
        cargo_binstall, "run", lambda module, cmd, env=None: (0, listing, "")
    )
    assert_equal(
        cargo_binstall.read_installed_version(object(), "/usr/bin/cargo", "tool", {}),
        expected,
        "The registry-only adapter must preserve source-entry visibility",
    )
