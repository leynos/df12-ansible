"""Test the cargo_binstall present-state execution boundary."""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as cargo_metadata,
)
from ansible_collections.df12.packaging.plugins.module_utils import cargo_package_state
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleExitJsonError,
    AnsibleFailJsonError,
    assert_equal,
    assert_is,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


class _FakeModule:
    """Minimal module stub that records present-state payloads as exceptions."""

    def __init__(self, *, check_mode: bool = False) -> None:
        """Record whether the stub runs in check mode."""
        self.check_mode = check_mode

    def exit_json(self, **kwargs: object) -> None:
        """Raise the exit payload as an exception."""
        raise AnsibleExitJsonError(kwargs)

    def fail_json(self, **kwargs: object) -> None:
        """Raise the failure payload as an exception."""
        kwargs["failed"] = True
        raise AnsibleFailJsonError(kwargs)


def _context(
    module: _FakeModule,
    installed_version: str | None = None,
) -> cargo_metadata.HandlerContext:
    """Return a present-state context with a versioned registry request."""
    return cargo_metadata.HandlerContext(
        # _FakeModule duck-types the exit_json/fail_json/check_mode surface
        # that handle_present actually uses, so the cast records an honest
        # substitution rather than silencing a real type mismatch.
        module=typ.cast("AnsibleModule", module),
        params={
            "name": "cargo-nextest",
            "version": "0.9.100",
            "git": None,
            "tag": None,
            "locked": False,
            "no_confirm": True,
            "force": False,
        },
        cargo_bin="/usr/bin/cargo",
        env={"CARGO_INSTALL_ROOT": "/opt/cargo-tools"},
        installed_version=installed_version,
    )


def _git_context(
    module: _FakeModule,
    installed_package: cargo_metadata.InstalledPackage,
    *,
    git_tag: str = "v0.6.2",
) -> cargo_metadata.HandlerContext:
    """Return a present-state context for a Git-source request."""
    return cargo_metadata.HandlerContext(
        # See _context: the fake module duck-types the AnsibleModule surface
        # the handler uses, so this cast is an honest substitution.
        module=typ.cast("AnsibleModule", module),
        params={
            "name": "mcp",
            "version": None,
            "git": "https://github.com/avelino/mcp.git",
            "tag": git_tag,
            "locked": True,
            "no_confirm": True,
            "force": False,
        },
        cargo_bin="/usr/bin/cargo",
        env={"CARGO_INSTALL_ROOT": "/opt/cargo-tools"},
        installed_version=installed_package.version,
        installed_git_url=installed_package.git_url,
        installed_git_tag=installed_package.git_tag,
    )


def _dependencies(
    runner: cargo_metadata.CommandRunner,
    reader: cargo_metadata.InstalledPackageReader,
) -> cargo_metadata.PresentStateDependencies:
    """Return the immutable execution dependencies for a present-state test."""
    return cargo_metadata.PresentStateDependencies(
        command_runner=runner,
        installed_package_reader=reader,
    )


def _assert_present_state_skips_dependencies(
    *,
    context: cargo_metadata.HandlerContext,
    expected_changed: bool,
    reason: str,
) -> None:
    """Assert a present-state short circuit does not execute dependencies."""

    def runner(
        module: object, cmd: list[str], env: dict[str, str] | None
    ) -> tuple[int, str, str]:
        """Fail if the short circuit runs a command."""
        pytest.fail(f"{reason} must not invoke the command runner")

    def reader(
        query: cargo_metadata.InstalledPackageQuery,
    ) -> cargo_metadata.InstalledPackage:
        """Fail if the short circuit reads the installed package."""
        pytest.fail(f"{reason} must not read the installed package after build")

    with pytest.raises(AnsibleExitJsonError) as exc:
        cargo_package_state.handle_present(
            context,
            _dependencies(runner, reader),
        )

    assert_is(
        exc.value.args[0]["changed"],
        expected_changed,
        f"{reason} must report the expected changed state",
    )


def test_present_state_passes_built_command_and_environment_to_runner() -> None:
    """The injected runner receives the exact command and configured environment."""
    received: list[tuple[list[str], dict[str, str] | None]] = []

    def runner(
        module: object, cmd: list[str], env: dict[str, str] | None
    ) -> tuple[int, str, str]:
        """Record the command and environment and report success."""
        received.append((cmd, env))
        return 0, "installed", ""

    def reader(
        query: cargo_metadata.InstalledPackageQuery,
    ) -> cargo_metadata.InstalledPackage:
        """Report the requested version as installed."""
        return cargo_metadata.InstalledPackage("0.9.100")

    with pytest.raises(AnsibleExitJsonError) as exc:
        cargo_package_state.handle_present(
            _context(_FakeModule()), _dependencies(runner, reader)
        )

    assert_equal(
        received,
        [
            (
                [
                    "/usr/bin/cargo",
                    "binstall",
                    "--no-confirm",
                    "cargo-nextest@0.9.100",
                ],
                {"CARGO_INSTALL_ROOT": "/opt/cargo-tools"},
            )
        ],
        "present state must pass its built command and environment to the runner",
    )
    assert_is(
        exc.value.args[0]["changed"], True, "successful installs must report changed"
    )


def test_present_state_preserves_runner_failure_payload() -> None:
    """A non-zero injected runner result preserves the install failure payload."""

    def runner(
        module: object, cmd: list[str], env: dict[str, str] | None
    ) -> tuple[int, str, str]:
        """Report a failed install."""
        return 7, "partial", "boom"

    def reader(
        query: cargo_metadata.InstalledPackageQuery,
    ) -> cargo_metadata.InstalledPackage:
        """Fail if a failed install queries the installed package."""
        pytest.fail("a failed runner must not query the installed package")

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_package_state.handle_present(
            _context(_FakeModule()), _dependencies(runner, reader)
        )

    payload = exc.value.args[0]
    assert_equal(
        payload["msg"],
        "Failed to install Cargo package cargo-nextest",
        "failure message",
    )
    assert_equal(payload["rc"], 7, "failure return code")
    assert_equal(payload["stdout"], "partial", "failure stdout")
    assert_equal(payload["stderr"], "boom", "failure stderr")


def test_present_state_preserves_missing_post_install_payload() -> None:
    """An absent post-install version preserves the verification failure payload."""

    def runner(
        module: object, cmd: list[str], env: dict[str, str] | None
    ) -> tuple[int, str, str]:
        """Report a successful install."""
        return 0, "installed", ""

    def reader(
        query: cargo_metadata.InstalledPackageQuery,
    ) -> cargo_metadata.InstalledPackage | None:
        """Report the package as absent after installing."""
        return None

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_package_state.handle_present(
            _context(_FakeModule()), _dependencies(runner, reader)
        )

    payload = exc.value.args[0]
    assert "not visible" in str(payload["msg"]), "missing package must fail visibly"
    assert_equal(
        payload["previous_version"], None, "verification failure previous version"
    )
    assert_equal(payload["stdout"], "installed", "verification failure stdout")


def test_present_state_preserves_installed_package_query_failure() -> None:
    """A failed post-install query retains Cargo's existing module failure payload."""

    def runner(
        module: object, cmd: list[str], env: dict[str, str] | None
    ) -> tuple[int, str, str]:
        """Report a successful install."""
        return 0, "installed", ""

    def reader(
        query: cargo_metadata.InstalledPackageQuery,
    ) -> cargo_metadata.InstalledPackage:
        """Raise a failed installed-package query."""
        raise cargo_metadata.InstalledPackageQueryError(
            rc=7,
            stdout="partial",
            stderr="boom",
            cmd=[query.cargo_bin, "install", "--list"],
        )

    with pytest.raises(AnsibleFailJsonError) as exc:
        cargo_package_state.handle_present(
            _context(_FakeModule()), _dependencies(runner, reader)
        )

    payload = exc.value.args[0]
    assert_equal(
        payload["msg"],
        "Failed to query installed Cargo packages",
        "installed-package query failure message",
    )
    assert_equal(payload["rc"], 7, "installed-package query return code")
    assert_equal(payload["stderr"], "boom", "installed-package query stderr")


def test_present_state_skips_runner_in_check_mode() -> None:
    """Check mode returns the existing payload without invoking either dependency."""
    _assert_present_state_skips_dependencies(
        context=_context(_FakeModule(check_mode=True), installed_version=None),
        expected_changed=True,
        reason="check mode",
    )


def test_present_state_skips_dependencies_when_installed_version_matches() -> None:
    """An already matching version returns unchanged without executing dependencies."""
    _assert_present_state_skips_dependencies(
        context=_context(_FakeModule(), installed_version="0.9.100"),
        expected_changed=False,
        reason="matching version",
    )


@pytest.mark.parametrize(
    ("installed_package", "git_tag", "reason"),
    [
        pytest.param(
            cargo_metadata.InstalledPackage(
                version="0.6.2",
                git_url="https://github.com/avelino/mcp.git",
                git_tag="v0.6.2",
            ),
            "v0.6.2",
            "a matching Git URL and version-like tag",
            id="matching-version-tag",
        ),
        pytest.param(
            cargo_metadata.InstalledPackage(
                version="0.6.2",
                git_url="https://github.com/avelino/mcp.git",
                git_tag="main",
            ),
            "main",
            "a matching non-version Git tag",
            id="matching-non-version-tag",
        ),
    ],
)
def test_present_state_skips_dependencies_when_git_source_matches(
    installed_package: cargo_metadata.InstalledPackage,
    git_tag: str,
    reason: str,
) -> None:
    """A matching Git URL and tag return unchanged without running Cargo."""
    _assert_present_state_skips_dependencies(
        context=_git_context(_FakeModule(), installed_package, git_tag=git_tag),
        expected_changed=False,
        reason=reason,
    )


@pytest.mark.parametrize(
    ("installed_package", "reason"),
    [
        pytest.param(
            cargo_metadata.InstalledPackage("0.6.2"),
            "registry source",
            id="registry_source",
        ),
        pytest.param(
            cargo_metadata.InstalledPackage(
                "0.6.2",
                git_url="https://example.invalid/mcp.git",
                git_tag="v0.6.2",
            ),
            "different Git URL",
            id="different_git_url",
        ),
        pytest.param(
            cargo_metadata.InstalledPackage(
                "0.6.2",
                git_url="https://github.com/avelino/mcp.git",
                git_tag="v0.6.1",
            ),
            "different Git tag",
            id="different_git_tag",
        ),
    ],
)
def test_present_state_reinstalls_mismatched_git_source(
    installed_package: cargo_metadata.InstalledPackage, reason: str
) -> None:
    """A registry or different Git identity must not satisfy a Git request."""
    _assert_present_state_skips_dependencies(
        context=_git_context(_FakeModule(check_mode=True), installed_package),
        expected_changed=True,
        reason=f"{reason} must be reinstalled for a Git request",
    )
