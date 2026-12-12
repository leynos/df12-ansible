"""Structural contracts for the guildmaster capacity verifier.

The verification tasks decide whether a running pool is accepted. These tests
pin the properties a behavioural test cannot cheaply show: the assertion is
exact, the wait does not suppress an error, and every classification branch
ends in an explicit failure.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import yaml

COLLECTION = (
    Path(__file__).resolve().parents[1] / "ansible/ansible_collections/df12/buildlimits"
)


def _load(path: Path) -> typ.Any:  # ruff: ignore[any-type] - parsed YAML has no static shape.
    """Parse a YAML file from the collection.

    Returns
    -------
    Any
        The parsed document.
    """
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_verification_accepts_only_the_configured_argv_capacity() -> None:
    """The capacity assertion stays exact, with no default or fallback."""
    tasks = _load(COLLECTION / "roles/guildmaster/tasks/verify.yml")
    assertion = next(
        task for task in tasks if task.get("name") == "Require the configured capacity"
    )
    assert assertion["ansible.builtin.assert"]["that"] == [
        "guildmaster_state.active_state == 'active'",
        "guildmaster_state.argv_capacity == (guildmaster_tokens | int)",
    ], "verification must compare the observed capacity with the configuration"
    assert "when" not in assertion, "the assertion is not optional"


def test_the_journal_line_is_optional_corroboration_only() -> None:
    """An absent line passes, a disagreeing one fails, and it is never awaited."""
    tasks = _load(COLLECTION / "roles/guildmaster/tasks/verify.yml")
    agreement = next(
        task
        for task in tasks
        if task.get("name")
        == "Require a retained journal line to agree with the command line"
    )
    expected = (
        "guildmaster_state.logged_capacity is none"
        " or guildmaster_state.logged_capacity == guildmaster_state.argv_capacity"
    )
    assert agreement["ansible.builtin.assert"]["that"] == [expected], (
        "a missing line must pass and a present one must match the command line"
    )
    assert "when" not in agreement, "corroboration is not optional when a line exists"
    wait = next(
        task
        for task in tasks[0]["block"]
        if task.get("name") == "Wait for the daemon's capacity to be established"
    )
    assert "logged_capacity" not in wait["until"], (
        "the wait must never depend on a journal line that may have rotated"
    )


def test_the_verification_wait_does_not_suppress_errors() -> None:
    """A failed query surfaces at once instead of looking like missing evidence."""
    tasks = _load(COLLECTION / "roles/guildmaster/tasks/verify.yml")
    wait = next(
        task
        for task in tasks[0]["block"]
        if task.get("name") == "Wait for the daemon's capacity to be established"
    )
    assert "failed_when" not in wait, "a query failure must not be reclassified"
    assert "ignore_errors" not in wait, "a query failure must stop verification"
    assert "ignore_unreachable" not in wait, (
        "a transport failure must stop verification"
    )
    assert "guildmaster_state is failed" in wait["until"], (
        "an exhausted retry must stop on a failed module result"
    )
    assert wait["check_mode"] is False, "verification must observe the real service"
    assert "guildmaster_start_timeout" in wait["retries"], (
        "the retry budget stays bounded by the configured timeout"
    )
    assert "| max" in wait["retries"], (
        "a zero timeout must still leave the classified diagnostics reachable"
    )
    assert wait["delay"] == 2, "the wait keeps its delay"


def test_every_verification_rescue_branch_fails_explicitly() -> None:
    """Classification replaces the failure; it never swallows one."""
    tasks = _load(COLLECTION / "roles/guildmaster/tasks/verify.yml")
    rescue = tasks[0]["rescue"]
    assert len(rescue) == 5, "each kind of failure needs its own branch"
    for branch in rescue:
        assert list(branch["ansible.builtin.fail"]) == ["msg"], (
            f"every branch must end in an explicit failure: {branch}"
        )
        assert "failed_when" not in branch, (
            f"no branch may suppress a failure: {branch}"
        )
        assert "ignore_errors" not in branch, f"no branch may swallow one: {branch}"
    assert [branch.get("when") for branch in rescue] == [
        "ansible_failed_result.argv_capacity is not defined",
        [
            "ansible_failed_result.active_state | default('') == 'active'",
            "ansible_failed_result.invocation_id | default('') == ''",
        ],
        "ansible_failed_result.active_state | default('') != 'active'",
        "ansible_failed_result.invocation_changed | default(false)",
        None,
    ], (
        "a query failure, an active unit without an invocation, and a stalled start precede the argv gap"
    )
