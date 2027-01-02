"""Properties of the decisions about a unit's kernel memory limits."""

from __future__ import annotations

from ansible_collections.df12.buildlimits.plugins.module_utils import unit_memory
from hypothesis import example, given
from hypothesis import strategies as st

PAGE_SIZES = st.sampled_from((4096, 16384, 65536))
# A limit a role accepts is below 2^63 bytes.
BYTES = st.integers(0, 2**63 - 1)
LIMITS = st.just("infinity") | BYTES.map(str)
PROPERTIES = ("MemoryHigh", "MemoryMax", "MemorySwapMax")
UNIT_LIMITS = st.fixed_dictionaries(dict.fromkeys(PROPERTIES, LIMITS))


def _as_the_kernel_holds_it(value: str, page_size: int) -> str:
    """State the kernel's rule: whole pages, and max at its counter's ceiling."""
    if value == "infinity":
        return "max"
    ceiling = (2**63 - 1) // page_size * page_size
    held = int(value) - int(value) % page_size
    return "max" if held >= ceiling else str(held)


@given(BYTES, PAGE_SIZES)
@example(2_000_000_001, 4096)
@example(2**63 - 1, 4096)
def test_a_limit_is_rounded_down_to_a_page(number: int, page_size: int) -> None:
    """The kernel's figure is a whole page at or just below the limit."""
    held = unit_memory.kernel_value(str(number), page_size)

    assert held == _as_the_kernel_holds_it(str(number), page_size), "the kernel's rule"
    if held != "max":
        assert int(held) % page_size == 0, "a whole page"
        assert 0 <= number - int(held) < page_size, "rounded down by less than a page"


@given(UNIT_LIMITS, PAGE_SIZES)
def test_a_kernel_that_holds_the_limits_does_not_differ(
    effective: dict[str, str], page_size: int
) -> None:
    """Rounding alone is never a difference."""
    kernel = {
        name: _as_the_kernel_holds_it(value, page_size)
        for name, value in effective.items()
    }

    assert unit_memory.differing(effective, kernel, page_size) == (), (
        "rounding is not a difference"
    )


@given(UNIT_LIMITS, st.sets(st.sampled_from(PROPERTIES)), PAGE_SIZES)
def test_exactly_the_stale_limits_differ(
    effective: dict[str, str], stale: set[str], page_size: int
) -> None:
    """Each limit is compared with its own file."""
    kernel = {
        name: _as_the_kernel_holds_it(value, page_size)
        for name, value in effective.items()
    }
    for name in stale:
        kernel[name] = "0" if kernel[name] == "max" else "max"

    changes = unit_memory.differing(effective, kernel, page_size)

    assert changes == tuple(name for name in PROPERTIES if name in stale), (
        "each stale limit, and no other"
    )


@given(
    anonymous=st.integers(0, 2**40),
    shared=st.none() | st.integers(0, 2**40),
    over=st.integers(-70000, 70000) | st.integers(-(2**40), 2**40),
    page_size=PAGE_SIZES,
)
@example(anonymous=4096, shared=4096, over=0, page_size=4096)
@example(anonymous=4096, shared=None, over=-1, page_size=4096)
def test_a_limit_is_refused_exactly_when_the_unit_does_not_fit(
    anonymous: int, shared: int | None, over: int, page_size: int
) -> None:
    """Refused when anonymous plus shared memory reaches the limit in pages."""
    stat = f"anon {anonymous}\nfile {2**50}\n"
    if shared is not None:
        stat += f"shmem {shared}\n"
    held = anonymous + (shared or 0)
    limit = max(held - over, 1)

    refusal = unit_memory.fit_refusal(stat, str(limit), page_size)

    assert (refusal is None) is (held < limit - limit % page_size), (held, limit)
    assert refusal is None or (refusal.held, refusal.new_max) == (held, str(limit)), (
        "the reason states what was compared"
    )
    assert unit_memory.fit_refusal(stat, "infinity", page_size) is None, "unlimited"
