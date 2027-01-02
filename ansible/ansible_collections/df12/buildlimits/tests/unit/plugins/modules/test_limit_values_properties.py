"""Properties of the translation from systemd and kernel text to typed limits.

`limit_values` feeds the decisions of `unit_memory`; `user_unit` and the
`user_unit_memory` module call it. The kernel's rule for a limit is written out
here, whole pages and no limit from its counter's ceiling up.
"""

from __future__ import annotations

from ansible_collections.df12.buildlimits.plugins.module_utils import limit_values
from hypothesis import example, given
from hypothesis import strategies as st

PAGE_SIZES = st.sampled_from((4096, 16384, 65536))
# A limit a role accepts is below 2^63 bytes.
BYTES = st.integers(0, 2**63 - 1)


@given(BYTES, PAGE_SIZES)
@example(2_000_000_001, 4096)
@example(2**63 - 1, 4096)
def test_a_limit_is_rounded_down_to_a_page(number: int, page_size: int) -> None:
    """The kernel's figure is a whole page at or just below the limit."""
    held = limit_values.held_bytes(str(number), page_size)

    ceiling = (2**63 - 1) // page_size * page_size
    expected = number - number % page_size
    assert held == (None if expected >= ceiling else expected), "the kernel's rule"
    assert limit_values.held_bytes("infinity", page_size) is None, "no limit"


@given(st.none() | st.integers(0, 2**62))
def test_the_kernels_text_is_read_back(number: int | None) -> None:
    """``max`` is no limit."""
    text = "max" if number is None else str(number)

    assert limit_values.kernel_bytes(text) == number, text


@given(st.integers(0, 2**40), st.none() | st.integers(0, 2**40))
def test_unreclaimable_memory_is_anonymous_plus_shared(
    anonymous: int, shared: int | None
) -> None:
    """Page cache does not count, and shared memory may be absent."""
    stat = f"anon {anonymous}\nfile {2**50}\n"
    if shared is not None:
        stat += f"shmem {shared}\n"

    assert limit_values.unreclaimable(stat) == anonymous + (shared or 0), stat
