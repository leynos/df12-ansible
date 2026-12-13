"""Property coverage for the cached-work exercises' detached-pool wait.

``await_detached`` polls the supervisor until one reading shows the whole pool
retained by live cache work with visible compiler roots, and hands back that
reading. The example in ``test_cached_build_detached_wait.py`` pins one
ordering; these properties cover every generated ordering of readings that
differ in held tokens, draining groups, fault kind and root count, and the
timeout when no reading ever qualifies.

The poll runs against a simulated clock, so the 30-second deadline elapses
without a real sleep, and each generated sequence is short and replayed
cyclically, so a timeout costs a bounded number of cheap reads.
"""

from __future__ import annotations

import dataclasses
import itertools
import types
import typing as typ

import pytest
from cached_fixture_modules import load_fixture
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# The production wait's own budget and poll interval, in simulated seconds.
WAIT_TIMEOUT = 30.0
POLL_INTERVAL = 0.05
# One read per poll before the deadline, plus the final read at the deadline,
# plus slack for floating-point accumulation in the simulated clock.
MAX_TIMEOUT_READS = int(WAIT_TIMEOUT / POLL_INTERVAL) + 3


@dataclasses.dataclass(frozen=True, slots=True)
class Reading:
    """The parts of one status document that decide whether the pool is held."""

    is_live_work: bool
    held: int
    draining: int
    other_groups: int
    roots: int

    def qualifies(self, builds: int) -> bool:
        """Restate the wait's acceptance rule independently of the fixture."""
        return (
            self.is_live_work
            and self.held == builds
            and self.draining == builds
            and self.roots > 0
        )

    def document(self) -> dict[str, object]:
        """Render the reading as the supervisor's status document."""
        groups = [
            {"group": f"d{index}", "state": "server-drain"}
            for index in range(self.draining)
        ] + [
            {"group": f"r{index}", "state": "running"}
            for index in range(self.other_groups)
        ]
        return {
            "held": self.held,
            "drain_fault_kind": "live_work" if self.is_live_work else "unknown",
            "drain_fault": (
                "live cache work is retained: "
                f"{self.roots} visible compiler root(s) serve it"
            ),
            "groups": groups,
        }


class SimulatedClock:
    """A monotonic clock that advances only when the wait sleeps.

    It starts far from zero, as a real monotonic clock does, so a wait that
    compared absolute readings with its timeout rather than with a deadline
    derived from its start would be caught.
    """

    def __init__(self, origin: float = 86_400.0) -> None:
        """Start the clock at *origin* with nothing slept."""
        self._origin = origin
        self.slept = 0.0

    def monotonic(self) -> float:
        """Report the simulated time: the origin plus every simulated sleep."""
        return self._origin + self.slept

    def sleep(self, seconds: float) -> None:
        """Advance the simulated time instead of blocking."""
        self.slept += seconds


class CountingStatus:
    """Replay readings cyclically and count how many the wait consumed."""

    def __init__(self, readings: cabc.Sequence[Reading]) -> None:
        """Cycle over *readings* so a non-qualifying run reaches the deadline."""
        self._readings = itertools.cycle(readings)
        self.reads = 0

    def __call__(self) -> dict[str, object]:
        """Return the next reading's document."""
        self.reads += 1
        return next(self._readings).document()


@pytest.fixture(scope="module", name="driver")
def driver_fixture() -> cabc.Iterator[types.ModuleType]:
    """Load the shared cached-build helpers once for every generated example."""
    with pytest.MonkeyPatch.context() as patch:
        yield load_fixture(
            patch, "cached_build_wait_properties_under_test", "cached_build.py"
        )


def _readings(roots: st.SearchStrategy[int]) -> st.SearchStrategy[Reading]:
    """Generate readings whose root counts come from *roots*."""
    return st.builds(
        Reading,
        is_live_work=st.booleans(),
        held=st.integers(min_value=0, max_value=3),
        draining=st.integers(min_value=0, max_value=3),
        other_groups=st.integers(min_value=0, max_value=1),
        roots=roots,
    )


readings_strategy = _readings(st.integers(min_value=0, max_value=3))
rootless_strategy = _readings(st.just(0))
builds_strategy = st.integers(min_value=1, max_value=3)


def _run_wait(
    driver: types.ModuleType, readings: cabc.Sequence[Reading], builds: int
) -> tuple[dict[str, object] | Exception, CountingStatus, SimulatedClock]:
    """Run ``await_detached`` over *readings* on a simulated clock."""
    status = CountingStatus(readings)
    clock = SimulatedClock()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(driver, "status", status)
        # ``wait_for`` reads ``time`` from its own module's globals.
        patch.setitem(driver.wait_for.__globals__, "time", clock)
        try:
            outcome: dict[str, object] | Exception = driver.await_detached(builds)
        except driver.RecoveryError as error:
            outcome = error
    return outcome, status, clock


@settings(max_examples=150, deadline=None)
@given(
    readings=st.lists(readings_strategy, min_size=1, max_size=8), builds=builds_strategy
)
def test_the_wait_returns_exactly_the_first_qualifying_reading(
    driver: types.ModuleType, readings: list[Reading], builds: int
) -> None:
    """The returned document is the first accepted reading, read only once."""
    first = next(
        (index for index, reading in enumerate(readings) if reading.qualifies(builds)),
        None,
    )
    outcome, status, _clock = _run_wait(driver, readings, builds)

    if first is None:
        assert isinstance(outcome, driver.RecoveryError), (
            "a sequence with no qualifying reading must time out"
        )
        return
    assert outcome == readings[first].document(), (
        "the wait must hand back the first reading that qualifies"
    )
    assert status.reads == first + 1, "the wait must stop at the first qualifying read"
    assert driver.roots_visible(outcome), "the wait never returns a rootless reading"


@settings(max_examples=60, deadline=None)
@given(
    readings=st.lists(rootless_strategy, min_size=1, max_size=4),
    builds=builds_strategy,
)
def test_a_rootless_pool_times_out_on_the_wait_deadline(
    driver: types.ModuleType, readings: list[Reading], builds: int
) -> None:
    """Without visible roots the wait reads until its deadline, then refuses."""
    outcome, status, clock = _run_wait(driver, readings, builds)

    assert isinstance(outcome, driver.RecoveryError), (
        "a pool that never shows visible roots must not be accepted"
    )
    assert "never retained" in str(outcome), "the refusal must say what was missing"
    assert clock.slept >= WAIT_TIMEOUT, "the wait must not refuse before its deadline"
    assert status.reads <= MAX_TIMEOUT_READS, (
        "the wait must stop polling at its deadline"
    )
