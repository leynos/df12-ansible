"""Exercise Bun request validation without Ansible infrastructure."""

import pytest
from ansible_collections.df12.packaging.plugins.module_utils import bun_common
from hypothesis import given
from hypothesis import strategies as st


@given(st.text(alphabet=" \t\n\r", min_size=0, max_size=12))
@pytest.mark.parametrize("field", ["name", "spec", "version"])
def test_blank_values_are_rejected(field: str, value: str) -> None:
    """Reject every blank supplied field with its exact diagnostic."""
    values = {"name": "tool", "spec": None, "version": None}
    values[field] = value
    with pytest.raises(ValueError, match="must not be empty") as exc:
        bun_common.validate_package_request(**values)
    assert str(exc.value) == f"bun_global {field} must not be empty: {value!r}", (
        "the diagnostic should identify the blank field and value"
    )


@given(st.text(min_size=1).filter(str.strip))
def test_nonblank_values_are_accepted(value: str) -> None:
    """Accept nonblank values without rewriting the supplied spelling."""
    bun_common.validate_package_request(value, value, value)
