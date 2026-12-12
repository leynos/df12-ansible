"""Role-level contracts for cleanup running before enrolment validation.

The ``weave`` role removes legacy activation before ``tasks/attributes.yml``
validates ``weave_global_merge_extensions``. These tests converge both task
files against a scratch owner home with an invalid inventory value and assert
the refused line was still removed, which the removed ``lineinfile`` loop did.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_weave_enrolment_utils import read_text, seed_owner


@pytest.mark.parametrize(
    ("configured", "kept"),
    [
        pytest.param({"md": True}, "", id="mapping-inventory-value"),
        pytest.param(["rs", None], "*.rs merge=weave\n", id="null-list-element"),
    ],
)
def test_cleanup_precedes_an_invalid_enrolment_failure(
    tmp_path: Path, configured: object, kept: str
) -> None:
    """A refused legacy line is removed before enrolment validation fails.

    The module validates its typed inputs, so cleanup must receive a vector
    that is always a list of strings. Otherwise an invalid inventory value
    would fail the cleanup task and leave the refused line behind, which the
    previous Jinja membership test still removed.
    """
    owner = seed_owner(tmp_path)
    owner.default_attributes.parent.mkdir(parents=True)
    owner.default_attributes.write_text(
        "*.md merge=weave\n*.rs merge=weave\n", encoding="utf-8"
    )

    result = owner.converge(extensions=configured)

    assert result.returncode != 0, "invalid enrolment must fail the converge"
    assert "must be a non-empty list" in result.output, result.output
    assert read_text(owner.default_attributes) == kept, (
        "cleanup must run, and keep only the enrolled line, before validation"
    )
