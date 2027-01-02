"""Properties of the decisions about a unit's memory limits.

The functions of `unit_memory` are called with typed values, as its callers pass
them: a number of bytes, or `None` for no limit. Text formats are tested with
`limit_values` in `test_limit_values_properties`.
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils import unit_memory
from hypothesis import example, given
from hypothesis import strategies as st

LIMITS = st.none() | st.integers(0, 2**63 - 1)
UNIT_LIMITS = st.fixed_dictionaries(dict.fromkeys(unit_memory.LIMITS, LIMITS))


@given(UNIT_LIMITS, st.sets(st.sampled_from(unit_memory.LIMITS)))
def test_exactly_the_stale_limits_differ(
    effective: dict[str, int | None], stale: set[str]
) -> None:
    """Each limit is compared with its own figure."""
    kernel = dict(effective)
    for name in stale:
        kernel[name] = 0 if effective[name] is None else None

    changes = unit_memory.differing(effective, kernel)

    assert changes == tuple(name for name in unit_memory.LIMITS if name in stale), (
        "each stale limit, and no other"
    )
    assert set(unit_memory.overridden(effective, kernel)) == stale, "as requests"


@given(st.integers(0, 2**41), LIMITS)
@example(held=4096, new_max=4096)
@example(held=4095, new_max=4096)
@example(held=0, new_max=None)
def test_a_limit_is_refused_exactly_when_the_unit_does_not_fit(
    held: int, new_max: int | None
) -> None:
    """Refused when what cannot be given back reaches the limit."""
    refusal = unit_memory.fit_refusal(held, new_max)

    assert (refusal is None) is (new_max is None or held < new_max), (held, new_max)
    assert refusal is None or (refusal.held, refusal.new_max) == (held, new_max), (
        "the reason states what was compared"
    )


@given(LIMITS, LIMITS)
@example(high=4096, maximum=4096)
@example(high=8192, maximum=4096)
@example(high=8192, maximum=None)
@example(high=None, maximum=4096)
def test_a_throttle_is_refused_exactly_when_it_is_above_the_ceiling(
    high: int | None, maximum: int | None
) -> None:
    """An unset or unlimited value limits nothing."""
    above = high is not None and maximum is not None and high > maximum
    if above:
        with pytest.raises(unit_memory.ThrottleAboveCeilingError, match=str(high)):
            unit_memory.require_throttle_within_ceiling(high, maximum)
    else:
        unit_memory.require_throttle_within_ceiling(high, maximum)
