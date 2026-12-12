"""Generate Cargo source-selection and convergence invariants."""

from __future__ import annotations

import dataclasses

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as metadata,
)
from ansible_collections.df12.packaging.plugins.module_utils import cargo_package_state
from ansible_collections.df12.packaging.tests.unit.plugins.modules.module_test_utils import (
    AnsibleExitJsonError,
)
from ansible_collections.df12.packaging.tests.unit.plugins.modules.test_cargo_binstall_present import (
    _context,
    _FakeModule,
)
from hypothesis import given
from hypothesis import strategies as st

_VERSION = st.tuples(st.integers(0, 20), st.integers(0, 20), st.integers(0, 20)).map(
    lambda parts: ".".join(str(part) for part in parts)
)


def _expected_cargo_command(params: metadata.CargoBinstallParams) -> list[str]:
    """Describe the fixture's requested registry or tagged Git command.

    Returns
    -------
    list[str]
        Expected CLI arguments independently of the production command builder.
    """
    git_url = params["git"]
    version = params["version"]
    if git_url is not None:
        tag = params["tag"]
        assert tag is not None, "The generated Git fixture must select a release tag"
        expected = [
            "/usr/bin/cargo",
            "install",
            "--git",
            git_url,
            "--tag",
            tag,
            "--locked",
        ]
    else:
        expected = ["/usr/bin/cargo", "binstall", "--no-confirm"]
    if params["force"]:
        expected.append("--force")
    crate = "cargo-nextest"
    if git_url is None and version is not None:
        crate += f"@{version}"
    expected.append(crate)
    return expected


@dataclasses.dataclass(frozen=True, slots=True)
class _CargoCase:
    """Independent package and execution inputs for a generated request."""

    requested: str | None
    installed: str | None
    force: bool
    git_source: bool
    matching_url: bool
    matching_tag: bool
    check_mode: bool


@dataclasses.dataclass(slots=True)
class _CargoFixture:
    """Own the handler context, install simulation, and verification evidence."""

    case: _CargoCase
    context: metadata.HandlerContext = dataclasses.field(init=False)
    after: metadata.InstalledPackage = dataclasses.field(init=False)
    events: list[str] = dataclasses.field(default_factory=list)
    commands: list[list[str]] = dataclasses.field(default_factory=list)

    def __post_init__(self) -> None:
        """Construct the generated source selection and its post-install metadata."""
        context = _context(
            _FakeModule(check_mode=self.case.check_mode), self.case.installed
        )
        params: metadata.CargoBinstallParams = {
            **context.params,
            "version": None if self.case.git_source else self.case.requested,
            "git": "https://example.invalid/tool.git" if self.case.git_source else None,
            "tag": f"v{self.case.requested or '1.0.0'}"
            if self.case.git_source
            else None,
            "force": self.case.force,
            "locked": True,
            "state": "present",
            "cargo_path": "cargo",
            "root": "/opt/cargo-tools",
        }
        self.context = dataclasses.replace(
            context,
            params=params,
            installed_git_url=params["git"]
            if self.case.matching_url
            else "https://other.invalid/tool.git",
            installed_git_tag=params["tag"] if self.case.matching_tag else "other-tag",
        )
        self.after = metadata.InstalledPackage(
            self.case.requested or "1.0.0", params["git"], params["tag"]
        )

    @property
    def needs_work(self) -> bool:
        """Describe whether the generated request is already satisfied.

        Returns
        -------
        bool
            Whether missing or mismatched metadata, or force, requires a write.
        """
        satisfied = self.case.installed is not None and (
            self.case.matching_url and self.case.matching_tag
            if self.case.git_source
            else self.case.requested is None
            or self.case.installed == self.case.requested
        )
        return self.case.force or not satisfied

    def _execute(
        self, module: object, cmd: list[str], env: dict[str, str] | None
    ) -> tuple[int, str, str]:
        """Record an installation and verify its execution context.

        Returns
        -------
        tuple[int, str, str]
            Successful execution status and stable command streams.
        """
        assert module is self.context.module, (
            "the installer should receive the original Ansible module context"
        )
        assert env == {"CARGO_INSTALL_ROOT": "/opt/cargo-tools"}, (
            "Cargo should receive the configured installation root"
        )
        self.events.append("install")
        self.commands.append(cmd)
        return 0, "installed", ""

    def _read(self, query: metadata.InstalledPackageQuery) -> metadata.InstalledPackage:
        """Verify query ordering and return post-install package metadata.

        Returns
        -------
        metadata.InstalledPackage
            Generated installed package identity returned by verification.
        """
        assert self.events == ["install"], (
            "metadata verification should follow the install command"
        )
        assert query.crate_name == "cargo-nextest", (
            "verification should query the requested crate"
        )
        assert query.cargo_bin == "/usr/bin/cargo", (
            "verification should use the resolved Cargo binary"
        )
        assert query.env == self.context.env, (
            "verification should receive the configured environment"
        )
        self.events.append("verify")
        return self.after

    def _run(self, context: metadata.HandlerContext) -> dict[str, object]:
        """Capture the real handler's Ansible exit payload.

        Returns
        -------
        dict[str, object]
            Success payload from the existing exception-based test harness.
        """
        dependencies = metadata.PresentStateDependencies(self._execute, self._read)
        with pytest.raises(AnsibleExitJsonError) as exit_result:
            cargo_package_state.handle_present(context, dependencies)
        return exit_result.value.args[0]


def _assert_cargo_execution(fixture: _CargoFixture, result: dict[str, object]) -> None:
    """Check dependency ordering and the reported verified installation state."""
    if fixture.case.check_mode or not fixture.needs_work:
        assert not fixture.events, (
            "check mode and satisfied requests should not invoke dependencies"
        )
    else:
        assert fixture.events == ["install", "verify"], (
            "a real install should run before metadata verification"
        )
        assert result["installed_version"] == fixture.after.version, (
            "the result should report the verified installed version"
        )
        assert result["previous_version"] == fixture.case.installed, (
            "the result should retain the previously installed version"
        )


def _assert_cargo_command(fixture: _CargoFixture, result: dict[str, object]) -> None:
    """Validate planned CLI arguments and the commands actually executed."""
    if not fixture.needs_work:
        return
    expected = _expected_cargo_command(fixture.context.params)
    assert result["cmd"] == expected, (
        "the command should preserve the selected source, version and force options"
    )
    assert fixture.commands == ([] if fixture.case.check_mode else [expected]), (
        "check mode must not execute; a real install executes once"
    )


def _assert_cargo_reconvergence(fixture: _CargoFixture) -> None:
    """Check repeat convergence when a real non-forced installation completed."""
    if not fixture.needs_work or fixture.case.check_mode:
        return
    if fixture.case.force:
        return
    fixture.events.clear()
    converged = dataclasses.replace(
        fixture.context,
        installed_version=fixture.after.version,
        installed_git_url=fixture.after.git_url,
        installed_git_tag=fixture.after.git_tag,
    )
    assert fixture._run(converged)["changed"] is False, (
        "a second converged run should report no change"
    )
    assert not fixture.events, (
        "a second converged run should not repeat installation or verification"
    )


@given(
    case=st.builds(
        _CargoCase,
        requested=st.one_of(st.none(), _VERSION),
        installed=st.one_of(st.none(), _VERSION),
        force=st.booleans(),
        git_source=st.booleans(),
        matching_url=st.booleans(),
        matching_tag=st.booleans(),
        check_mode=st.booleans(),
    )
)
def test_cargo_present_respects_source_identity_and_converges(case: _CargoCase) -> None:
    """Only a satisfied non-forced request skips installation and verification.

    Generated Git requests require both URL and tag identity; registry requests
    require the requested version. Check mode invokes neither execution
    dependency, and a successful non-forced installation is an unchanged second
    convergence with the verified metadata.
    """
    fixture = _CargoFixture(case)
    result = fixture._run(fixture.context)
    assert result["changed"] is fixture.needs_work, (
        "changed should reflect whether the package needs work"
    )
    _assert_cargo_execution(fixture, result)
    _assert_cargo_command(fixture, result)
    _assert_cargo_reconvergence(fixture)
