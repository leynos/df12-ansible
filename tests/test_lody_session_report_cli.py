"""Keep repeated workspace selectors from duplicating report rows."""

from __future__ import annotations

import datetime as dt

from lody_diagnostics_import import load

MODULES = load("lody_session_report_cli", "lody_session_report_inventory")
CLI = MODULES["lody_session_report_cli"]
INVENTORY = MODULES["lody_session_report_inventory"]


def test_repeated_workspace_selectors_are_collapsed_in_input_order() -> None:
    """A selector named twice must be enumerated once, in first-seen order."""
    assert INVENTORY.unique(["work", "home", "work"]) == ["work", "home"], (
        "the first occurrence keeps its position and later duplicates are dropped"
    )


def test_distinct_workspace_selectors_are_kept() -> None:
    """Deduplication must not merge different workspace selections."""
    assert INVENTORY.unique(["work", "home"]) == ["work", "home"], (
        "distinct selectors must survive in order"
    )


def test_non_string_status_type_is_unknown() -> None:
    """An unhashable status type cannot reach the active-set membership test."""
    classify = load("lody_session_report_classify")["lody_session_report_classify"]

    row = classify.classify(
        {"id": "s", "workspace": "w", "status": {"type": []}},
        None,
        dt.datetime.now(dt.UTC),
        20,
    )

    assert row["state"] == "unknown", row["state"]
