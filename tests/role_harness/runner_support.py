"""Low-level parsing and environment helpers for the role harness."""

from __future__ import annotations

import contextlib
import logging
import os
import pathlib
import re
import resource
import typing as typ

from . import runner_diagnostics
from .run_report import RunWindows
from .runner_models import (
    ArgumentError,
    FailedRoleResult,
    RoleFailure,
    RoleFailureKind,
    RoleResult,
    SuccessfulRoleResult,
)
from .runner_streams import StreamSource

if typ.TYPE_CHECKING:
    import collections.abc as cabc


MISSING_ARGUMENTS_RE = re.compile(r"missing required arguments: (?P<variables>.+)")
TYPE_ARGUMENT_RE = re.compile(r"argument '(?P<variable>[^']+)' is of type ")
CHOICES_ARGUMENT_RE = re.compile(r"value of (?P<variable>[^ ]+) must be one of: ")
LOGGER = logging.getLogger(__name__)

# ptyprocess, under pexpect, under ansible-runner, closes every descriptor up to
# the soft descriptor limit in the child it forks. With the million-descriptor
# limits common on developer machines and CI runners that is a million close(2)
# calls per role run, a large share of each run's CPU time. A role run needs a
# few dozen descriptors, so the runner is started with a modest soft limit.
RUNNER_DESCRIPTOR_SOFT_LIMIT: typ.Final = 4096

type _RunnerEvent = dict[str, object]


class _RunnerLike(StreamSource, typ.Protocol):
    """Subset of ansible-runner output consumed by the harness.

    The parser reads the four attributes here; the harness reads the two
    streams before it calls the parser.
    """

    rc: int
    status: str
    stats: object
    events: cabc.Iterable[object]


def yaml_safe_mapping(values: dict[str, object]) -> dict[str, object]:
    """Return a copy of *values* with Path values converted to strings.

    Returns
    -------
    dict[str, object]
        Mapping recursively converted to YAML-safe values.
    """
    return {key: _yaml_safe_value(value) for key, value in values.items()}


def _is_ambient_runner_variable(name: str) -> bool:
    """Return whether *name* must be isolated from an Ansible runner process.

    Returns
    -------
    bool
        ``True`` for ambient Ansible or Python path variables; otherwise,
        ``False``.
    """
    return name.startswith("ANSIBLE_") or name == "PYTHONPATH"


@contextlib.contextmanager
def isolated_runner_environment() -> cabc.Iterator[None]:
    """Temporarily remove ambient Ansible and Python path variables."""
    scrubbed_names = [name for name in os.environ if _is_ambient_runner_variable(name)]
    saved_values = {name: os.environ[name] for name in scrubbed_names}
    for name in scrubbed_names:
        del os.environ[name]
    try:
        yield
    finally:
        active_scrubbed_names = [
            name for name in os.environ if _is_ambient_runner_variable(name)
        ]
        for name in active_scrubbed_names:
            os.environ.pop(name, None)
        os.environ.update(saved_values)


def _yaml_safe_value(value: object) -> object:
    """Recursively convert Path objects to strings for YAML serialisation.

    Returns
    -------
    object
        Value with nested paths converted to strings and other values retained.
    """
    match value:
        case pathlib.Path():
            return str(value)
        case dict():
            return {key: _yaml_safe_value(nested) for key, nested in value.items()}
        case list():
            return [_yaml_safe_value(nested) for nested in value]
        case tuple():
            return tuple(_yaml_safe_value(nested) for nested in value)
        case _:
            return value


def _iter_events(events: cabc.Iterable[object]) -> cabc.Iterator[_RunnerEvent]:
    """Yield only dictionary events from a runner result.

    Yields
    ------
    _RunnerEvent
        Each dictionary-shaped event in ``events``.
    """
    for event in events:
        if isinstance(event, dict):
            yield typ.cast("_RunnerEvent", event)


def _sum_stat(stats: object, key: str) -> int:
    """Sum integer host-stat values for *key* across all hosts.

    Returns
    -------
    int
        Sum of integer values under ``key`` for all host mappings.
    """
    if not isinstance(stats, dict):
        return 0
    values = stats.get(key, {})
    if not isinstance(values, dict):
        return 0
    return sum(value for value in values.values() if isinstance(value, int))


def _has_complete_stats(stats: object) -> bool:
    """Return whether every task count has mapping-shaped statistics.

    Returns
    -------
    bool
        True when changed, ok, and failures statistics are mappings.
    """
    if not isinstance(stats, dict):
        return False
    return all(
        isinstance(stats.get(key), dict) for key in ("changed", "ok", "failures")
    )


def _failure_reasons(
    *, rc: int, status: str, failed_count: int
) -> tuple[RoleFailure, ...]:
    """Return domain failures derived from a completed runner result.

    Returns
    -------
    tuple[RoleFailure, ...]
        Stable reasons for execution or task failures.
    """
    reasons: list[RoleFailure] = []
    if rc != 0 or status != "successful":
        reasons.append(
            RoleFailure(
                RoleFailureKind.EXECUTION,
                "role execution did not complete successfully",
            )
        )
    if failed_count > 0:
        reasons.append(
            RoleFailure(
                RoleFailureKind.TASK_FAILURES,
                "role execution reported failed tasks",
            )
        )
    return tuple(reasons)


def _parse_role_result(
    runner: _RunnerLike, windows: RunWindows | None = None
) -> RoleResult:
    """Parse runner output into a structured domain result.

    Parameters
    ----------
    runner
        Process metadata, statistics and events of the run.
    windows
        The end of the run's output streams, already read, for the report of a
        failed run; none when omitted.

    Returns
    -------
    RoleResult
        Successful or failed domain result with task counts and reasons.
    """
    windows = windows or RunWindows()
    events = tuple(_iter_events(runner.events))
    stats = runner.stats or {}
    has_stats_event = any(event.get("event") == "playbook_on_stats" for event in events)
    argument_errors = tuple(_collect_argument_errors(events))
    LOGGER.debug(
        "parsed role harness runner result",
        extra={
            "rc": runner.rc,
            "status": runner.status,
            "event_count": len(events),
            "has_stats_event": has_stats_event,
        },
    )

    if not _has_complete_stats(stats) or not has_stats_event:
        LOGGER.warning(
            "runner result is missing stats or playbook_on_stats event",
            extra={
                "rc": runner.rc,
                "status": runner.status,
                "event_count": len(events),
                "has_stats": bool(stats),
                "has_stats_event": has_stats_event,
            },
        )
        return FailedRoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=0,
            argument_errors=argument_errors,
            failure_reasons=(
                RoleFailure(
                    RoleFailureKind.INCOMPLETE_RESULT,
                    "role execution did not produce complete task statistics",
                ),
            ),
            diagnostics=runner_diagnostics.describe(
                runner.rc, runner.status, events, windows
            ),
        )

    changed_count = _sum_stat(stats, "changed")
    ok_count = _sum_stat(stats, "ok")
    failed_count = _sum_stat(stats, "failures")
    failure_reasons = _failure_reasons(
        rc=runner.rc,
        status=runner.status,
        failed_count=failed_count,
    )
    if failure_reasons:
        return FailedRoleResult(
            changed_count=changed_count,
            ok_count=ok_count,
            failed_count=failed_count,
            argument_errors=argument_errors,
            failure_reasons=failure_reasons,
            diagnostics=runner_diagnostics.describe(
                runner.rc, runner.status, events, windows
            ),
        )
    return SuccessfulRoleResult(
        changed_count=changed_count,
        ok_count=ok_count,
        failed_count=failed_count,
        argument_errors=argument_errors,
    )


def _collect_argument_errors(
    events: tuple[_RunnerEvent, ...],
) -> cabc.Iterator[ArgumentError]:
    """Yield classified argument-spec errors from all runner events.

    Yields
    ------
    ArgumentError
        Normalized classification for each argument-spec error.
    """
    for event in events:
        for raw_error in _extract_argument_errors_from_event(event):
            yield from _classify_argument_error(raw_error)


def _extract_argument_errors_from_event(event: _RunnerEvent) -> list[str]:
    """Return raw argument-error strings from one runner event.

    Returns
    -------
    list[str]
        String argument errors found in the event's result payload.
    """
    event_data = event.get("event_data", {})
    if not isinstance(event_data, dict):
        return []
    result = event_data.get("res", {})
    if not isinstance(result, dict):
        return []
    argument_errors = result.get("argument_errors", ())
    if not isinstance(argument_errors, list):
        return []
    return [err for err in argument_errors if isinstance(err, str)]


def _classify_argument_error(message: str) -> cabc.Iterator[ArgumentError]:
    """Classify one raw argument-spec error string.

    Yields
    ------
    ArgumentError
        Normalized error classification derived from ``message``.
    """
    missing_match = MISSING_ARGUMENTS_RE.search(message)
    if missing_match:
        for variable in missing_match.group("variables").split(","):
            yield ArgumentError(
                variable=variable.strip(),
                kind="missing",
                message=message,
            )
        return

    type_match = TYPE_ARGUMENT_RE.search(message)
    if type_match:
        yield ArgumentError(
            variable=type_match.group("variable"),
            kind="type",
            message=message,
        )
        return

    choices_match = CHOICES_ARGUMENT_RE.search(message)
    if choices_match:
        yield ArgumentError(
            variable=choices_match.group("variable"),
            kind="choices",
            message=message,
        )
        return

    yield ArgumentError(variable="", kind="other", message=message)


@contextlib.contextmanager
def bounded_descriptor_limit(
    limit: int = RUNNER_DESCRIPTOR_SOFT_LIMIT,
) -> cabc.Iterator[None]:
    """Temporarily lower the soft descriptor limit to at most *limit*.

    Children forked while the context is active inherit the lowered limit. A
    limit already at or below *limit* is left alone, and the original soft
    limit is restored on exit.
    """
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    exceeds = soft == resource.RLIM_INFINITY or soft > limit
    if not exceeds:
        yield
        return
    resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
