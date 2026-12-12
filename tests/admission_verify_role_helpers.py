"""Helpers and shared contracts for admission verification regressions."""

from __future__ import annotations

import grp
import json
import os
import typing as typ

import pytest

if typ.TYPE_CHECKING:
    from admission_verify_role_fixtures import VerificationCase as _VerificationCase
    from role_harness import RoleResult

RETRY_COUNT = 3
NOFILE_LIMIT = 4096
TASK_WAIT = "Wait for the supervisor to report its status"
TASK_REPORT_STATUS = "Report the failed supervisor status query"
TASK_READ_LIMITS = "Read the supervisor's effective resource limits"
TASK_READ_GROUP = "Read the device group's id"
TASK_READ_CREDENTIALS = "Read the supervisor's credentials"
TASK_CHECK_MEMBERSHIP = "Require the running supervisor to hold the device group"

type RunnerEvent = dict[str, object]


def event_task_name(event: RunnerEvent) -> str:
    """Read the task name from a runner event when present.

    Parameters
    ----------
    event : RunnerEvent
        Event emitted by the Ansible runner.

    Returns
    -------
    str
        The Ansible task name, or an empty string for other events.
    """
    match event:
        case {"event_data": dict() as event_data}:
            match event_data:
                case {"task": str() as task_name}:
                    return task_name
                case _:
                    return ""
        case _:
            return ""


def _readiness_failure_violations(
    case: _VerificationCase, result: RoleResult
) -> list[str]:
    """Describe failures of the bounded readiness task contract.

    Returns
    -------
    list[str]
        Contract violations collected from the real runner events.
    """
    violations: list[str] = []
    if not result.has_failures():
        violations.append("persistent command failure must fail the role")
    if case.status_attempt_count != RETRY_COUNT + 1:
        violations.append(
            f"expected {RETRY_COUNT + 1} status attempts, got "
            f"{case.status_attempt_count}"
        )
    retry_events = _events_for(case, "runner_retry", TASK_WAIT)
    if len(retry_events) != RETRY_COUNT:
        violations.append("the retry event count must match the configured retries")
    if not _events_for(case, "runner_on_failed", TASK_WAIT):
        violations.append("the readiness task must report its exhausted failure")
    if _events_for(case, "runner_on_ok", TASK_WAIT):
        violations.append("the failed readiness task must never report ok")
    return violations


def _status_failure_diagnostic_violations(case: _VerificationCase) -> list[str]:
    """Describe missing content in the final status-query failure.

    Returns
    -------
    list[str]
        Missing diagnostic fields, if any.
    """
    failures = _events_for(case, "runner_on_failed", TASK_REPORT_STATUS)
    if not failures:
        return ["the rescue must end in a real Ansible failure"]
    message = _event_text(failures[-1])
    required_fields = (
        "4 command attempts",
        "rc=7",
        '{"healthy": false, "cache_mode": "sccache"}',
        "build-limits-status: supervisor socket is missing",
        "ActiveState=active",
        "SubState=running",
        "could not open /run/guild-fixture",
    )
    return [
        f"final diagnostic is missing {field!r}"
        for field in required_fields
        if field not in message
    ]


def _status_failure_continuation_violations(case: _VerificationCase) -> list[str]:
    """Describe tasks incorrectly started after readiness failure.

    Returns
    -------
    list[str]
        Process, credential, or continuation tasks started after readiness.
    """
    prohibited_tasks = (
        TASK_READ_LIMITS,
        TASK_READ_GROUP,
        TASK_READ_CREDENTIALS,
        TASK_CHECK_MEMBERSHIP,
        "Record successful verification continuation",
    )
    started = _started_tasks(case)
    return [
        f"readiness failure continued into {task_name!r}"
        for task_name in prohibited_tasks
        if task_name in started
    ]


def _healthy_status() -> str:
    """Return the smallest status document required by the role contract.

    Returns
    -------
    str
        A healthy supervisor status document in JSON form.
    """
    return json.dumps({"healthy": True, "cache_mode": "sccache"})


def _present_device_group() -> str:
    """Choose a real supplementary group inherited by the child process.

    Returns
    -------
    str
        The name of an inherited supplementary group.
    """
    group_names = {entry.gr_gid: entry.gr_name for entry in grp.getgrall()}
    for gid in os.getgroups():
        if gid in group_names:
            return group_names[gid]
    pytest.skip("the test process has no named supplementary group")
    return ""


def _absent_device_group() -> str:
    """Choose an existing group not inherited by the child process.

    Returns
    -------
    str
        The name of a group missing from the child process credentials.
    """
    supplementary_groups = set(os.getgroups())
    for entry in grp.getgrall():
        if entry.gr_gid not in supplementary_groups:
            return entry.gr_name
    pytest.skip("the system has no group absent from the test process")
    return ""


def _events_for(
    case: _VerificationCase, event_name: str, task_name: str | None
) -> list[RunnerEvent]:
    """Select captured events by kind and, when supplied, task name.

    Returns
    -------
    list[RunnerEvent]
        Matching events in their original order.
    """
    return [
        event
        for event in case.events
        if event.get("event") == event_name
        and (task_name is None or event_task_name(event) == task_name)
    ]


def _started_tasks(case: _VerificationCase) -> list[str]:
    """Return task names in the order Ansible started them.

    Returns
    -------
    list[str]
        Task names from the real Ansible Runner event stream.
    """
    return [
        event_task_name(event)
        for event in case.events
        if event.get("event") == "playbook_on_task_start"
    ]


def _event_text(event: RunnerEvent) -> str:
    """Read an Ansible failure message for diagnostic assertions.

    Returns
    -------
    str
        The raw task message, or a serialized event result when absent.
    """
    match event:
        case {"event_data": dict() as event_data}:
            match event_data:
                case {"res": dict() as result}:
                    match result:
                        case {"msg": str() as message}:
                            return message
                        case _:
                            return json.dumps(result, default=str)
                case {"res": result}:
                    return json.dumps(result, default=str)
                case {"msg": str() as message}:
                    return message
                case _:
                    return json.dumps(event_data, default=str)
        case _:
            return str(event)
