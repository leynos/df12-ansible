"""Test Cargo installation execution and Ansible entrypoint contracts."""

from __future__ import annotations

import dataclasses as dc

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as cargo_metadata,
)
from ansible_collections.df12.packaging.plugins.modules import cargo_binstall
from ansible_collections.df12.packaging.tests.unit.plugins.modules.cargo_test_support import (
    CheckModeCommandExpectation,
    assert_check_mode_command,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
    run_module,
    set_module_args,
)


def test_cargo_binstall_force_reinstalls_present_crate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """force=True must reinstall even when the crate is already present."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda module, value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_metadata,
        "read_installed_package",
        lambda query, *, command_runner: cargo_metadata.InstalledPackage("0.9.100"),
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
    """A zero-exit install the probe cannot confirm must fail the task."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda module, value: "/usr/bin/cargo"
    )
    monkeypatch.setattr(
        cargo_metadata,
        "read_installed_package",
        lambda query, *, command_runner: None,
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


def test_cargo_binstall_reports_initial_package_query_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The module boundary preserves a failed initial installed-list payload."""
    monkeypatch.setattr(
        cargo_binstall, "resolve_binary", lambda module, value: "/usr/bin/cargo"
    )

    monkeypatch.setattr(
        cargo_binstall,
        "run",
        lambda module, cmd, env=None: (3, "partial", "boom"),
    )

    set_module_args({"name": "cargo-nextest"})
    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.main()

    payload = exc.value.args[0]
    assert_equal(
        payload["msg"],
        "Failed to query installed Cargo packages",
        "initial installed-list failure message",
    )
    assert_equal(payload["rc"], 3, "initial installed-list failure return code")
    assert_equal(payload["stderr"], "boom", "initial installed-list failure stderr")


@pytest.mark.parametrize(
    ("module_args", "expected_message"),
    [
        pytest.param(
            {
                "name": "mcp",
                "version": "0.6.2",
                "git": "https://github.com/avelino/mcp.git",
                "tag": "v0.6.2",
            },
            "mutually exclusive",
            id="version_and_git",
        ),
        pytest.param(
            {
                "name": "mcp",
                "git": "https://github.com/avelino/mcp.git",
            },
            "required together",
            id="git_without_tag",
        ),
    ],
)
def test_cargo_binstall_rejects_invalid_git_install_options(
    monkeypatch: pytest.MonkeyPatch,
    module_args: dict[str, object],
    expected_message: str,
) -> None:
    """Reject invalid Git-install parameter combinations before running Cargo."""
    monkeypatch.setattr(
        cargo_binstall,
        "resolve_binary",
        lambda module, value: pytest.fail("invalid parameters must not resolve Cargo"),
    )
    monkeypatch.setattr(
        cargo_binstall,
        "run",
        lambda module, cmd, env=None: pytest.fail(
            "invalid parameters must not run Cargo"
        ),
    )

    set_module_args(module_args)
    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_binstall.main()

    payload = exc.value.args[0]
    assert_is(payload["failed"], True, "invalid parameters must fail the module")
    assert expected_message in payload["msg"], (
        f"the validation failure must explain {expected_message!r}"
    )


def test_module_constructs_the_metadata_context_before_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The live Ansible entrypoint must construct the shared Cargo context."""
    contexts: list[cargo_metadata.HandlerContext] = []

    @dc.dataclass(frozen=True, slots=True)
    class ObservedContext(cargo_metadata.HandlerContext):
        """Record the production constructor seam while retaining all fields."""

        def __post_init__(self) -> None:
            """Record each real entrypoint construction for this test."""
            contexts.append(self)

    monkeypatch.setattr(cargo_metadata, "HandlerContext", ObservedContext)
    assert_check_mode_command(
        monkeypatch,
        CheckModeCommandExpectation(
            module_args={"name": "cargo-nextest", "version": "0.9.100"},
            installed_version=None,
            expected_cmd=[
                "/usr/bin/cargo",
                "binstall",
                "--no-confirm",
                "cargo-nextest@0.9.100",
            ],
            expected_target="cargo-nextest@0.9.100",
        ),
    )

    assert len(contexts) == 1, "the Ansible adapter must construct one shared context"
    assert contexts[0].params["name"] == "cargo-nextest", (
        "the context must carry the requested package into state dispatch"
    )
