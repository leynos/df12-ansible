"""Behaviour tests for how the admission role completes a pending restart.

Retiring the vendored package's tool environment is safe only once the running
supervisor has been restarted onto the installed package. Health checks cannot
show that, because an older supervisor passes them too, and a restart handler
is lost when activation is deferred or a run is interrupted. The role keeps a
marker that a changing run writes and a successful restart removes; the next
activating run restarts the supervisor while the marker exists, and retirement
is refused while it does. These tests run the production task file against a
disposable home, with the marker present and absent.
"""

from __future__ import annotations

import typing as typ

import pytest
from admission_package_install import restart_marker

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness import RoleHarness


def adoption_vars(tmp_path: Path, mode: str, *, is_pending: bool) -> dict[str, object]:
    """Build the variables the adoption tasks read, with or without the marker.

    Returns
    -------
    dict[str, object]
        Variables for a run in *mode*.
    """
    marker = restart_marker(tmp_path)
    marker.parent.mkdir(parents=True, exist_ok=True)
    if is_pending:
        marker.write_text("pending\n", encoding="utf-8")
    return {
        "admission_home": str(tmp_path / "home"),
        "admission_restart_marker": str(marker),
        "admission_adoption_mode": mode,
    }


@pytest.mark.parametrize("is_pending", [True, False], ids=["pending", "converged"])
def test_a_pending_restart_is_queued_and_a_converged_rerun_is_not(
    tmp_path: Path, adoption_harness: RoleHarness, *, is_pending: bool
) -> None:
    """Deferred activation leaves the marker, and the next run notices it.

    With no marker the run is converged, so it must stay restart-free.
    """
    result = adoption_harness.converge(
        adoption_vars(tmp_path, "notify", is_pending=is_pending)
    )

    assert result.is_successful(), result
    assert (tmp_path / "home/restart-notified").exists() is is_pending, (
        "only a pending restart may be queued"
    )


@pytest.mark.parametrize("is_pending", [True, False], ids=["pending", "converged"])
def test_retirement_waits_until_the_restart_has_happened(
    tmp_path: Path, adoption_harness: RoleHarness, *, is_pending: bool
) -> None:
    """The required mode fails while a restart is pending, so the old environment stays."""
    result = adoption_harness.converge(
        adoption_vars(tmp_path, "require", is_pending=is_pending)
    )

    assert result.is_successful() is not is_pending, (
        "retirement may proceed only once no restart is pending"
    )
