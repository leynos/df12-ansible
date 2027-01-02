"""Contract tests for role harness isolation and parser behaviour.

These tests exercise ``RoleHarness`` below the example-role behaviour layer by
injecting runner doubles, inspecting generated ansible-runner inputs, and
checking parser edge cases. They protect the boundary between pytest callers,
the fixture collection, and ansible-runner's raw event and environment model.
"""

import os
import pathlib
import typing as typ

import pytest
from role_harness import (
    DEFAULT_COLLECTIONS_PATH,
    FailedRoleResult,
    RoleFailure,
    RoleFailureKind,
    RoleHarness,
    RoleHarnessConfig,
)
from role_harness.collection_paths import COLLECTION_FALLBACK_ROOTS
from role_harness.conftest import EXAMPLE_MARKER_ROLE
from role_harness.runner_doubles import DegenerateRunner
from role_harness.runner_support import _parse_role_result, _RunnerLike


class TestHarnessEnvironment:
    """Exercise the harness environment contract."""

    def test_harness_keeps_infrastructure_details_private(
        self, tmp_path: pathlib.Path
    ) -> None:
        """Verify that the harness exposes no public infrastructure attributes.

        Parameters
        ----------
        tmp_path
            Temporary directory used to construct the isolated harness.

        Notes
        -----
        Callers depend on the documented harness API, not on infrastructure
        state such as runner configuration or environment mappings.
        """
        harness = RoleHarness(tmp_path, EXAMPLE_MARKER_ROLE)

        assert all(name.startswith("_") for name in vars(harness)), (
            "RoleHarness should retain infrastructure details privately"
        )

    def test_harness_redirects_home_to_tmp_path(self, tmp_path: pathlib.Path) -> None:
        """Verify that the harness redirects HOME into ``tmp_path``.

        Parameters
        ----------
        tmp_path
            Temporary directory that receives the redirected HOME.

        Notes
        -----
        HOME stays inside ``tmp_path``, differs from the caller's home
        directory, and remains absent until a run creates it.
        """
        harness = RoleHarness(tmp_path, EXAMPLE_MARKER_ROLE)

        assert harness._envvars["HOME"].startswith(str(tmp_path)), (
            "Assertion condition failed"
        )
        assert harness._envvars["HOME"] != str(pathlib.Path("~").expanduser()), (
            "Assertion condition failed"
        )
        assert not pathlib.Path(harness._envvars["HOME"]).exists(), (
            "Assertion condition failed"
        )

    def test_harness_creates_environment_directories_when_running(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        """Harness creates HOME and ANSIBLE_HOME directories before running."""
        harness = RoleHarness(
            tmp_path,
            EXAMPLE_MARKER_ROLE,
            config=RoleHarnessConfig(runner_run=lambda **_: DegenerateRunner()),
        )

        harness.converge({"example_marker_path": str(tmp_path / "marker")})

        assert pathlib.Path(harness._envvars["HOME"]).is_dir(), (
            "Assertion condition failed"
        )
        assert pathlib.Path(harness._envvars["ANSIBLE_HOME"]).is_dir(), (
            "Assertion condition failed"
        )

    def test_harness_uses_private_ansible_config(self, tmp_path: pathlib.Path) -> None:
        """The private config holds the settings a host runs with."""
        harness = RoleHarness(
            tmp_path,
            EXAMPLE_MARKER_ROLE,
            config=RoleHarnessConfig(runner_run=lambda **_: DegenerateRunner()),
        )

        harness.converge({"example_marker_path": str(tmp_path / "marker")})

        config_path = pathlib.Path(harness._envvars["ANSIBLE_CONFIG"])
        assert config_path == harness._ansible_config_path, "Assertion condition failed"
        repository = pathlib.Path(__file__).parents[1] / "ansible/ansible.cfg"
        expected_ansible_config = repository.read_text(encoding="utf-8")
        assert config_path.read_text(encoding="utf-8") == expected_ansible_config, (
            "Assertion condition failed"
        )

    def test_harness_prepends_collection_parent_to_pythonpath(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        """PYTHONPATH includes the parent directory of the configured collections path."""
        harness = RoleHarness(tmp_path, EXAMPLE_MARKER_ROLE)

        pythonpath_entries = harness._envvars["PYTHONPATH"].split(os.pathsep)

        assert pythonpath_entries[0] == str(DEFAULT_COLLECTIONS_PATH.parent), (
            "Assertion condition failed"
        )

    def test_harness_appends_collection_fallback_roots(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        """A role's declared collection dependencies stay resolvable.

        The harness replaces the collection search path, so without the
        fallbacks a role that needs a collection outside the repository, such
        as the ``ansible.posix`` the admission role uses for its package
        transfer, fails to resolve its module and the play dies before
        producing any task statistics.
        """
        harness = RoleHarness(tmp_path, EXAMPLE_MARKER_ROLE)

        entries = harness._envvars["ANSIBLE_COLLECTIONS_PATH"].split(os.pathsep)

        assert entries[0] == str(DEFAULT_COLLECTIONS_PATH), (
            "the configured collections path must win over any installed one"
        )
        assert entries[1:] == [str(root) for root in COLLECTION_FALLBACK_ROOTS], (
            "the installed collection roots must stay reachable after the first"
        )

    def test_harness_scrubs_ambient_runner_environment(
        self,
        tmp_path: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Runner invocation clears ambient Ansible and Python path variables."""
        monkeypatch.setenv("ANSIBLE_HOME", "/ambient/ansible")
        monkeypatch.setenv("ANSIBLE_CONFIG", "/ambient/ansible.cfg")
        monkeypatch.setenv("PYTHONPATH", "/ambient/python")
        observed_environment: dict[str, str | None] = {}

        def capture_runner_environment(**_: object) -> DegenerateRunner:
            """Capture process environment visible during runner invocation."""
            observed_environment["ANSIBLE_HOME"] = os.environ.get("ANSIBLE_HOME")
            observed_environment["ANSIBLE_CONFIG"] = os.environ.get("ANSIBLE_CONFIG")
            observed_environment["PYTHONPATH"] = os.environ.get("PYTHONPATH")
            os.environ["ANSIBLE_RUNNER_CREATED"] = "/runner/created"
            os.environ["PYTHONPATH"] = "/runner/python"
            return DegenerateRunner()

        harness = RoleHarness(
            tmp_path,
            EXAMPLE_MARKER_ROLE,
            config=RoleHarnessConfig(runner_run=capture_runner_environment),
        )

        harness.converge({"example_marker_path": str(tmp_path / "marker")})

        assert observed_environment == {
            "ANSIBLE_HOME": None,
            "ANSIBLE_CONFIG": None,
            "PYTHONPATH": None,
        }, "Assertion condition failed"
        assert os.environ["ANSIBLE_HOME"] == "/ambient/ansible", (
            "Assertion condition failed"
        )
        assert os.environ["ANSIBLE_CONFIG"] == "/ambient/ansible.cfg", (
            "Assertion condition failed"
        )
        assert os.environ["PYTHONPATH"] == "/ambient/python", (
            "Assertion condition failed"
        )
        assert "ANSIBLE_RUNNER_CREATED" not in os.environ, "Assertion condition failed"

    def test_harness_run_leaves_user_ansible_home_unchanged(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        """A converge run does not modify the caller's ~/.ansible directory."""
        user_ansible_home = pathlib.Path.home() / ".ansible"
        original_mtime = (
            user_ansible_home.stat().st_mtime_ns if user_ansible_home.exists() else None
        )
        harness = RoleHarness(tmp_path, EXAMPLE_MARKER_ROLE)

        harness.converge({"example_marker_path": str(tmp_path / "marker")})

        if original_mtime is None:
            assert not user_ansible_home.exists(), "Assertion condition failed"
        else:
            assert user_ansible_home.stat().st_mtime_ns == original_mtime, (
                "Assertion condition failed"
            )


class TestHarnessFailures:
    """Exercise the harness failures contract."""

    def test_harness_rejects_collection_path_resolving_outside_workspace(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        """ValueError is raised when collections_path resolves outside the workspace via a symlink."""
        escaped_path = tmp_path / "escaped"
        escaped_path.symlink_to("/etc", target_is_directory=True)

        with pytest.raises(ValueError, match="collections_path escapes workspace"):
            RoleHarness(
                tmp_path,
                EXAMPLE_MARKER_ROLE,
                config=RoleHarnessConfig(collections_path=escaped_path),
            )

    def test_harness_rejects_reserved_reuse_runner_flag(
        self, tmp_path: pathlib.Path
    ) -> None:
        """Verify that harness rejects reserved reuse runner flag."""
        with pytest.raises(ValueError, match="reuse_runner"):
            RoleHarness(tmp_path, EXAMPLE_MARKER_ROLE, reuse_runner=True)

    def test_harness_parses_degenerate_runner_as_incomplete_failure(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        """A runner with no usable stats yields an incomplete domain failure.

        Parameters
        ----------
        tmp_path
            Temporary directory for the harness's isolated runner state.

        Notes
        -----
        A runner that produces no usable task statistics must surface as a
        domain-level ``INCOMPLETE_RESULT`` failure rather than leaking runner
        metadata into the returned result.
        """
        harness = RoleHarness(
            tmp_path,
            EXAMPLE_MARKER_ROLE,
            config=RoleHarnessConfig(runner_run=lambda **_: DegenerateRunner()),
        )

        result = harness.converge({"example_marker_path": str(tmp_path / "marker")})

        assert result == FailedRoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=0,
            argument_errors=(),
            failure_reasons=(
                RoleFailure(
                    RoleFailureKind.INCOMPLETE_RESULT,
                    "role execution did not produce complete task statistics",
                ),
            ),
        ), "Assertion condition failed"

    def test_harness_surfaces_runner_crash_cleanly(
        self,
        tmp_path: pathlib.Path,
    ) -> None:
        """An OSError raised by ansible-runner propagates without being swallowed."""

        def raise_os_error(**_: object) -> typ.NoReturn:
            """Raise the runner crash used by the harness test."""
            msg = "runner failed"
            raise OSError(msg)

        crashing_harness = RoleHarness(
            tmp_path,
            EXAMPLE_MARKER_ROLE,
            config=RoleHarnessConfig(runner_run=raise_os_error),
        )

        with pytest.raises(OSError, match="runner failed"):
            crashing_harness.converge({"example_marker_path": str(tmp_path / "marker")})

    def test_harness_reports_incomplete_runner_results(self) -> None:
        """The harness returns a domain failure for incomplete runner output."""
        runner = DegenerateRunner(
            rc=0,
            status="successful",
            stats={"changed": {"localhost": 1}, "ok": {"localhost": 2}},
            events=(
                {
                    "event": "runner_on_ok",
                    "event_data": {
                        "host": "localhost",
                        "task": "example_marker: write managed marker file",
                        "res": {"changed": True},
                    },
                },
                {"event": "runner_on_ok", "event_data": "malformed"},
                {"event": "playbook_on_stats"},
            ),
        )

        result = _parse_role_result(typ.cast("_RunnerLike", runner))

        assert result == FailedRoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=0,
            argument_errors=(),
            failure_reasons=(
                RoleFailure(
                    RoleFailureKind.INCOMPLETE_RESULT,
                    "role execution did not produce complete task statistics",
                ),
            ),
        ), "incomplete runner output must map to a structured domain failure"
