"""What a stored node says about the text the handover wrote."""

from __future__ import annotations

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    HandoverError,
    Reading,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_values import (
    ABSENT,
    reading_of,
)

_ADDRESS: tuple[str, str] = ("/c.json", "env.A")
# A recorded text that is no Python literal, and so has no converted form.
_PATH: str = "/usr/bin/x"


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        (ABSENT, Reading(None, None)),
        (None, Reading(None, None)),
        (_PATH, Reading(_PATH, None)),
    ],
    ids=("absent", "null", "text"),
)
def test_a_recorded_text_that_is_no_literal_is_not_an_error(
    node: object, expected: Reading
) -> None:
    """Such a text matches nothing, and the node is read as usual."""
    assert reading_of(node, _PATH, _ADDRESS) == expected, node


@pytest.mark.parametrize("node", [5, True, [1]], ids=("number", "boolean", "list"))
def test_a_value_matching_no_literal_is_refused_by_name(node: object) -> None:
    """The refusal names the key and the file, not the record."""
    with pytest.raises(HandoverError, match=r"env\.A in /c\.json is not a string"):
        reading_of(node, _PATH, _ADDRESS)


def test_a_missing_key_is_never_a_converted_copy() -> None:
    """``null`` is a conversion of ``"None"``; no key at all is not."""
    assert reading_of(None, "None", _ADDRESS) == Reading(None, "None"), "null"
    assert reading_of(ABSENT, "None", _ADDRESS) == Reading(None, None), "missing"
