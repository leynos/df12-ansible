"""Unit contract for the order in which the cached-work fixture detaches builds.

The pinned package attributes visible compiler roots to groups by count, so a
killed build's token is released whenever the visible roots do not outnumber
the running groups that may own one. The fixture must therefore make every
compiler visible before it kills any caller; killing as it goes leaves a
window in which that release is correct and the scenario's premise, that every
token stays held, is false (issue #505).
"""

from __future__ import annotations

import threading
import types
import typing as typ
from pathlib import Path

import pytest
from cached_fixture_modules import load_fixture

CAPACITY = 3


@pytest.fixture(name="driver")
def driver_fixture(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load the build module with its scenario-only package stubbed."""
    module = load_fixture(monkeypatch, "cached_build_order", "cached_build.py")
    monkeypatch.setattr(module, "status", lambda: {"capacity": CAPACITY})
    return module


MARKER_DELAY = 0.15


class _Builds:
    """Stand in for the build processes, with markers that appear after a delay.

    A real build writes its pre-spawn marker some time after it starts, and
    its compiler marker some time after it is given its slot. Writing both at
    once would let a fixture that skipped its waits pass, so each marker is
    written by a timer, and the fixture's own waits are what bridge the gap.
    """

    def __init__(self) -> None:
        """Start with no builds, no pending markers and no recorded events."""
        self.started: list[str] = []
        self.waiting_at_release: list[bool] = []
        self.visible_at_kill: dict[str, int] = {}
        self._timers: list[threading.Timer] = []

    def _later(self, path: Path) -> None:
        """Create a marker file after the delay."""
        timer = threading.Timer(MARKER_DELAY, path.touch)
        self._timers.append(timer)
        timer.start()

    def start(
        self, _adapter: str, _work: Path, jobserver: str | None, **_: object
    ) -> str:
        """Start a build, which reaches its pre-spawn wait after a delay."""
        self.started.append(typ.cast("str", jobserver))
        self._later(Path(f"{jobserver}.waiting"))
        return typ.cast("str", jobserver)

    def release(self, jobserver: str) -> None:
        """Record the slot, noting whether the build was waiting, and spawn."""
        self.waiting_at_release.append(Path(f"{jobserver}.waiting").exists())
        self._later(Path(f"{jobserver}.compiler"))

    def stop(self, process: str) -> None:
        """Kill a build, noting how many compilers were visible then."""
        self.visible_at_kill[process] = sum(
            Path(f"{jobserver}.compiler").exists() for jobserver in self.started
        )

    def settle(self) -> None:
        """Wait for every pending marker, so no timer outlives the test."""
        for timer in self._timers:
            timer.join()


def _detach(
    driver: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    builds: int,
) -> _Builds:
    """Run ``detach`` against fake builds and return what they observed."""
    fake = _Builds()
    monkeypatch.setattr(driver, "start", fake.start)
    monkeypatch.setattr(driver, "stop", fake.stop)
    monkeypatch.setattr(driver, "_release_slot", fake.release)
    try:
        driver.detach("adapter", tmp_path, builds)
    finally:
        fake.settle()
    return fake


@pytest.mark.parametrize("builds", range(1, CAPACITY + 1))
def test_no_build_is_killed_before_every_compiler_is_visible(
    driver: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    builds: int,
) -> None:
    """Each kill happens only once every build's compiler marker exists."""
    fake = _detach(driver, monkeypatch, tmp_path, builds)

    assert len(fake.visible_at_kill) == builds, "every started build must be killed"
    assert set(fake.visible_at_kill.values()) == {builds}, (
        "a build was killed while another build's compiler was not yet visible"
    )


@pytest.mark.parametrize("builds", range(1, CAPACITY + 1))
def test_every_build_is_waiting_before_it_is_given_its_slot(
    driver: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    builds: int,
) -> None:
    """A slot is given only to a build that has reached its pre-spawn wait."""
    fake = _detach(driver, monkeypatch, tmp_path, builds)

    assert fake.waiting_at_release == [True] * builds, (
        "a slot was given to a build that had not reached its pre-spawn wait"
    )


def test_the_visibility_waits_are_what_hold_the_kills_back(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With the waits removed, kills and releases outrun the delayed markers."""
    # What a regression that dropped the visibility waits would do.
    monkeypatch.setattr(driver, "wait_for", lambda *_a, **_k: True)

    fake = _detach(driver, monkeypatch, tmp_path, CAPACITY)

    assert min(fake.visible_at_kill.values()) < CAPACITY, (
        "the fake markers must be slow enough that dropping the waits is seen"
    )
    assert not all(fake.waiting_at_release), (
        "the fake markers must be slow enough that dropping the waits is seen"
    )


def test_more_builds_than_the_pool_holds_is_refused_up_front(
    driver: types.ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A build beyond capacity would queue forever, so no build is started."""
    fake = _Builds()
    monkeypatch.setattr(driver, "start", fake.start)

    with pytest.raises(driver.RecoveryError, match="exceed the pool's capacity"):
        driver.detach("adapter", tmp_path, CAPACITY + 1)

    assert not fake.started, "no build may start when the request is refused"
