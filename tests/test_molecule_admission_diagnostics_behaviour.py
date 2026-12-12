"""Exercise actual admission diagnostic boundaries through the existing role runner."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import ansible.release
import pytest
from test_molecule_admission_diagnostics_fixtures import (
    AdmissionDiagnosticControls,
    make_admission_case,
)


def test_lingering_failure_exports_original_evidence_before_teardown(
    tmp_path: Path,
) -> None:
    """The actual fixture must export evidence before cleanup destroys its container."""
    case = make_admission_case(tmp_path, "linger")
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), "The original lingering failure must propagate"
    assert case.artifact.is_file(), (
        "A lingering failure must export its diagnostic artifact before teardown"
    )
    record = json.loads(case.artifact.read_text(encoding="utf-8"))
    assert record["original_result"]["stderr"] == "controlled-linger-failure", (
        "Preserve the original task result"
    )
    assert record["ansible_version"] == ansible.release.__version__, (
        "Export the actual executing Ansible version"
    )
    assert case.artifact.stat().st_mode & 0o777 == 0o600, (
        "Controller evidence must be private"
    )


@pytest.mark.parametrize("stage", ["linger", "cached-launch"])
@pytest.mark.parametrize("diagnostics", ["failed", "hung", "oversized"])
def test_original_error_survives_bounded_diagnostic_failures(
    tmp_path: Path, stage: str, diagnostics: str
) -> None:
    """Failed, stalled, and large diagnostic output cannot replace the failed action."""
    case = make_admission_case(
        tmp_path, stage, controls=AdmissionDiagnosticControls(diagnostics=diagnostics)
    )
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), (
        "The original failure must still reject the fixture"
    )
    expected = "controlled-linger-failure" if stage == "linger" else "launch-failed"
    assert expected in case.failures()[-1], (
        "Re-raise the original failure after diagnostics"
    )
    record = json.loads(case.artifact.read_text(encoding="utf-8"))
    captures = typ.cast("list[dict[str, object]]", record["diagnostics"])
    assert len(captures) == 11, "Attempt every bounded diagnostic before export"
    assert all(len(str(item.get("stdout", "")).encode()) <= 64 for item in captures), (
        "Limit diagnostic bytes while commands execute"
    )
    expected_rc = {"failed": 7, "hung": 124, "oversized": 0}[diagnostics]
    assert all(item["rc"] == expected_rc for item in captures), (
        "Retain each native diagnostic outcome"
    )
    assert record["stage"] == stage, "Evidence must identify the failed boundary"


@pytest.mark.parametrize("stage", ["linger", "cached-launch"])
def test_failed_controller_export_cannot_replace_original_failure(
    tmp_path: Path, stage: str
) -> None:
    """A blocked controller destination must still report the original fixture error."""
    case = make_admission_case(
        tmp_path, stage, controls=AdmissionDiagnosticControls(export_failure=True)
    )
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), "Export failure must not hide the failed action"
    expected = "controlled-linger-failure" if stage == "linger" else "launch-failed"
    assert expected in case.failures()[-1], (
        "Controller failure must not mask the original result"
    )
    assert not case.artifact.exists(), (
        "The controlled blocked destination cannot receive evidence"
    )
    report = next(
        event
        for event in case.events
        if event.get("event") == "runner_on_ok"
        and "Report admission diagnostic export outcome" in str(event)
    )
    data = typ.cast("dict[str, object]", report["event_data"])
    native = typ.cast("dict[str, object]", data["res"])
    message = typ.cast("dict[str, object]", native["msg"])
    secondary = typ.cast("dict[str, object]", message["secondary_failure"])
    assert (
        secondary["task"]
        == "Export admission fixture evidence before normal destruction"
    ), "Identify the actual secondary action-plugin failure separately"
    assert "Not a directory" in str(secondary["result"]), (
        "Report the actual export exception before re-raising the original action"
    )


@pytest.mark.parametrize("stage", ["linger", "cached-launch"])
def test_healthy_boundary_has_no_diagnostics_and_converges_unchanged(
    tmp_path: Path, stage: str
) -> None:
    """Diagnostics must be failure-only and preserve normal fixture idempotence."""
    case = make_admission_case(
        tmp_path, stage, controls=AdmissionDiagnosticControls(outcome="healthy")
    )
    first = case.harness.converge(case.variables)
    assert first.is_successful(), first
    repeated = case.harness.converge(case.variables)
    assert repeated.is_successful(), repeated
    assert repeated.changed_count == 0, (
        "A second healthy convergence must remain unchanged"
    )
    assert not case.artifact.exists(), (
        "Healthy actions must not export failure evidence"
    )
    assert not any(name == "journalctl" for name in case.commands()), (
        "Healthy paths must not launch diagnostics"
    )


def test_cached_cgroup_assertion_remains_enforced(tmp_path: Path) -> None:
    """Return code three cannot admit a cached compiler outside the server unit."""
    case = make_admission_case(
        tmp_path,
        "cached-launch",
        controls=AdmissionDiagnosticControls(outcome="wrong-cgroup"),
    )
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), (
        "The original cgroup assertion must still reject wrong placement"
    )
    record = json.loads(case.artifact.read_text(encoding="utf-8"))
    assert (
        "Require the cached compile to have run in the managed server"
        in record["original_task"]
    ), "Preserve the actual failing cgroup assertion"


@pytest.mark.parametrize("stage", ["linger", "cached-launch"])
def test_missing_diagnostic_output_fields_preserve_original_failure(
    tmp_path: Path, stage: str
) -> None:
    """Native argument-validation errors must export without normal output fields."""
    case = make_admission_case(
        tmp_path,
        stage,
        controls=AdmissionDiagnosticControls(diagnostics="invalid-arguments"),
    )
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), (
        "Diagnostic argument validation must retain the rejected action"
    )
    expected = "controlled-linger-failure" if stage == "linger" else "launch-failed"
    assert expected in case.failures()[-1], (
        "Missing diagnostic fields must not mask the original result"
    )
    record = json.loads(case.artifact.read_text(encoding="utf-8"))
    captures = record["diagnostics"]
    assert len(captures) == 11, "Export every attempted diagnostic validation result"
    assert any("stdout" not in item for item in captures), (
        "Exercise genuinely incomplete native output fields"
    )
    assert all(item.get("rc", 1) != 0 for item in captures), (
        "Retain failed diagnostic validation outcomes"
    )


@pytest.mark.parametrize("stage", ["linger", "cached-launch"])
@pytest.mark.parametrize("identity", ["absent-env", "empty-env", "empty-override"])
def test_empty_diagnostic_identity_rejects_export_without_masking_original_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str, identity: str
) -> None:
    """Missing run identities must not overwrite shared evidence or hide the action error."""
    case = make_admission_case(tmp_path, stage)
    if identity == "empty-override":
        monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", "controlled-environment")
        case.variables["admission_fixture_diagnostic_suffix"] = ""
    else:
        case.variables.pop("admission_fixture_diagnostic_suffix")
        if identity == "absent-env":
            monkeypatch.delenv("MOLECULE_INSTANCE_SUFFIX", raising=False)
        else:
            monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", "")
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), "The original rejected action must still fail"
    expected = "controlled-linger-failure" if stage == "linger" else "launch-failed"
    assert expected in case.failures()[-1], (
        "The identity guard must retain the original result"
    )
    assert not case.artifact.parent.exists(), (
        "Reject an empty identity before creating any controller evidence"
    )
    report = next(
        event
        for event in case.events
        if event.get("event") == "runner_on_ok"
        and "Report admission diagnostic export outcome" in str(event)
    )
    data = typ.cast("dict[str, object]", report["event_data"])
    native = typ.cast("dict[str, object]", data["res"])
    message = typ.cast("dict[str, object]", native["msg"])
    secondary = typ.cast("dict[str, object]", message["secondary_failure"])
    assert (
        secondary["task"] == "Require a diagnostic instance identity before export"
    ), "Report the identity guard as the secondary failure"
    assert "admission_fixture_diagnostic_suffix" in str(secondary["result"]), (
        "Identify the explicit identity option in the guard failure"
    )
    assert "MOLECULE_INSTANCE_SUFFIX" in str(secondary["result"]), (
        "Identify the environment identity option in the guard failure"
    )
