"""Check-mode reporting for the standalone admission package install."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
from admission_package_install import (
    install_vars,
    restart_marker,
    run,
    tools_root,
    uv_calls,
)
from role_harness import RoleHarness, RoleHarnessConfig

ADVISORY_TASK = "Report that recording needs a staged rollout in check mode"
ADVISORY_MESSAGE = (
    "Recording needs the pinned package installed and its restart complete "
    "before a live run; deploy once with admission_cache_outcomes=off first."
)
HANDLER_TASK = "Record the restart notification"
HARNESS_ROOT = "runner"
INSTALL_PLAN_TASK = "Report the pinned buildlimits install in check mode"
INSTALL_TASK = "Install the pinned buildlimits package"
POSITIVE_CONTROL_ROOT = "positive-control"
STALE_REV = "f" * 40
# A value the dry run cannot produce by accident, so a changed marker is
# visible in the bytes rather than only in its existence.
PENDING_MARKER_BYTES = b"preserve this pending restart\n"
_RESULT_EVENTS = frozenset({"runner_on_ok", "runner_on_skipped", "runner_on_failed"})


def _event_files(runner_root: Path) -> set[Path]:
    """List the role-harness event artefacts already present under a runner."""
    return set((runner_root / "_runner/artifacts").glob("*/job_events/*.json"))


def _new_events(runner_root: Path, prior_events: set[Path]) -> list[dict[str, object]]:
    """Read the harness events a run appended since *prior_events*."""
    return [
        json.loads(path.read_text(encoding="utf-8"))
        for path in _event_files(runner_root) - prior_events
    ]


def _named_result_event(
    runner_root: Path, prior_events: set[Path], task_name: str
) -> tuple[str, dict[str, object]]:
    """Read one named task's result from the run that followed *prior_events*."""
    matches = [
        event
        for event in _new_events(runner_root, prior_events)
        if event.get("event") in _RESULT_EVENTS
        and typ.cast("dict[str, object]", event.get("event_data", {})).get("task")
        == task_name
    ]
    assert len(matches) == 1, f"expected one {task_name!r} result: {matches!r}"
    event = matches[0]
    data = typ.cast("dict[str, object]", event["event_data"])
    return typ.cast("str", event["event"]), typ.cast(
        "dict[str, object]", data.get("res", {})
    )


def _handler_entries(
    runner_root: Path, prior_events: set[Path]
) -> list[dict[str, object]]:
    """Read the handler entries a run appended for the restart notification.

    Ansible leaves a handler's start in different events across versions, so
    both the dedicated handler-start event and the handler's own result event
    count. A notification alone does not: it says the handler was owed, not
    that it ran.
    """
    entries: list[dict[str, object]] = []
    for event in _new_events(runner_root, prior_events):
        data = typ.cast("dict[str, object]", event.get("event_data", {}))
        if data.get("task") != HANDLER_TASK:
            continue
        if (
            event.get("event") == "playbook_on_handler_task_start"
            or event.get("event") in _RESULT_EVENTS
        ):
            entries.append(event)
    return entries


def _read_or_none(path: Path) -> bytes | None:
    """Return *path*'s bytes, or ``None`` when the path does not exist."""
    return path.read_bytes() if path.exists() else None


def _fresh_harness(tmp_path: Path) -> RoleHarness:
    """Return a harness whose runner state no earlier dry run has touched.

    ansible-runner keeps the last ``env/cmdline`` in its private data
    directory, so a converge through a harness that has already run in check
    mode would itself run in check mode. The positive control needs a real
    install, so it gets runner state of its own.
    """
    return RoleHarness(
        tmp_path / POSITIVE_CONTROL_ROOT,
        "install_tests.contracts.install",
        config=RoleHarnessConfig(
            repo_root=tmp_path, collections_path=tmp_path / "ansible_collections"
        ),
    )


def _stage_with_recording_off(
    harness: RoleHarness, tmp_path: Path, runner_root: Path
) -> None:
    """Stage the pinned package with recording off and prove the handler ran.

    This is also the positive control for the handler reader: a staging pass
    that cannot see the restart notification handler would make the dry run's
    "no handler ran" assertion pass for the wrong reason.
    """
    prior_events = _event_files(runner_root)
    prior_installs = uv_calls(tmp_path)
    result = run(harness, install_vars(tmp_path))

    assert result.is_successful(), result
    assert len(uv_calls(tmp_path)) == len(prior_installs) + 1, (
        "the staging pass must install the pinned package"
    )
    assert _handler_entries(runner_root, prior_events), (
        "the staging install must notify the restart handler"
    )


@pytest.mark.parametrize("installation", ["missing", "stale", "current"])
def test_check_mode_reports_only_a_needed_install_without_mutation(
    tmp_path: Path, install_harness: RoleHarness, installation: str
) -> None:
    """A planned install is visible without running uv or writing host state."""
    variables = install_vars(tmp_path)
    notification = tmp_path / "home/restart-notified"
    receipt = tools_root(tmp_path) / "buildlimits/uv-receipt.toml"
    if installation != "missing":
        first = run(install_harness, variables)
        assert first.is_successful(), first
        restart_marker(tmp_path).unlink()
        notification.unlink()
    if installation == "stale":
        variables["admission_package_rev"] = STALE_REV

    original_receipt = receipt.read_bytes() if receipt.exists() else None
    original_installs = uv_calls(tmp_path)
    runner_root = tmp_path / HARNESS_ROOT
    prior_events = _event_files(runner_root)

    result = run(install_harness, variables, check=True)

    assert result.is_successful(), result
    event, plan = _named_result_event(runner_root, prior_events, INSTALL_PLAN_TASK)
    if installation == "current":
        assert event == "runner_on_skipped", "a current install needs no plan"
        assert plan.get("changed") is not True, "the current install is unchanged"
    else:
        assert event == "runner_on_ok", "a missing or stale install needs a plan"
        assert plan.get("changed") is True, "the install task must report change"
    advisory, _ = _named_result_event(runner_root, prior_events, ADVISORY_TASK)
    assert advisory == "runner_on_skipped", "recording off needs no staging advice"
    assert uv_calls(tmp_path) == original_installs, "check mode must not install"
    assert not restart_marker(tmp_path).exists(), "check mode must not write intent"
    assert not notification.exists(), "check mode must not notify a handler"
    if original_receipt is None:
        assert not tools_root(tmp_path).exists(), "check mode must not create a tool"
    else:
        assert receipt.read_bytes() == original_receipt, "the receipt must be intact"


class _RecordingCase(typ.NamedTuple):
    """One recording dry run and the results its two debug tasks must carry."""

    installation: str
    advisory_event: str
    plan_event: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _RecordingCase("missing", "runner_on_ok", "runner_on_ok"), id="missing"
        ),
        pytest.param(
            _RecordingCase("stale", "runner_on_ok", "runner_on_ok"), id="stale"
        ),
        pytest.param(
            _RecordingCase("current_pending", "runner_on_ok", "runner_on_skipped"),
            id="current-pending",
        ),
        pytest.param(
            _RecordingCase(
                "current_complete", "runner_on_skipped", "runner_on_skipped"
            ),
            id="current-complete",
        ),
    ],
)
def test_recording_opt_in_check_mode_reports_staging_without_mutation(
    tmp_path: Path, install_harness: RoleHarness, case: _RecordingCase
) -> None:
    """A recording dry run advises the staged pass and changes nothing."""
    installation = case.installation
    if installation != "missing":
        _stage_with_recording_off(install_harness, tmp_path, tmp_path / HARNESS_ROOT)
    variables = install_vars(tmp_path, admission_cache_outcomes="record")
    match installation:
        case "stale":
            # A moved pin needs its own staged pass, so the completed first
            # restart leaves no pending marker behind.
            restart_marker(tmp_path).unlink()
            variables["admission_package_rev"] = STALE_REV
        case "current_pending":
            restart_marker(tmp_path).write_bytes(PENDING_MARKER_BYTES)
        case "current_complete":
            # Unlinking the marker is how a completed restart looks: the
            # staged reader is live and nothing remains pending.
            restart_marker(tmp_path).unlink()

    receipt = tools_root(tmp_path) / "buildlimits/uv-receipt.toml"
    notification = tmp_path / "home/restart-notified"
    before = {
        "installs": uv_calls(tmp_path),
        "receipt": _read_or_none(receipt),
        "marker": _read_or_none(restart_marker(tmp_path)),
        "notification": _read_or_none(notification),
    }
    runner_root = tmp_path / HARNESS_ROOT
    prior_events = _event_files(runner_root)

    result = run(install_harness, variables, check=True)

    assert result.is_successful(), result
    event, advisory = _named_result_event(runner_root, prior_events, ADVISORY_TASK)
    assert event == case.advisory_event, f"{installation} advisory result"
    assert advisory.get("changed") is not True, "advice must not report a change"
    if case.advisory_event == "runner_on_ok":
        assert advisory.get("msg") == ADVISORY_MESSAGE, (
            "the advisory must name the staged rollout it needs"
        )
    planned, plan = _named_result_event(runner_root, prior_events, INSTALL_PLAN_TASK)
    assert planned == case.plan_event, f"{installation} install plan result"
    if case.plan_event == "runner_on_ok":
        assert plan.get("changed") is True, "a needed install must report change"
    else:
        assert plan.get("changed") is not True, "a current install is unchanged"
    installed, _ = _named_result_event(runner_root, prior_events, INSTALL_TASK)
    assert installed == "runner_on_skipped", "check mode must not invoke uv"
    assert not _handler_entries(runner_root, prior_events), (
        "check mode must not run the restart handler"
    )
    assert uv_calls(tmp_path) == before["installs"], "check mode must not install"
    assert _read_or_none(receipt) == before["receipt"], "the receipt must be intact"
    assert _read_or_none(restart_marker(tmp_path)) == before["marker"], (
        "check mode must not create or clear restart intent"
    )
    assert _read_or_none(notification) == before["notification"], (
        "check mode must not notify a handler"
    )
    if installation == "missing":
        assert not tools_root(tmp_path).exists(), "check mode must not create a tool"
        # The missing host has no earlier run to stage it, so prove the handler
        # reader can see an entry once a recording-off install does run.
        _stage_with_recording_off(
            _fresh_harness(tmp_path), tmp_path, tmp_path / POSITIVE_CONTROL_ROOT
        )
