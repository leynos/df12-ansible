"""Generate Bun convergence cases against the public module boundary."""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from ansible_collections.df12.packaging.plugins.modules import bun_global
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)
from hypothesis import example, given
from hypothesis import strategies as st

_VERSION = st.tuples(st.integers(0, 20), st.integers(0, 20), st.integers(0, 20)).map(
    lambda parts: ".".join(str(part) for part in parts)
)


@dataclasses.dataclass(slots=True)
class _Installation:
    """Installed package and trust state observed by the real state handler."""

    version: str | None
    trusted: bool


def _assert_bun_command_environment(
    calls: list[tuple[list[str], dict[str, str] | None, str | None]],
    trust: list[str],
) -> None:
    """Check forwarding of the fixture's global paths and trust working directory."""
    for cmd, env, cwd in calls:
        assert env == {
            "BUN_INSTALL_GLOBAL_DIR": "/opt/generated-bun/global",
            "BUN_INSTALL_BIN": "/opt/generated-bun/bin",
            "PATH": "/opt/generated-bun/bin:/usr/bin",
        }, "Bun must receive the configured global paths and PATH"
        assert cwd == ("/opt/generated-bun/global" if cmd == trust else None), (
            "only trust should run from the global package directory"
        )


@dataclasses.dataclass(frozen=True, slots=True)
class _BunCase:
    """Independent package and execution inputs for a generated request."""

    requested: str
    installed: str | None
    trust_wanted: bool
    already_trusted: bool
    check_mode: bool
    ignore_scripts: bool
    request_mode: typ.Literal["versioned", "spec", "bare"]


@dataclasses.dataclass(slots=True)
class _BunFixture:
    """Own one generated package simulation and its captured command effects."""

    case: _BunCase
    state: _Installation = dataclasses.field(init=False)
    installed_target: str | None = None
    calls: list[tuple[list[str], dict[str, str] | None, str | None]] = (
        dataclasses.field(default_factory=list)
    )

    def __post_init__(self) -> None:
        """Create fresh mutable package state for this generated example."""
        self.state = _Installation(self.case.installed, self.case.already_trusted)

    @property
    def args(self) -> dict[str, object]:
        """Describe the public module request for this simulation.

        Returns
        -------
        dict[str, object]
            Module arguments using the fixture's isolated installation paths.
        """
        args: dict[str, object] = {
            "name": "tool",
            "global_dir": "/opt/generated-bun/global",
            "global_bin_dir": "/opt/generated-bun/bin",
            "trust_postinstall": self.case.trust_wanted,
            "ignore_scripts": self.case.ignore_scripts,
            "_ansible_check_mode": self.case.check_mode,
        }
        match self.case.request_mode:
            case "versioned":
                args["version"] = self.case.requested
            case "spec":
                args["spec"] = f"tool@^{self.case.requested}"
            case "bare":
                pass
        return args

    @property
    def target(self) -> str:
        """Describe the valid request mode's independently expected install target.

        Returns
        -------
        str
            Explicit package spec, versioned name, or unversioned package name.
        """
        if self.case.request_mode == "spec":
            return f"tool@^{self.case.requested}"
        if self.case.request_mode == "versioned":
            return f"tool@{self.case.requested}"
        return "tool"

    @property
    def observed_version(self) -> str:
        """Describe the concrete installed version after applying this request.

        Returns
        -------
        str
            Requested exact version, a fresh simulated installation's resolved
            version, or the preserved existing version for unpinned requests.
        """
        if (
            self.case.request_mode in {"versioned", "spec"}
            or self.case.installed is None
        ):
            return self.case.requested
        return self.case.installed

    @property
    def install(self) -> list[str]:
        """Describe the requested installation independently of the command builder.

        Returns
        -------
        list[str]
            Expected Bun command including the generated script policy.
        """
        command = ["/usr/bin/bun", "install", "-g"]
        if self.case.ignore_scripts:
            command.append("--ignore-scripts")
        return [*command, self.target]

    @property
    def trust(self) -> list[str]:
        """Describe the trust operation on the requested package.

        Returns
        -------
        list[str]
            Expected Bun lifecycle-trust command.
        """
        return ["/usr/bin/bun", "pm", "trust", "tool"]

    @property
    def expected(self) -> list[list[str]]:
        """Describe the operations required to satisfy this generated request.

        Returns
        -------
        list[list[str]]
            Expected command sequence with installation before lifecycle trust.
        """
        commands = []
        is_install_required = (
            self.case.installed is None or self.case.request_mode == "spec"
        )
        if self.case.request_mode == "versioned":
            is_install_required = self.case.installed != self.case.requested
        if is_install_required:
            commands.append(self.install)
        if self.case.trust_wanted and not self.case.already_trusted:
            commands.append(self.trust)
        return commands

    def _execute(
        self,
        module: object,
        cmd: list[str],
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> tuple[int, str, str]:
        """Apply one command to the isolated package simulation.

        Returns
        -------
        tuple[int, str, str]
            Successful execution status and stable captured streams.
        """
        self.calls.append((cmd, env, cwd))
        if cmd == self.install:
            self.state.version = self.case.requested
            self.installed_target = self.target
        elif cmd == self.trust:
            self.state.trusted = True
        else:
            pytest.fail(f"unexpected package command: {cmd}")
        return 0, "applied", ""

    def _patch(self, patch: pytest.MonkeyPatch) -> None:
        """Connect public module dependencies to the package simulation."""
        patch.setenv("PATH", "/usr/bin")
        patch.setattr(bun_common, "resolve_binary", lambda value: "/usr/bin/bun")
        patch.setattr(
            bun_common, "read_installed_version", lambda path: self.state.version
        )
        patch.setattr(
            bun_common,
            "read_installed_target",
            lambda path, name: self.installed_target,
        )
        patch.setattr(
            bun_common,
            "read_global_manifest",
            lambda path: {
                "trustedDependencies": (["tool"] if self.state.trusted else [])
            },
        )
        patch.setattr(bun_common, "run", self._execute)


def _assert_bun_plan(fixture: _BunFixture, result: dict[str, object]) -> None:
    """Verify that check mode describes pending commands without applying them."""
    assert not fixture.calls, "check mode should not execute Bun commands"
    assert fixture.state == _Installation(
        fixture.case.installed, fixture.case.already_trusted
    ), "check mode should preserve the installed package and trust state"
    assert result.get("cmd") == (
        fixture.install if fixture.install in fixture.expected else None
    ), "check mode should report the planned install command"
    assert result.get("trust_cmd") == (
        fixture.trust if fixture.trust in fixture.expected else None
    ), "check mode should report the planned trust command"


def _assert_bun_convergence(fixture: _BunFixture, result: dict[str, object]) -> None:
    """Verify applied state and command evidence before checking repeat convergence."""
    assert [cmd for cmd, _, _ in fixture.calls] == fixture.expected, (
        "installation must precede trust with the requested commands"
    )
    assert fixture.state.version == fixture.observed_version, (
        "a real run should resolve a fresh version or preserve an existing unpinned version"
    )
    assert fixture.state.trusted or not fixture.case.trust_wanted, (
        "a requested trust operation should leave the dependency trusted"
    )
    _assert_bun_command_environment(fixture.calls, fixture.trust)
    assert result["installed_version"] == fixture.observed_version, (
        "the result should report the concretely observed installed version"
    )
    fixture.calls.clear()
    repeated = run_module(bun_global, fixture.args)
    assert repeated["changed"] is False, "a converged request should remain unchanged"
    assert not fixture.calls, "a converged request should execute no commands"


@example(case=_BunCase("1.2.3", "9.8.7", False, False, False, False, "spec"))
@example(case=_BunCase("1.2.3", None, True, False, False, True, "spec"))
@example(case=_BunCase("1.2.3", None, True, False, True, False, "spec"))
@example(case=_BunCase("1.2.3", "9.8.7", True, False, True, True, "bare"))
@example(case=_BunCase("1.2.3", None, False, True, False, True, "bare"))
@example(case=_BunCase("1.2.3", "9.8.7", True, True, False, False, "bare"))
@example(case=_BunCase("1.2.3", "1.2.3", False, False, True, False, "versioned"))
@given(
    case=st.builds(
        _BunCase,
        requested=_VERSION,
        installed=st.one_of(st.none(), _VERSION),
        trust_wanted=st.booleans(),
        already_trusted=st.booleans(),
        check_mode=st.booleans(),
        ignore_scripts=st.booleans(),
        request_mode=st.sampled_from(["versioned", "spec", "bare"]),
    )
)
def test_bun_present_converges_without_repeating_commands(case: _BunCase) -> None:
    """Generated installs preserve command order and converge without further writes.

    Check mode reports precisely the pending work while leaving both package
    and trust state untouched. A successful real run reaches the expected
    concrete installed version and trust state; repeating the same request
    executes no command.
    Explicit specs and bare names preserve an existing installation, while an
    exact-version request converges to its selected version. The three request
    modes always satisfy the public spec/version mutual-exclusion contract.
    """
    fixture = _BunFixture(case)
    expected_keys = {"version"} if case.request_mode == "versioned" else {"spec"}
    if case.request_mode == "bare":
        expected_keys = set()
    assert set(fixture.args) & {"version", "spec"} == expected_keys, (
        "raw request keys must select exactly the valid version, spec, or bare-name mode"
    )
    with pytest.MonkeyPatch.context() as patch:
        fixture._patch(patch)
        result = run_module(bun_global, fixture.args)
        assert result["changed"] is bool(fixture.expected), (
            "changed should reflect whether install or trust work is pending"
        )
        if fixture.expected:
            assert result["target"] == fixture.target, (
                "the result should preserve the explicit spec, exact version, or bare-name target"
            )
        if case.check_mode:
            _assert_bun_plan(fixture, result)
        else:
            _assert_bun_convergence(fixture, result)
