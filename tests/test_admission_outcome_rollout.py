"""Verify the two-pass outcome-recording rollout against role execution.

``admission_package_install`` stages the new reader while recording is off.
Private event readers from ``test_admission_outcome_validation`` then identify
the exact Ansible task that refused an early opt-in and separate its events
from the later pass. This pins the restart boundary without copying the role
runner or inferring success from a package receipt alone.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

from admission_package_install import install_vars, restart_marker, run, uv_calls
from role_harness.runner_models import FailedRoleResult
from test_admission_outcome_validation import _event_files, _task_event

if typ.TYPE_CHECKING:
    from role_harness import RoleHarness

STAGING_TASK = "Require a staged recording-capable package before opting in"
STAGING_REMEDY = "admission_cache_outcomes=off first"


def test_recording_refuses_an_unstaged_package_upgrade(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """Recording cannot be enabled during the first install of its reader."""
    result = run(
        install_harness,
        install_vars(tmp_path, admission_cache_outcomes="record"),
    )

    assert isinstance(result, FailedRoleResult), result
    event, task_result = _task_event(tmp_path, STAGING_TASK, set())
    assert event == "runner_on_failed", "the staging guard must cause the failure"
    assert STAGING_REMEDY in str(task_result.get("msg", "")), (
        "the refusal must explain the recording-off first pass"
    )
    assert uv_calls(tmp_path) == [], (
        "the first pass must explicitly leave recording off"
    )


def test_recording_waits_for_the_staged_restart(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """An installed reader alone does not prove the supervisor adopted it."""
    assert run(install_harness, install_vars(tmp_path)).is_successful(), (
        "the recording-off first stage must install the package"
    )
    prior_events = _event_files(tmp_path / "runner")
    pending = run(
        install_harness,
        install_vars(tmp_path, admission_cache_outcomes="record"),
    )
    assert isinstance(pending, FailedRoleResult), pending
    event, task_result = _task_event(tmp_path, STAGING_TASK, prior_events)
    assert event == "runner_on_failed", "the pending restart must reach the guard"
    assert STAGING_REMEDY in str(task_result.get("msg", "")), (
        "the refusal must explain the recording-off first pass"
    )
    assert len(uv_calls(tmp_path)) == 1, "pending restart must not reinstall"

    restart_marker(tmp_path).unlink()
    activated = run(
        install_harness,
        install_vars(tmp_path, admission_cache_outcomes="record"),
    )
    assert activated.is_successful(), activated
    assert len(uv_calls(tmp_path)) == 1, "opt-in must reuse the staged package"


def test_recording_refuses_a_pin_bump_until_it_is_staged(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """A later pin bump needs the recording-off pass the first one did."""
    assert run(install_harness, install_vars(tmp_path)).is_successful(), (
        "the recording-off first stage must install the package"
    )
    # The first restart is complete, so only the moved pin can refuse the
    # opt-in; a pending marker would make the refusal ambiguous.
    restart_marker(tmp_path).unlink()
    bumped = install_vars(tmp_path, admission_cache_outcomes="record")
    bumped["admission_package_rev"] = "f" * 40
    prior_events = _event_files(tmp_path / "runner")

    refused = run(install_harness, bumped)

    assert isinstance(refused, FailedRoleResult), refused
    event, task_result = _task_event(tmp_path, STAGING_TASK, prior_events)
    assert event == "runner_on_failed", "the moved pin must reach the staging guard"
    assert STAGING_REMEDY in str(task_result.get("msg", "")), (
        "the refusal must explain the recording-off first pass"
    )
    assert len(uv_calls(tmp_path)) == 1, "recording must not install the new pin"
    assert not restart_marker(tmp_path).exists(), (
        "a refused opt-in must not record restart intent"
    )


def test_recording_survives_a_moved_releases_directory(
    tmp_path: Path, install_harness: RoleHarness
) -> None:
    """The release in the old directory counts while the links still run it."""
    assert run(install_harness, install_vars(tmp_path)).is_successful(), (
        "the recording-off first stage must install the package"
    )
    restart_marker(tmp_path).unlink()
    moved = tmp_path / "home/moved-releases"

    result = run(
        install_harness,
        install_vars(
            tmp_path,
            admission_cache_outcomes="record",
            admission_releases_dir=str(moved),
        ),
    )

    assert result.is_successful(), result
    adapter = tmp_path / "home/.local/bin/build-limits-rustc"
    assert adapter.resolve().is_relative_to(moved), "the links must move"
