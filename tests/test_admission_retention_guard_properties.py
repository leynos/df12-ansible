"""Boundary and property coverage for the retention guard's byte budget.

The pinned package loads ``supervisor.toml`` with a replacement-header floor:
a positive ``cache_outcomes_max_bytes`` below that floor is rejected at
supervisor start. The role must refuse it before writing the configuration, so
these cases pin zero (unlimited), the floor itself and values around it.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
from admission_package_install import role_defaults
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_admission_install_check_mode import _event_files
from test_admission_outcome_validation import (
    ARCHIVE_TASK,
    RETENTION_TASK,
    _guard_harness,
)

if typ.TYPE_CHECKING:
    from role_harness import RoleHarness

HEADER_FLOOR = 172


@pytest.fixture
def byte_guard(tmp_path: Path) -> RoleHarness:
    """Run the production retention guard in a disposable role.

    Returns
    -------
    RoleHarness
        An isolated runner for the parsed retention policy task.
    """
    return _guard_harness(tmp_path, "byte_guard", (RETENTION_TASK,))


@pytest.fixture
def policy_guard(tmp_path: Path) -> RoleHarness:
    """Run the retention and archive-timer guards in a disposable role.

    Returns
    -------
    RoleHarness
        An isolated runner for both parsed policy tasks.
    """
    return _guard_harness(tmp_path, "policy_guard", (RETENTION_TASK, ARCHIVE_TASK))


def _guard(harness: RoleHarness, max_bytes: object) -> bool:
    """Return whether the guard accepts one byte budget."""
    result = harness.converge({
        **role_defaults(),
        "admission_cache_outcomes_max_bytes": max_bytes,
    })
    return result.is_successful()


@pytest.mark.parametrize(
    ("max_bytes", "accepted"),
    [
        (0, True),
        (1, False),
        (HEADER_FLOOR - 1, False),
        (HEADER_FLOOR, True),
    ],
    ids=("unlimited", "one-byte", "below-floor", "floor"),
)
def test_the_byte_budget_is_accepted_only_at_or_above_the_header_floor(
    byte_guard: RoleHarness, max_bytes: int, accepted: bool
) -> None:
    """Zero and the floor pass; a positive budget below the floor is refused."""
    assert _guard(byte_guard, max_bytes) == accepted, (
        "the guard must apply the package's replacement-header floor"
    )


def test_a_rejected_budget_names_the_header_floor(
    byte_guard: RoleHarness, tmp_path: Path
) -> None:
    """The refusal explains which bound was violated."""
    byte_guard.converge({
        **role_defaults(),
        "admission_cache_outcomes_max_bytes": HEADER_FLOOR - 1,
    })

    messages = [
        str(event.get("event_data", {}).get("res", {}).get("msg", ""))
        for path in _event_files(tmp_path / "runner")
        if (event := json.loads(path.read_text(encoding="utf-8"))).get("event")
        == "runner_on_failed"
    ]
    assert any("172" in message for message in messages), (
        "the refusal must name the header floor"
    )


@settings(
    max_examples=6,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    max_bytes=st.one_of(
        st.just(0),
        st.integers(min_value=1, max_value=HEADER_FLOOR - 1),
        st.integers(min_value=HEADER_FLOOR, max_value=2**40),
    )
)
def test_every_generated_budget_follows_the_header_floor(
    byte_guard: RoleHarness, max_bytes: int
) -> None:
    """The guard accepts exactly zero or a budget at or above the floor."""
    assert _guard(byte_guard, max_bytes) == (
        max_bytes == 0 or max_bytes >= HEADER_FLOOR
    ), "the guard must accept exactly zero or the floor and above"


@settings(
    max_examples=5,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    policy=st.tuples(
        st.integers(min_value=-1, max_value=365001),
        st.integers(min_value=-1, max_value=2**63),
        st.integers(min_value=12582911, max_value=2**40),
        st.integers(min_value=-1, max_value=10),
    )
)
def test_every_generated_policy_follows_the_documented_ranges(
    byte_guard: RoleHarness, policy: tuple[int, int, int, int]
) -> None:
    """The guard accepts exactly the documented ranges for every setting."""
    age, records, headroom, preset = policy
    accepted = (
        0 <= age <= 365000
        and 0 <= records <= 2**63 - 1
        and headroom >= 12582912
        and 0 <= preset <= 8
    )
    result = byte_guard.converge({
        **role_defaults(),
        "admission_cache_outcomes_max_age_days": age,
        "admission_cache_outcomes_max_records": records,
        "admission_cache_outcomes_archive_headroom_bytes": headroom,
        "admission_cache_outcomes_archive_preset": preset,
    })

    assert result.is_successful() == accepted, (
        "the guard must accept exactly the documented ranges"
    )


@settings(
    max_examples=5,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    policy=st.tuples(
        st.integers(min_value=0, max_value=365000),
        st.integers(min_value=0, max_value=2**63 - 1),
        st.integers(min_value=12582912, max_value=2**40),
        st.integers(min_value=0, max_value=8),
        st.integers(min_value=1, max_value=10000),
    )
)
def test_every_generated_valid_policy_is_accepted_as_decimal_strings(
    byte_guard: RoleHarness, policy: tuple[int, int, int, int, int]
) -> None:
    """The site chain's decimal-string rendering of a valid policy passes."""
    age, records, headroom, preset, io_weight = policy
    result = byte_guard.converge({
        **role_defaults(),
        "admission_cache_outcomes_max_age_days": str(age),
        "admission_cache_outcomes_max_records": str(records),
        "admission_cache_outcomes_archive_headroom_bytes": str(headroom),
        "admission_cache_outcomes_archive_preset": str(preset),
        "admission_cache_outcomes_archive_io_weight": str(io_weight),
    })

    assert result.is_successful(), f"decimal strings for {policy} must pass the guard"


@settings(
    max_examples=5,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(
    max_bytes=st.one_of(
        st.just(0),
        st.integers(min_value=1, max_value=12582912),
        st.integers(min_value=12582913, max_value=2**40),
    )
)
def test_the_archive_guard_requires_a_segmented_budget(
    policy_guard: RoleHarness, max_bytes: int
) -> None:
    """Enabling the timer accepts only zero or a budget above one segment."""
    result = policy_guard.converge({
        **role_defaults(),
        "admission_cache_outcomes": "record",
        "admission_cache_mode": "sccache",
        "admission_cache_outcomes_max_bytes": max_bytes,
        "admission_cache_outcomes_archive_enabled": True,
    })

    assert result.is_successful() == (max_bytes == 0 or max_bytes > 12582912), (
        "the timer must refuse a legacy-sized byte budget"
    )
