"""Define infrastructure-free results for role-harness callers.

The private runner adapter constructs these immutable values after consuming
ansible-runner process metadata, statistics and event dictionaries. Callers
therefore assert task counts, classified argument errors and stable failure
reasons without coupling tests to the runner implementation.

Examples
--------
Construct a successful result and inspect its domain outcome without
accessing runner data:

>>> result = SuccessfulRoleResult(
...     changed_count=1,
...     ok_count=2,
...     failed_count=0,
...     argument_errors=(),
... )
>>> result.is_successful(), result.has_failures()
(True, False)
"""

import abc
import dataclasses
import enum
import typing as typ

type ArgumentErrorKind = typ.Literal["missing", "type", "choices", "other"]


@dataclasses.dataclass(frozen=True, slots=True)
class ArgumentError:
    """A normalized role argument-spec validation error.

    Parameters
    ----------
    variable
        Argument name when the validation error identifies one.
    kind
        Normalized category of the argument-spec error.
    message
        Original validation message preserved for diagnostics.

    Examples
    --------
    >>> error = ArgumentError(
    ...     variable="example_marker_path",
    ...     kind="missing",
    ...     message="missing required argument",
    ... )
    >>> error.kind, error.variable
    ('missing', 'example_marker_path')
    """

    variable: str
    kind: ArgumentErrorKind
    message: str


class RoleFailureKind(enum.StrEnum):
    """Stable categories for unsuccessful role executions.

    INCOMPLETE_RESULT indicates that the adapter could not construct task
    statistics. EXECUTION indicates an unsuccessful role execution, and
    TASK_FAILURES records failed Ansible tasks.

    Examples
    --------
    >>> RoleFailureKind.EXECUTION.value
    'execution'
    """

    INCOMPLETE_RESULT = "incomplete_result"
    EXECUTION = "execution"
    TASK_FAILURES = "task_failures"


@dataclasses.dataclass(frozen=True, slots=True)
class RoleFailure:
    """A structured reason why a role execution did not succeed.

    Parameters
    ----------
    kind
        Stable failure category for test assertions.
    message
        Human-readable domain diagnostic that does not expose runner details.

    Examples
    --------
    >>> failure = RoleFailure(
    ...     kind=RoleFailureKind.TASK_FAILURES,
    ...     message="1 task failed",
    ... )
    >>> failure.kind is RoleFailureKind.TASK_FAILURES
    True
    """

    kind: RoleFailureKind
    message: str


def _validate_task_failure_reason(
    failed_count: int,
    failure_reasons: tuple[RoleFailure, ...],
) -> None:
    """Ensure task-failure reasons match the failed-task count.

    Raises
    ------
    ValueError
        If task-failure reasons contradict the failed-task count.
    """
    has_task_failures_reason = any(
        reason.kind is RoleFailureKind.TASK_FAILURES for reason in failure_reasons
    )
    if (failed_count > 0) == has_task_failures_reason:
        return
    if failed_count > 0:
        msg = "FailedRoleResult requires TASK_FAILURES for failed tasks"
    else:
        msg = "FailedRoleResult cannot include TASK_FAILURES without failed tasks"
    raise ValueError(msg)


@dataclasses.dataclass(frozen=True, slots=True)
class RoleResult(abc.ABC):
    """Abstract domain state returned by a role-harness execution.

    Parameters
    ----------
    changed_count
        Number of changed task results reported by the role execution.
    ok_count
        Number of successful task results reported by the role execution.
    failed_count
        Number of failed task results reported by the role execution.
    argument_errors
        Normalized role argument-spec validation errors.

    Notes
    -----
    Instances are represented by SuccessfulRoleResult or FailedRoleResult.
    Runner process metadata and raw events remain private to the harness
    adapter.

    Examples
    --------
    Construct one of the concrete result types and use the shared outcome
    predicates:

    >>> result = SuccessfulRoleResult(
    ...     changed_count=0,
    ...     ok_count=1,
    ...     failed_count=0,
    ...     argument_errors=(),
    ... )
    >>> isinstance(result, RoleResult)
    True
    """

    changed_count: int
    ok_count: int
    failed_count: int
    argument_errors: tuple[ArgumentError, ...]

    def __post_init__(self) -> None:
        """Reject invalid task counts.

        Raises
        ------
        ValueError
            If any task count is negative.
        """
        task_counts = (self.changed_count, self.ok_count, self.failed_count)
        if any(count < 0 for count in task_counts):
            msg = "RoleResult task counts cannot be negative"
            raise ValueError(msg)

    @abc.abstractmethod
    def is_successful(self) -> bool:
        """Return whether this result represents a successful role execution.

        Returns
        -------
        bool
            True for SuccessfulRoleResult; otherwise False.
        """
        raise NotImplementedError

    @abc.abstractmethod
    def has_failures(self) -> bool:
        """Return whether this result represents an unsuccessful execution.

        Returns
        -------
        bool
            True for FailedRoleResult; otherwise False.
        """
        raise NotImplementedError


@dataclasses.dataclass(frozen=True, slots=True)
class SuccessfulRoleResult(RoleResult):
    """Domain result for a successfully completed role execution.

    Raises
    ------
    ValueError
        If the result includes failed tasks, which contradicts its outcome.

    Examples
    --------
    >>> result = SuccessfulRoleResult(
    ...     changed_count=1,
    ...     ok_count=2,
    ...     failed_count=0,
    ...     argument_errors=(),
    ... )
    >>> result.is_successful(), result.has_failures()
    (True, False)
    """

    def __post_init__(self) -> None:
        """Reject a successful result that reports failed tasks.

        Raises
        ------
        ValueError
            If the result reports one or more failed tasks.
        """
        # slots=True makes the decorator return a new class, so zero-argument
        # super() would bind the pre-decoration class and fail at run time.
        super(SuccessfulRoleResult, self).__post_init__()  # pylint: disable=super-with-arguments
        if self.failed_count > 0:
            msg = "SuccessfulRoleResult cannot include failed tasks"
            raise ValueError(msg)

    def is_successful(self) -> bool:
        """Return whether this result represents a successful execution.

        Returns
        -------
        bool
            ``True`` because this is a successful domain result.
        """
        return isinstance(self, SuccessfulRoleResult)

    def has_failures(self) -> bool:
        """Return whether this result represents an unsuccessful execution.

        Returns
        -------
        bool
            ``False`` because this is a successful domain result.
        """
        return isinstance(self, FailedRoleResult)


@dataclasses.dataclass(frozen=True, slots=True, repr=False)
class RunDiagnostics:
    """What a failed run was doing when it stopped.

    Parameters
    ----------
    exit_status
        Exit status of the Ansible process, or ``None`` when unknown.
    state
        The runner's word for how the run ended.
    last_task
        Name of the last task started, or ``None`` when none started.
    output_tail
        End of Ansible's display output.
    error_tail
        End of its standard error.

    Examples
    --------
    >>> print(RunDiagnostics(4, "failed", None, "no such role", ""))
    <BLANKLINE>
    exit status: 4; state: failed; last task started: none
    --- output (end) ---
    no such role
    --- standard error (end) ---
    <BLANKLINE>
    """

    exit_status: int | None
    state: str
    last_task: str | None
    output_tail: str
    error_tail: str

    def __repr__(self) -> str:
        """Lay the report out for an assertion message.

        Returns
        -------
        str
            One heading line, then the two streams.
        """
        last = "none" if self.last_task is None else repr(self.last_task)
        return (
            f"\nexit status: {self.exit_status}; state: {self.state}; "
            f"last task started: {last}\n"
            f"--- output (end) ---\n{self.output_tail}\n"
            f"--- standard error (end) ---\n{self.error_tail}"
        )


@dataclasses.dataclass(frozen=True, slots=True)
class FailedRoleResult(RoleResult):
    """Domain result for an unsuccessful role execution.

    Parameters
    ----------
    changed_count
        Number of changed task results reported by the role execution.
    ok_count
        Number of successful task results reported by the role execution.
    failed_count
        Number of failed task results reported by the role execution.
    argument_errors
        Normalized role argument-spec validation errors.
    failure_reasons
        Stable, structured reasons describing the unsuccessful execution.
    diagnostics
        What the run was doing when it stopped, for a person to read.

    Raises
    ------
    ValueError
        If no failure reason is supplied, or task-failure reasons contradict
        ``failed_count``.

    Examples
    --------
    >>> result = FailedRoleResult(
    ...     changed_count=0,
    ...     ok_count=1,
    ...     failed_count=1,
    ...     argument_errors=(),
    ...     failure_reasons=(
    ...         RoleFailure(
    ...             kind=RoleFailureKind.TASK_FAILURES,
    ...             message="1 task failed",
    ...         ),
    ...     ),
    ... )
    >>> result.failure_reasons[0].kind is RoleFailureKind.TASK_FAILURES
    True
    """

    failure_reasons: tuple[RoleFailure, ...]
    # For a reader, not for comparison: equal outcomes stay equal.
    diagnostics: RunDiagnostics | None = dataclasses.field(default=None, compare=False)

    def __post_init__(self) -> None:
        """Reject a failed result that does not explain its domain failure.

        Raises
        ------
        ValueError
            If no reason is supplied or task-failure reasons contradict counts.
        """
        # slots=True makes the decorator return a new class, so zero-argument
        # super() would bind the pre-decoration class and fail at run time.
        super(FailedRoleResult, self).__post_init__()  # pylint: disable=super-with-arguments
        if not self.failure_reasons:
            msg = "FailedRoleResult requires at least one failure reason"
            raise ValueError(msg)
        _validate_task_failure_reason(self.failed_count, self.failure_reasons)

    def is_successful(self) -> bool:
        """Return whether this result represents a successful execution.

        Returns
        -------
        bool
            ``False`` because this is an unsuccessful domain result.
        """
        return isinstance(self, SuccessfulRoleResult)

    def has_failures(self) -> bool:
        """Return whether this result represents an unsuccessful execution.

        Returns
        -------
        bool
            ``True`` because this is an unsuccessful domain result.
        """
        return isinstance(self, FailedRoleResult)
