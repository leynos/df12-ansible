"""Exercise hostname readiness and rescue through real local Ansible tasks."""

import typing as typ
from pathlib import Path

import ansible.release
import pytest
from test_molecule_hostname_readiness_fixtures import make_hostname_readiness_case


@pytest.mark.parametrize("mode", ["immediate", "recover"])
def test_both_queries_precede_the_role_and_repeat_unchanged(
    tmp_path: Path, mode: str
) -> None:
    """Only two successful service queries admit the role, also on convergence two."""
    case = make_hostname_readiness_case(tmp_path, mode)
    first = case.harness.converge(case.variables)
    assert first.is_successful(), first
    assert first.changed_count == 0, (
        "Readiness and the controlled role must be unchanged"
    )
    commands = case.commands()
    probes = [row for row in commands if row["command"] == "hostnamectl"]
    expected = 2 if mode == "immediate" else 4
    assert len(probes) == expected, (
        "Fixed retries must recover independently for both queries"
    )
    assert probes[-1]["arguments"] == ["--static", "status"], (
        "The static query must complete before role admission"
    )
    assert commands[-1]["command"] == "production-marker", (
        "The role must run after both probes"
    )
    evidence = case.evidence("Report hostname service readiness evidence")
    assert evidence["ansible_version"] == ansible.release.__version__, (
        "Report the actual running Ansible version"
    )
    results = typ.cast("list[dict[str, object]]", evidence["probes"])
    assert all(row["rc"] == 0 for row in results), (
        "Both final query results must succeed"
    )
    attempts = 1 if mode == "immediate" else 2
    assert all(row["attempts"] == attempts for row in results), (
        "Record actual retry attempts"
    )
    assert all("delta" in row for row in results), "Retain command elapsed metadata"
    repeated = case.harness.converge(case.variables)
    assert repeated.is_successful(), repeated
    assert repeated.changed_count == 0, "The second convergence must report no changes"


@pytest.mark.parametrize("mode", ["permanent", "timeout"])
def test_failed_or_timed_out_queries_diagnose_without_running_role(
    tmp_path: Path, mode: str
) -> None:
    """Exhaustion denies role admission and preserves the failed readiness result."""
    case = make_hostname_readiness_case(tmp_path, mode)
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), "Exhausted readiness must fail the fixture"
    commands = case.commands()
    assert not any(row["command"] == "production-marker" for row in commands), (
        "The real-role boundary must remain unreachable"
    )
    probes = [row for row in commands if row["command"] == "hostnamectl"]
    assert len(probes) == 4, (
        "Two attempts per query must exhaust the configured finite budget"
    )
    assert any(row["command"] == "journalctl" for row in commands), (
        "Failure diagnostics must run before cleanup"
    )
    messages = case.failure_messages()
    assert "Prove both hostname service queries complete" in messages[-1], (
        "The final error must preserve the original task"
    )
    if mode == "timeout":
        assert '"rc": 124' in messages[-1], (
            "The real GNU timeout result must survive rescue"
        )


@pytest.mark.parametrize("mode", ["immediate", "diagnostics-fail"])
def test_later_role_failure_remains_original_after_bounded_diagnostics(
    tmp_path: Path, mode: str
) -> None:
    """A failed diagnostic must not replace a later production-role error."""
    case = make_hostname_readiness_case(tmp_path, mode, role_failure=True)
    result = case.harness.converge(case.variables)
    assert not result.is_successful(), "The original role failure must propagate"
    commands = case.commands()
    marker = next(
        index
        for index, row in enumerate(commands)
        if row["command"] == "production-marker"
    )
    assert any(row["command"] == "journalctl" for row in commands[marker + 1 :]), (
        "Role failure must collect diagnostics before teardown"
    )
    assert "original-role-error" in case.failure_messages()[-1], (
        "Original role result must survive failing diagnostics"
    )

    evidence = case.evidence(
        "Report bounded system bus diagnostics and Ansible version"
    )
    results = typ.cast("list[dict[str, object]]", evidence["diagnostics"])
    assert len(results) == 7, "Every bounded diagnostic must be attempted"
    assert all(len(str(row.get("stdout", "")).encode()) == 64 for row in results), (
        "Diagnostic output must be truncated while executing"
    )
    if mode == "diagnostics-fail":
        assert all(row["rc"] == 9 for row in results), (
            "Failing diagnostic exits must be retained without masking the role error"
        )
