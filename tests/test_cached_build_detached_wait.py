"""Unit contracts for the cached-work exercises' detached-pool wait.

Both cached-work exercises assert ``roots_visible`` on the document
``await_detached`` returns. The wait must therefore accept only a document
that already shows visible roots, and hand back that same document rather
than a later reading that may no longer show them.
"""

from __future__ import annotations

import types

import pytest
from cached_fixture_modules import load_fixture


@pytest.fixture(name="driver")
def driver_fixture(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load the shared cached-build helpers with the package stubbed."""
    return load_fixture(monkeypatch, "cached_build_under_test", "cached_build.py")


def _document(*, held: int, roots: int) -> dict[str, object]:
    """Build a status document with every held token draining on the cache."""
    return {
        "held": held,
        "drain_fault_kind": "live_work",
        "drain_fault": (
            f"live cache work is retained: {roots} visible compiler root(s) serve it"
        ),
        "groups": [
            {"group": f"g{index}", "state": "server-drain"} for index in range(held)
        ],
    }


def test_a_pool_held_before_its_roots_are_counted_is_waited_out(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait returns the first reading that shows the roots it asserts."""
    # The supervisor holds the pool before its next sample counts the orphans.
    readings = iter([
        _document(held=2, roots=0),
        _document(held=2, roots=0),
        _document(held=2, roots=2),
        _document(held=2, roots=0),
    ])
    monkeypatch.setattr(driver, "status", lambda: next(readings))

    detached = driver.await_detached(2)

    assert "2 visible compiler root(s)" in str(detached["drain_fault"]), (
        "the wait must hand back the reading that showed visible roots"
    )
