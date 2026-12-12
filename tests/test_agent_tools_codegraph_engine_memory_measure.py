"""Measurements and ordering for the CodeGraph engine memory limits.

The role normalizes ``MemoryHigh=`` and ``MemoryMax=`` to bytes before it
compares them, resolving a percentage against the host's exact ``MemTotal``.
When only the truncated memory fact is available, the throttle is measured
against the interval's upper bound and the ceiling against its lower bound, so
a pair whose order the rounding could change is refused rather than read as
equal. These tests render the role's own template and evaluate its ordering
assertion.
"""

import typing as typ

import pytest
from codegraph_daemon_expression_utils import daemon_tasks, evaluate
from jinja2.nativetypes import NativeEnvironment
from test_yaml_task_utils import find_yaml_task

MEASUREMENT_TASK = "Measure the CodeGraph engine memory limits"
ORDERING_TASK = "Verify CodeGraph engine memory limits are ordered"


class _Host(typ.NamedTuple):
    """The host facts a measurement template reads."""

    memory_bytes: int = 16 * 1024**3
    exact: bool = True
    page_size: int = 4096
    root_limit: int = 0


DEFAULT_HOST = _Host()


def _measure(
    maximum: str, *, high: str = "", host: _Host = DEFAULT_HOST
) -> dict[str, object]:
    """Render the role's measurement template for one limit pair.

    Returns
    -------
    dict[str, object]
        The measured limits keyed by ``high`` and ``max``, as the role's
        ``set_fact`` produces them.
    """
    task = find_yaml_task(daemon_tasks(), MEASUREMENT_TASK)
    facts = typ.cast("dict[str, object]", task["ansible.builtin.set_fact"])
    template = typ.cast("str", facts["agent_tools_codegraph_engine_memory_bytes"])
    rendered = (
        NativeEnvironment()
        .from_string(template)
        .render({
            "agent_tools_codegraph_daemon_memory_high": high,
            "agent_tools_codegraph_daemon_memory_max": maximum,
            "agent_tools_codegraph_host_memory_bytes": host.memory_bytes,
            "agent_tools_codegraph_host_memory_exact": host.exact,
            "agent_tools_codegraph_host_page_size": host.page_size,
            "agent_tools_codegraph_host_root_limit": host.root_limit,
        })
    )
    return typ.cast("dict[str, object]", rendered)


def _ordered(high: str, maximum: str, measured: dict[str, object]) -> bool:
    """Return whether the role's ordering assertion accepts the pair."""
    task = find_yaml_task(daemon_tasks(), ORDERING_TASK)
    args = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    expression = typ.cast("str", args["that"])
    return evaluate(
        expression,
        agent_tools_codegraph_daemon_memory_high=high,
        agent_tools_codegraph_daemon_memory_max=maximum,
        agent_tools_codegraph_engine_memory_bytes=measured,
    )


@pytest.mark.parametrize(
    ("maximum", "expected"),
    [
        # systemd's `parse_size` truncates a fractional size to whole bytes:
        # 8000000.001K is 8,192,000,001 bytes, not 8,192,000,001.024.
        ("8000000.0001K", 8_192_000_000),
        ("8000000.001K", 8_192_000_001),
        ("1.5G", 1_610_612_736),
        ("32G", 34_359_738_368),
        ("12884901888", 12_884_901_888),
        ("infinity", 2**64 - 1),
    ],
)
def test_measurement_truncates_sizes_to_the_bytes_systemd_parses(
    maximum: str, expected: int
) -> None:
    """A ceiling equal to the host total must not be refused by a fraction.

    The measurement feeds the ordering and host-fit gates, so it must resolve
    a size exactly as systemd's integer `parse_size` does, not as a float
    multiplication that keeps a fractional byte.
    """
    assert _measure(maximum)["max"] == expected, (
        f"{maximum} must measure as {expected} whole bytes"
    )


def test_measurement_omits_an_unset_ceiling() -> None:
    """An empty ceiling must have no measured entry at all."""
    assert "max" not in _measure(""), "an empty ceiling must stay unmeasured"


def test_ordering_measures_percentages_against_the_exact_total() -> None:
    """A percentage just above a rounded ceiling must be refused.

    `MemTotal` can exceed whole MiB. Measuring 100% from the truncated fact
    made the throttle equal to a ceiling one MiB below it, which systemd would
    resolve as an inverted pair on the host.
    """
    host = 16 * 1024**3 + 512 * 1024
    measured = _measure("16G", high="100%", host=_Host(memory_bytes=host))
    high = typ.cast("int", measured["high"])
    maximum = typ.cast("int", measured["max"])
    assert high > maximum, measured
    assert not _ordered("100%", "16G", measured), (
        "the exact total must expose the inversion"
    )


def test_ordering_is_conservative_when_only_the_rounded_fact_exists() -> None:
    """A rounded percentage must not read as equal to a ceiling below it.

    Without the exact read, the true total lies in a one-MiB interval. The
    throttle is measured against its upper bound and the ceiling against its
    lower bound, so a crossing pair is refused rather than admitted as equal.
    """
    upper = 16385 * 1024**2  # (memtotal_mb + 1) MiB for a 16 GiB host.
    measured = _measure("16G", high="100%", host=_Host(memory_bytes=upper, exact=False))
    assert measured["high"] == upper, measured
    assert not _ordered("100%", "16G", measured), (
        "a crossing pair must not read as equal"
    )
    assert _ordered(
        "50%",
        "16G",
        _measure("16G", high="50%", host=_Host(memory_bytes=upper, exact=False)),
    ), "an unambiguous pair must still pass"


def test_two_percentage_limits_are_compared_as_percentages() -> None:
    """Two percentages share systemd's base, so rounding must not split them.

    The truncated fact's interval cannot change the order of two percentages:
    systemd resolves both against the same memory base. Comparing their
    conservative byte bounds would refuse an equal pair.
    """
    upper = 16385 * 1024**2  # (memtotal_mb + 1) MiB for a 16 GiB host.
    equal = _measure("50%", high="50%", host=_Host(memory_bytes=upper, exact=False))
    assert _ordered("50%", "50%", equal), "equal percentages must be ordered"
    inverted = _measure("50%", high="80%", host=_Host(memory_bytes=upper, exact=False))
    assert not _ordered("80%", "50%", inverted), (
        "a larger throttle percentage must be refused"
    )


def test_percentage_measurement_rounds_down_to_a_page() -> None:
    """A percentage limit adopts systemd's page rounding.

    systemd rounds a percentage against physical memory down to a page
    boundary. Comparing the unrounded byte value refused a pair that systemd
    applies as equal.
    """
    total = 8388604 * 1024  # MemTotal just below 8 GiB.
    measured = _measure("4294963200B", high="50%", host=_Host(memory_bytes=total))
    assert measured["high"] == 4294963200, measured
    assert _ordered("50%", "4294963200B", measured), (
        "the page-rounded percentage equals the byte ceiling"
    )


def test_fallback_bounds_cover_both_mixed_directions() -> None:
    """A rounded ceiling must not rise above an absolute throttle.

    The fallback compares the throttle's upper bound with the ceiling's lower
    bound, so a reverse pair must be refused when the ceiling's lower bound
    falls below the throttle, and an unambiguous pair must still pass.
    """
    upper = 16385 * 1024**2
    measured = _measure(
        "100%", high="16385M", host=_Host(memory_bytes=upper, exact=False)
    )
    assert measured["max"] == 16384 * 1024**2, measured
    assert not _ordered("16385M", "100%", measured), (
        "an absolute throttle above the rounded ceiling must be refused"
    )
    assert _ordered(
        "15G",
        "100%",
        _measure("100%", high="15G", host=_Host(memory_bytes=upper, exact=False)),
    ), "an unambiguous reverse pair must pass"


def test_percentage_base_uses_the_root_cgroup_limit() -> None:
    """A container's root-cgroup limit is systemd's memory base.

    systemd scales a percentage against the smaller of physical memory and the
    root cgroup's limit. Measuring against 64 GiB inside an 8 GiB container
    refused a throttle systemd applies as 4 GiB, and admitted the reverse.
    """
    host = _Host(memory_bytes=64 * 1024**3, exact=True, root_limit=8 * 1024**3)
    measured = _measure("6G", high="50%", host=host)
    assert measured["high"] == 4 * 1024**3, measured
    assert _ordered("50%", "6G", measured), (
        "the container-based throttle fits the ceiling"
    )
    inverted = _measure("6G", high="80%", host=host)
    assert not _ordered("80%", "6G", inverted), (
        "a throttle above the ceiling must be refused"
    )
