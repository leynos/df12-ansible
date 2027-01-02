"""Run collection roles through ansible-runner under pytest control.

The harness bridges repository pytest tests to real Ansible role execution by
writing isolated runner inputs, constraining Ansible environment variables, and
converting runner output into domain-level ``RoleResult`` objects through the
``runner_support`` parser. Behaviour tests use it to exercise fixture collection
roles without relying on Molecule or the operator's live managed host.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import logging
import pathlib
import typing as typ

import yaml

from . import runner_inputs, runner_streams, runner_support

if typ.TYPE_CHECKING:
    from .runner_models import ArgumentError, ArgumentErrorKind, RoleResult

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_COLLECTIONS_PATH = REPO_ROOT / "tests/role_harness/fixtures/ansible_collections"
LOGGER = logging.getLogger(__name__)


type _RunnerRun = cabc.Callable[..., runner_support._RunnerLike]


@dataclasses.dataclass(frozen=True, slots=True)
class RoleHarnessConfig:
    """Injectable dependencies and paths for a :class:`RoleHarness` instance.

    Parameters
    ----------
    collections_path
        Optional collection root for the role under test.
    repo_root
        Optional repository root that bounds collection-path resolution.
    runner_run
        Callable used internally to invoke ansible-runner. Tests may replace it
        with a deterministic runner double.
    extra_envvars
        Additional environment variables for the runner process.
    roles_path
        Optional role root, such as ``ansible/roles``, so a site-local role can
        be resolved by name. The path must live inside ``repo_root``.
    tasks_from
        Optional task entry point inside the selected role, matching the
        ``import_role`` ``tasks_from`` argument.
    result_registers
        Register names to dump after the role finishes. The harness writes
        their values to :attr:`RoleHarness.outcomes_path` so callers can assert
        per-item outcomes without reaching into runner events.
    """

    collections_path: pathlib.Path | None = None
    repo_root: pathlib.Path | None = None
    runner_run: _RunnerRun = runner_streams.run_playbook
    extra_envvars: dict[str, str] | None = None
    roles_path: pathlib.Path | None = None
    tasks_from: str | None = None
    result_registers: tuple[str, ...] = ()


class RoleHarness:
    """Exercise one Ansible collection role through a private runner adapter.

    Parameters
    ----------
    tmp_path
        Per-test directory used for the harness's isolated runner state.
    role
        Fully qualified collection role name to execute.
    config
        Optional private-runner configuration for deterministic contract tests.
    reuse_runner
        Reserved compatibility flag. Passing ``True`` raises ``ValueError``.

    Notes
    -----
    ``converge``, ``check``, ``idempotence`` and ``expect_arg_spec_error`` are
    the observable API. They return typed domain results; runner paths,
    environment mappings, process data and raw events remain private.

    Examples
    --------
    Each example runs a real role through ansible-runner against a collection
    on disk, which a docstring cannot supply, so none of them is executed.

    >>> harness = RoleHarness(tmp_path, "namespace.collection.role")  # doctest: +SKIP
    >>> result = harness.converge({"role_option": "value"})  # doctest: +SKIP
    >>> result.is_successful()  # doctest: +SKIP
    True
    """

    def __init__(
        self,
        tmp_path: pathlib.Path,
        role: str,
        *,
        config: RoleHarnessConfig | None = None,
        reuse_runner: bool = False,
    ) -> None:
        """Initialize isolated runner state for one collection role.

        Raises
        ------
        ValueError
            If reuse is requested or the configured collections path is outside
            the repository workspace.
        """
        if reuse_runner:
            msg = "reuse_runner is reserved for future fixtures"
            raise ValueError(msg)

        resolved_config = config or RoleHarnessConfig()
        self._tmp_path = tmp_path
        self._role = role
        self._role_tasks_from = resolved_config.tasks_from
        self._result_registers = resolved_config.result_registers
        self._outcomes_path = tmp_path / "outcomes.json"
        self._private_data_dir = tmp_path / "_runner"
        self._inventory_path = self._private_data_dir / "inventory" / "hosts.ini"
        self._playbook_path = self._private_data_dir / "project" / "wrapper.yml"
        self._ansible_config_path = self._private_data_dir / "ansible.cfg"
        self._repo_root = (resolved_config.repo_root or REPO_ROOT).resolve(strict=True)
        self._runner_run = resolved_config.runner_run
        self._collections_path = runner_inputs.validate_collections_path(
            resolved_config.collections_path or DEFAULT_COLLECTIONS_PATH,
            repo_root=self._repo_root,
        )
        self._roles_path = runner_inputs.validate_optional_path(
            resolved_config.roles_path, repo_root=self._repo_root
        )
        self._envvars = runner_inputs.build_envvars(
            tmp_path=tmp_path,
            collections_path=self._collections_path,
            roles_path=self._roles_path,
            ansible_config_path=self._ansible_config_path,
        )
        # Merge caller-supplied variables last so an optional plugin such as a
        # notification callback can be selected without losing the isolation.
        self._envvars.update(resolved_config.extra_envvars or {})

    @property
    def outcomes_path(self) -> pathlib.Path:
        """Path receiving recorded register outcomes.

        Returns
        -------
        pathlib.Path
            File inside the harness's temporary directory. It exists only when
            ``result_registers`` is configured and the run reached the recorder.
        """
        return self._outcomes_path

    def converge(
        self, role_vars: dict[str, object], *, _cmdline: str | None = None
    ) -> RoleResult:
        """Run a role normally and return its domain result.

        Parameters
        ----------
        role_vars
            YAML-safe mapping of variables accepted by the role under test.
        _cmdline
            Internal Ansible command-line override used by :meth:`check`.

        Returns
        -------
        RoleResult
            A :class:`SuccessfulRoleResult` or :class:`FailedRoleResult` with
            task counts, argument errors, and domain failure reasons.

        Raises
        ------
        OSError
            If ansible-runner cannot be invoked.

        Examples
        --------
        Illustrative, for the reason given on the class.

        >>> result = harness.converge(  # doctest: +SKIP
        ...     {"example_marker_path": "/tmp/marker"}
        ... )
        >>> result.is_successful()  # doctest: +SKIP
        True
        """
        self._ensure_environment_directories()
        self._write_runner_inputs(role_vars)
        # ansible-runner stores the command line it is given in env/cmdline and
        # reads it back when a later run passes none, so a converge after a
        # check would otherwise still run with --check.
        if _cmdline is None:
            (self._private_data_dir / "env" / "cmdline").unlink(missing_ok=True)
        LOGGER.debug(
            "starting role harness run",
            extra={
                "role": self._role,
                "private_data_dir": str(self._private_data_dir),
                "cmdline": _cmdline,
            },
        )
        runner_started = False
        try:
            with (
                runner_support.isolated_runner_environment(),
                runner_support.bounded_descriptor_limit(),
            ):
                runner_started = True
                runner = self._runner_run(
                    private_data_dir=str(self._private_data_dir),
                    playbook=str(self._playbook_path),
                    inventory=str(self._inventory_path),
                    envvars=self._envvars,
                    quiet=True,
                    cmdline=_cmdline,
                )
        except OSError:
            LOGGER.exception(
                "ansible-runner invocation failed"
                if runner_started
                else "ansible-runner could not be prepared",
                extra={
                    "role": self._role,
                    "private_data_dir": str(self._private_data_dir),
                },
            )
            raise
        return runner_support._parse_role_result(
            runner, runner_streams.read_windows(runner)
        )

    def check(self, role_vars: dict[str, object]) -> RoleResult:
        """Run a role in Ansible check mode.

        Parameters
        ----------
        role_vars
            YAML-safe mapping of variables accepted by the role under test.

        Returns
        -------
        RoleResult
            Domain result for the check-mode role execution.

        Examples
        --------
        Illustrative, for the reason given on the class.

        >>> result = harness.check(  # doctest: +SKIP
        ...     {"example_marker_path": "/tmp/marker"}
        ... )
        >>> result.changed_count >= 0  # doctest: +SKIP
        True
        """
        return self.converge(role_vars, _cmdline="--check")

    @staticmethod
    def _assert_converge_succeeded(result: RoleResult) -> None:
        """Raise unless the run completed successfully."""  # ruff: ignore[docstring-missing-exception] - Internal helper has a concise local contract.
        if not result.is_successful():
            raise AssertionError(result)

    def idempotence(self, role_vars: dict[str, object]) -> RoleResult:
        """Run the role twice and assert the second run is unchanged.

        Parameters
        ----------
        role_vars : dict[str, object]
            Mapping of role variable names to values used for both runs.

        Returns
        -------
        RoleResult
            Parsed result from the unchanged second run.

        Raises
        ------
        AssertionError
            If either run fails or the second run reports changes.
        """
        first_result = self.converge(role_vars)
        self._assert_converge_succeeded(first_result)
        second_result = self.converge(role_vars)
        self._assert_converge_succeeded(second_result)
        if second_result.changed_count != 0:
            raise AssertionError(second_result)
        return second_result

    def expect_arg_spec_error(
        self,
        role_vars: dict[str, object],
        *,
        variable: str,
        kind: ArgumentErrorKind,
    ) -> RoleResult:
        """Assert that a role invocation fails with the requested spec error.

        Parameters
        ----------
        role_vars : dict[str, object]
            Mapping of role variable names to values used for the run.
        variable : str
            Argument-spec variable expected in the validation error.
        kind : ArgumentErrorKind
            Error category expected for the variable.

        Returns
        -------
        RoleResult
            Parsed result containing the requested argument-spec error.
        """
        result = self.converge(role_vars)
        self._assert_arg_spec_failure(result, variable=variable, kind=kind)
        return result

    @staticmethod
    def _has_matching_arg_error(
        errors: tuple[ArgumentError, ...],
        variable: str,
        kind: ArgumentErrorKind,
    ) -> bool:
        """Return whether *errors* contains the requested error."""  # ruff: ignore[docstring-missing-returns] - Internal helper has a concise local contract.
        return any(e.variable == variable and e.kind == kind for e in errors)

    @staticmethod
    def _assert_arg_spec_failure(
        result: RoleResult,
        *,
        variable: str,
        kind: ArgumentErrorKind,
    ) -> None:
        """Raise unless the result contains the expected argument-spec error.

        Raises
        ------
        AssertionError
            If the run succeeded or does not contain the requested error.
        """
        if result.is_successful():
            raise AssertionError(result)
        if not RoleHarness._has_matching_arg_error(
            result.argument_errors, variable, kind
        ):
            raise AssertionError(result.argument_errors)

    def _write_runner_inputs(self, role_vars: dict[str, object]) -> None:
        """Write runner input files into the private data directory."""
        # A failed run must not expose the previous run's recorded outcomes.
        self.outcomes_path.unlink(missing_ok=True)
        runner_inputs.write_runner_inputs(
            runner_inputs.RunnerInputPaths(
                private_data_dir=self._private_data_dir,
                ansible_config_path=self._ansible_config_path,
                inventory_path=self._inventory_path,
                playbook_path=self._playbook_path,
                outcomes_path=self.outcomes_path,
            ),
            runner_inputs.RunnerInputRun(
                role=self._role,
                role_vars=role_vars,
                tasks_from=self._role_tasks_from,
                registers=self._result_registers,
            ),
        )

    def read_outcomes(self) -> dict[str, object] | None:
        """Return the recorded register outcomes, or ``None`` when absent.

        Returns
        -------
        dict[str, object] | None
            Mapping of register name to recorded task result, or ``None`` when
            no result registers were configured or the run did not write them.

        Raises
        ------
        TypeError
            If the recorded file is not a mapping.
        """
        if not self.outcomes_path.exists():
            return None
        loaded = yaml.safe_load(self.outcomes_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            msg = "role harness outcomes must be a mapping"
            raise TypeError(msg)
        return typ.cast("dict[str, object]", loaded)

    def _ensure_environment_directories(self) -> None:
        """Create the writable directories required for an isolated runner run."""
        for path in runner_inputs.environment_directories(self._tmp_path):
            path.mkdir(parents=True, exist_ok=True)
