"""Exercise admission verification through real Ansible task execution."""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest
from admission_verify_role_helpers import (
    TASK_CHECK_MEMBERSHIP,
    TASK_READ_CREDENTIALS,
    TASK_READ_GROUP,
    TASK_READ_LIMITS,
    TASK_WAIT,
    _absent_device_group,
    _event_text,
    _events_for,
    _healthy_status,
    _present_device_group,
    _readiness_failure_violations,
    _started_tasks,
    _status_failure_continuation_violations,
    _status_failure_diagnostic_violations,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from admission_verify_role_fixtures import VerificationCase as _VerificationCase
    from syrupy.assertion import SnapshotAssertion

pytest_plugins = ("admission_verify_role_fixtures",)


@settings(
    max_examples=6,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    retries=st.integers(min_value=0, max_value=3),
    failures=st.integers(min_value=0, max_value=4),
)
def test_readiness_respects_retry_budget_for_status_sequences(
    verification_case: _VerificationCase, retries: int, failures: int
) -> None:
    """Readiness stops at the first success or the configured attempt limit."""
    verification_case.role_variables["admission_status_retries"] = retries
    failure: dict[str, object] = {
        "rc": 7,
        "stdout": "",
        "stderr": "socket is not ready",
    }
    success: dict[str, object] = {"rc": 0, "stdout": _healthy_status(), "stderr": ""}
    result = verification_case.run([failure] * failures + [success])
    succeeded = failures <= retries
    assert result.is_successful() == succeeded, (
        "success must fit within the retry budget"
    )
    assert verification_case.status_attempt_count == min(failures + 1, retries + 1), (
        "attempts must stop at success or exhaustion"
    )
    assert len(_events_for(verification_case, "runner_retry", TASK_WAIT)) == min(
        failures, retries
    ), "retry events must match failed attempts before the final attempt"
    assert verification_case.sentinel.exists() == succeeded, (
        "continuation must occur only after readiness succeeds"
    )
    if not succeeded:
        assert TASK_READ_CREDENTIALS not in _started_tasks(verification_case), (
            "exhausted readiness must block credential checks"
        )
        assert "socket is not ready" in "\n".join(
            _event_text(event)
            for event in _events_for(verification_case, "runner_on_failed", None)
        ), "exhaustion must preserve the final status error"


@dataclasses.dataclass(frozen=True, slots=True)
class _StatusDocumentCase:
    """Inputs and expected diagnosis for one status-document regression."""

    stdout: str
    expected: str
    failure_task: str


def test_status_failure_exhaustion_fails_before_credential_checks(
    verification_case: _VerificationCase,
) -> None:
    """A persistent status failure must stop at readiness with its evidence."""
    result = verification_case.run(
        [
            {
                "rc": 7,
                "stdout": '{"healthy": false, "cache_mode": "sccache"}',
                "stderr": "build-limits-status: supervisor socket is missing",
            }
        ],
        device_group=_present_device_group(),
    )

    violations = _readiness_failure_violations(verification_case, result)
    violations.extend(_status_failure_diagnostic_violations(verification_case))
    violations.extend(_status_failure_continuation_violations(verification_case))
    assert not violations, "\n".join(violations)
    assert not verification_case.sentinel.exists(), (
        "failed readiness must not write the continuation sentinel"
    )


def test_transient_status_failures_recover_within_the_retry_budget(
    verification_case: _VerificationCase,
) -> None:
    """Transient command errors may recover before the retry budget expires."""
    result = verification_case.run([
        {"rc": 7, "stdout": "", "stderr": "socket is not ready"},
        {"rc": 7, "stdout": "", "stderr": "socket is not ready"},
        {"rc": 0, "stdout": _healthy_status(), "stderr": ""},
    ])

    assert result.is_successful(), result
    assert verification_case.status_attempt_count == 3, (
        "two transient failures should be followed by one successful query"
    )
    assert len(_events_for(verification_case, "runner_retry", TASK_WAIT)) == 2, (
        "Ansible should record one retry event per transient failure"
    )
    assert "Record successful verification continuation" in _started_tasks(
        verification_case
    ), "the role should continue after the status command succeeds"
    assert verification_case.sentinel.exists(), (
        "successful verification should continue"
    )
    assert result.changed_count == 0, "successful verification remains read-only"


def test_immediate_status_success_does_not_retry(
    verification_case: _VerificationCase,
) -> None:
    """An already-ready supervisor needs exactly one status query."""
    result = verification_case.run([
        {"rc": 0, "stdout": _healthy_status(), "stderr": ""}
    ])

    assert result.is_successful(), result
    assert verification_case.status_attempt_count == 1, (
        "an immediate success should issue only one status query"
    )
    assert not _events_for(verification_case, "runner_retry", TASK_WAIT), (
        "an immediate success should not emit retry events"
    )
    assert verification_case.sentinel.exists(), (
        "successful verification should continue"
    )
    assert result.changed_count == 0, "successful verification remains read-only"


@pytest.mark.parametrize(
    "case",
    [
        _StatusDocumentCase(
            "{not-json",
            "status output is not valid JSON",
            "Report malformed supervisor status JSON",
        ),
        _StatusDocumentCase(
            "[]",
            "JSON object",
            "Require a JSON object in the supervisor status",
        ),
        _StatusDocumentCase(
            '{"healthy": true}',
            "cache_mode",
            "Require complete supervisor status fields",
        ),
        _StatusDocumentCase(
            '{"healthy": false, "cache_mode": "sccache"}',
            "unhealthy status",
            "Require a healthy supervisor status",
        ),
        _StatusDocumentCase(
            '{"healthy": true, "cache_mode": "direct"}',
            "cache mode direct, expected sccache",
            "Require the configured supervisor cache mode",
        ),
    ],
    ids=["malformed", "non-mapping", "incomplete", "unhealthy", "cache-mode"],
)
def test_invalid_status_documents_fail_before_process_checks(
    verification_case: _VerificationCase,
    case: _StatusDocumentCase,
    snapshot: SnapshotAssertion,
) -> None:
    """Invalid, incomplete, or mismatched JSON receives its own diagnosis."""
    result = verification_case.run([
        {"rc": 0, "stdout": case.stdout, "stderr": "status diagnostic stderr"}
    ])

    assert result.has_failures(), result
    failures = _events_for(verification_case, "runner_on_failed", case.failure_task)
    assert failures, f"the failure should be reported by {case.failure_task!r}"
    diagnostic = "\n".join(_event_text(event) for event in failures)
    assert case.expected in diagnostic, (
        "the status document should produce its specific diagnostic"
    )
    assert diagnostic == snapshot, "the reviewed status diagnostic must stay complete"
    started = _started_tasks(verification_case)
    assert TASK_READ_LIMITS not in started, "invalid status must stop process checks"
    assert TASK_READ_GROUP not in started, "invalid status must stop group lookups"
    assert TASK_READ_CREDENTIALS not in started, (
        "invalid status must stop credential reads"
    )
    assert TASK_CHECK_MEMBERSHIP not in started, (
        "invalid status must stop membership checks"
    )
    assert not verification_case.sentinel.exists(), (
        "invalid status must stop continuation"
    )


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        (
            {
                "ActiveState": "activating",
                "SubState": "auto-restart",
                "MainPID": "0",
            },
            "ActiveState=activating",
        ),
        (
            {
                "ActiveState": "failed",
                "SubState": "dead",
                "MainPID": "99999999",
                "Result": "exit-code",
                "ExecMainStatus": "1",
            },
            "ActiveState=failed",
        ),
    ],
    ids=["restarting-without-pid", "exited-process"],
)
def test_nonrunning_supervisor_is_not_diagnosed_as_a_group_failure(
    verification_case: _VerificationCase,
    properties: dict[str, str],
    expected: str,
) -> None:
    """A missing process is a service-state failure, never a group failure."""
    if expected == "ActiveState=failed":
        verification_case.supervisor.stop()
        properties["MainPID"] = str(verification_case.supervisor.pid)

    result = verification_case.run(
        [{"rc": 0, "stdout": _healthy_status(), "stderr": ""}],
        properties=properties,
        device_group="guild",
    )

    assert result.has_failures(), result
    failure = _events_for(verification_case, "runner_on_failed", None)[-1]
    message = _event_text(failure)
    assert expected in message, "the missing process should report its service state"
    assert "journalctl --user --unit buildlimits-supervisor.service" in message, (
        "the service-state diagnosis should direct operators to the journal"
    )
    assert "group" not in message.lower(), (
        "a stopped process has no credential diagnosis"
    )
    assert TASK_READ_GROUP not in _started_tasks(verification_case), (
        "a stopped process must not trigger a group lookup"
    )


def test_running_supervisor_without_device_group_gets_membership_diagnosis(
    verification_case: _VerificationCase,
) -> None:
    """Only a running process with the absent group gets the membership error."""
    missing_group = _absent_device_group()
    result = verification_case.run(
        [{"rc": 0, "stdout": _healthy_status(), "stderr": ""}],
        device_group=missing_group,
    )

    assert result.has_failures(), result
    assert not verification_case.sentinel.exists(), (
        "membership failure must not reach the continuation sentinel"
    )
    failure = _events_for(verification_case, "runner_on_failed", TASK_CHECK_MEMBERSHIP)
    assert failure, "missing membership should fail the membership assertion"
    message = _event_text(failure[-1])
    assert missing_group in message, "the diagnostic should name the missing group"
    assert "/run/guild-fixture" in message, "the diagnostic should name the device"
    assert "user@4242.service" in message, (
        "the diagnostic should preserve restart guidance"
    )


def test_supervisor_exit_during_credential_read_is_reported(
    verification_case: _VerificationCase,
    snapshot: SnapshotAssertion,
) -> None:
    """A disappearing process gets a fresh service diagnosis before group checks."""
    result = verification_case.run(
        [{"rc": 0, "stdout": _healthy_status(), "stderr": ""}],
        device_group=_present_device_group(),
        stop_process_after_limits=True,
    )

    assert result.has_failures(), result
    failures = _events_for(verification_case, "runner_on_failed", None)
    message = "\n".join(_event_text(event) for event in failures)
    credential_reads = _events_for(
        verification_case, "runner_on_ok", TASK_READ_CREDENTIALS
    )
    assert credential_reads, "the failed credential read should remain observable"
    read_error = _event_text(credential_reads[-1])
    assert read_error, "the credential read should report an underlying error"
    supervisor_pid = str(verification_case.supervisor.pid)
    diagnostic = {
        "message": message.replace(supervisor_pid, "<supervisor-pid>"),
        "read_error": read_error.replace(supervisor_pid, "<supervisor-pid>"),
    }
    assert diagnostic == snapshot, (
        "the credential failure should retain its read, service and journal details"
    )
    assert TASK_CHECK_MEMBERSHIP not in _started_tasks(verification_case), (
        "a disappearing process must not reach group membership checks"
    )


def test_running_supervisor_with_device_group_verifies_read_only(
    verification_case: _VerificationCase,
) -> None:
    """A healthy supervisor with the actual group remains a read-only success."""
    result = verification_case.run(
        [{"rc": 0, "stdout": _healthy_status(), "stderr": ""}],
        device_group=_present_device_group(),
    )

    assert result.is_successful(), result
    assert result.changed_count == 0, "healthy verification must remain read-only"
    assert verification_case.status_attempt_count == 1, "healthy status needs one query"
    assert TASK_CHECK_MEMBERSHIP in _started_tasks(verification_case), (
        "a running supervisor should verify its device-group membership"
    )
    assert "Record successful verification continuation" in _started_tasks(
        verification_case
    ), "healthy verification should reach the continuation task"
    assert verification_case.sentinel.exists(), "healthy verification should continue"
