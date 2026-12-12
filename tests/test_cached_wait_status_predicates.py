"""Unit contracts for the cached-work status predicates.

The fixtures read the supervisor's own document through these predicates, so
a wrong answer changes what the Molecule exercise believes it proved. The
visible-root reading is pinned for a positive count, the zero proof and an
unknown reading, because the automatic exercise's evidence depends on which
of the three the supervisor reported.
"""

from __future__ import annotations

import types

import pytest
from cached_fixture_modules import load_fixture


@pytest.fixture(name="driver")
def driver_fixture(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load the status module with its scenario-only package stubbed."""
    return load_fixture(
        monkeypatch, "cached_wait_status_under_test", "cached_wait_status.py"
    )


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        (
            "live cache work is retained: 2 visible compiler root(s) serve it",
            True,
        ),
        (
            "live cache work is retained: 0 visible compiler root(s) serve it",
            False,
        ),
        ("live cache work is retained without a root count", False),
    ],
    ids=("positive", "zero", "unknown"),
)
def test_roots_visible_reads_only_a_positive_count(
    driver: types.ModuleType, fault: str, expected: bool
) -> None:
    """A positive count is visible; the zero proof and unknown text are not."""
    assert driver.roots_visible({"drain_fault": fault}) is expected, fault


def test_a_missing_fault_is_not_a_visible_root(driver: types.ModuleType) -> None:
    """A document without a fault cannot claim visible compiler roots."""
    assert driver.roots_visible({"drain_fault": None}) is False, (
        "an absent fault is an unknown reading, not a visible root"
    )
