"""Tests for the split between observing an environment and recording it.

``observe`` is the only probe step that touches the world, so these tests drive
it entirely through substituted sources -- the project's files included -- and
check it reads nothing else. The record builders must be pure, and agreeing
with themselves is not enough to show that: a builder that read the same file
twice would agree too. So they also run under tripwires that fail on any clock
reading, filesystem access, metadata read or process launch.
"""

from __future__ import annotations

import builtins
import importlib.metadata
import os
import subprocess
import time
import typing as typ
from pathlib import Path

from molecule_toolchain_observation import (
    ProbeObservation,
    ProbeSources,
    build_probe_record,
    observe,
)
from molecule_toolchain_probe import (
    DistributionReading,
    LockAgreement,
    ProbeSubject,
    fingerprint,
)
from molecule_toolchain_project import LockCheck
from molecule_toolchain_report import lock_record

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    import pytest

READINGS: typ.Final = (
    DistributionReading(name="ansible-core", version="2.20.5"),
    DistributionReading(name="molecule", version="26.9.0"),
    DistributionReading(name="pyyaml", version="6.0.3"),
)
PYTHON: typ.Final = {"version": "3.12.16", "executable": "/x/python", "prefix": "/x"}


class _Recorder:
    """Fake sources that answer from fixed values and log every call."""

    def __init__(self, clock_readings: cabc.Sequence[float]) -> None:
        """Start with the clock readings ``observe`` should consume, in order."""
        self.calls: list[str] = []
        self._clock = list(clock_readings)

    def sources(self) -> ProbeSources:
        """Return sources whose every reading is recorded and fixed."""
        return ProbeSources(
            clock=self._tick,
            python=lambda: self._log("python", dict(PYTHON)),
            distributions=lambda: self._log("distributions", list(READINGS)),
            programs=lambda names: self._log(
                "programs", [{"program": name, "path": None} for name in names]
            ),
            command=lambda argv: self._log(
                "command", {"argv": list(argv), "status": 0, "stdout": "banner"}
            ),
            project=lambda path, extra: self._log(
                "project", {"path": str(path), "lock": "fixed", "extra": extra}
            ),
            agreement=lambda _path, readings: self._log(
                "agreement",
                LockAgreement(checked=len(readings), missing=(), mismatched=()),
            ),
        )

    def _tick(self) -> float:
        """Return the next scripted clock reading."""
        self.calls.append("clock")
        return self._clock.pop(0)

    def _log[T](self, name: str, value: T) -> T:
        """Record a call by name and return its fixed answer."""
        self.calls.append(name)
        return value


def _observation(
    project: dict[str, str] | None = None, agreement: LockAgreement | None = None
) -> ProbeObservation:
    """Return a fixed observation, optionally naming a project and its verdict."""
    return ProbeObservation(
        started=100.0,
        finished=101.5,
        python=dict(PYTHON),
        programs=[{"program": "molecule", "path": "/x/bin/molecule"}],
        command={"argv": ["molecule", "--version"], "status": 0, "stdout": "m"},
        readings=READINGS,
        project=project,
        agreement=agreement,
    )


def test_building_a_record_is_pure() -> None:
    """The same observation always builds the same record.

    A builder that read the clock or the environment itself would make a
    record impossible to reproduce from its readings, which is what the split
    exists to allow.
    """
    observation = _observation()

    first = build_probe_record("molecule", observation, limit=2)
    second = build_probe_record("molecule", observation, limit=2)

    assert first == second, "building one observation twice must agree exactly"
    assert (first["started"], first["finished"]) == (100.0, 101.5), (
        "the record must carry the observation's clock readings, not new ones"
    )


def test_a_record_lists_a_bounded_set_but_fingerprints_all_of_it() -> None:
    """The limit truncates the listing, never the identity of the environment."""
    record = build_probe_record("molecule", _observation(), limit=1)

    assert record["packages"] == [READINGS[0]._asdict()], (
        "the listing must stop at the limit"
    )
    assert record["package_count"] == len(READINGS), (
        "the count must describe every installed distribution"
    )
    assert record["fingerprint"] == fingerprint(READINGS), (
        "the fingerprint must cover the whole set, not the truncated listing"
    )


def test_project_sections_appear_only_when_observed() -> None:
    """A record names a project and its lock verdict only when one was read."""
    bare = build_probe_record("bare", _observation(), limit=1)
    agreement = LockAgreement(checked=3, missing=("extra",), mismatched=())
    named = build_probe_record(
        "named",
        _observation(project={"path": "/p", "lock": "l"}, agreement=agreement),
        limit=1,
    )

    assert "project" not in bare, "no project section without a project"
    assert "lock_agreement" not in bare, "no lock verdict without a project"
    assert named["project"] == {"path": "/p", "lock": "l"}, (
        "the observed project must be recorded as read"
    )
    assert named["lock_agreement"] == {
        "ok": False,
        "checked": 3,
        "missing": ["extra"],
        "mismatched": [],
    }, "the lock verdict must be recorded with its reasons"


def test_observe_reads_only_through_its_sources() -> None:
    """Every reading comes from the substituted sources, bracketed by the clock."""
    recorder = _Recorder(clock_readings=(10.0, 12.5))

    observation = observe(
        project=None,
        extra=None,
        subject=ProbeSubject(
            programs=("molecule",), command=("molecule", "-V"), limit=1
        ),
        sources=recorder.sources(),
    )

    assert (observation.started, observation.finished) == (10.0, 12.5), (
        "the observation must be bracketed by the first and last clock reading"
    )
    assert recorder.calls[0] == "clock" and recorder.calls[-1] == "clock", (
        f"the clock must open and close the observation; calls were {recorder.calls}"
    )
    assert observation.readings == READINGS, "distributions must come from sources"
    assert observation.command == {
        "argv": ["molecule", "-V"],
        "status": 0,
        "stdout": "banner",
    }, "the command banner must come from the substituted runner"
    assert observation.project is None, "no project must be read when none is named"


def test_observe_skips_the_command_when_none_is_requested() -> None:
    """An empty command is not run, so no process is launched for it."""
    recorder = _Recorder(clock_readings=(1.0, 2.0))

    observation = observe(
        project=None,
        extra=None,
        subject=ProbeSubject(programs=(), command=(), limit=1),
        sources=recorder.sources(),
    )

    assert observation.command is None, "an unrequested command must be absent"
    assert "command" not in recorder.calls, "no command runner may be invoked"


def test_observe_reads_the_named_project_only_through_its_sources() -> None:
    """A named project's digests and lock verdict come from the sources too.

    The path names a directory that does not exist, so a direct read of the
    project's files would raise rather than pass.
    """
    project = Path("/nonexistent/observed-project")
    recorder = _Recorder(clock_readings=(1.0, 2.0))

    observation = observe(
        project=project,
        extra="podman",
        subject=ProbeSubject(programs=(), command=(), limit=1),
        sources=recorder.sources(),
    )

    assert observation.project == {
        "path": str(project),
        "lock": "fixed",
        "extra": "podman",
    }, "the project section must come from the substituted project reader"
    assert observation.agreement is not None, "a named project must be compared"
    assert observation.agreement.checked == len(READINGS), (
        "the lock comparison must cover the observed readings"
    )
    assert {"project", "agreement"} <= set(recorder.calls), (
        f"both project readings must go through the sources: {recorder.calls}"
    )


FACILITIES: typ.Final = (
    (time, "time"),
    (time, "monotonic"),
    (builtins, "open"),
    (os, "open"),
    (os, "stat"),
    (os, "listdir"),
    (os, "scandir"),
    (Path, "open"),
    (Path, "read_bytes"),
    (Path, "read_text"),
    (Path, "write_text"),
    (Path, "stat"),
    (Path, "resolve"),
    (subprocess, "run"),
    (subprocess, "Popen"),
    (importlib.metadata, "distributions"),
)


class _ReachedFacilityError(Exception):
    """Raised inside a pure builder that reached a forbidden facility."""


def _run_under_tripwires[T](
    monkeypatch: pytest.MonkeyPatch, build: cabc.Callable[[], T]
) -> tuple[T | None, list[str]]:
    """Run ``build`` with every facility armed, and report what it reached.

    The tripwires are disarmed before anything is asserted, because pytest's
    own failure reporting reads files and would trip them too.

    Returns
    -------
    tuple[T | None, list[str]]
        The built value, or ``None`` if a tripwire stopped it, and the names of
        the facilities the builder reached.
    """
    reached: list[str] = []

    def arm(name: str) -> cabc.Callable[..., typ.NoReturn]:
        """Return a stand-in that records ``name`` and stops the builder."""

        def tripwire(*_args: object, **_kwargs: object) -> typ.NoReturn:
            """Record the facility and abort the build."""
            reached.append(name)
            raise _ReachedFacilityError(name)

        return tripwire

    built: T | None = None
    with monkeypatch.context() as patch:
        for owner, attribute in FACILITIES:
            patch.setattr(owner, attribute, arm(f"{owner.__name__}.{attribute}"))
        try:
            built = build()
        except _ReachedFacilityError:
            built = None
    return built, reached


def test_building_a_probe_record_touches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``build_probe_record`` reads no clock, file, metadata or process."""
    agreement = LockAgreement(checked=3, missing=(), mismatched=())
    observation = _observation(project={"path": "/p", "lock": "l"}, agreement=agreement)

    record, reached = _run_under_tripwires(
        monkeypatch, lambda: build_probe_record("molecule", observation, limit=2)
    )

    assert not reached, f"a pure record builder reached {reached}"
    assert record is not None, "the record must still be built in full"
    assert record["lock_agreement"]["ok"], "the lock verdict must be recorded"


def test_building_a_lock_record_touches_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``lock_record`` takes its clock readings rather than reading the clock."""
    check = LockCheck(
        project=Path("/p"),
        ok=True,
        missing=(),
        extra=(),
        locked_version="0.0.0",
        manifest_version="0.0.0",
    )

    record, reached = _run_under_tripwires(
        monkeypatch, lambda: lock_record(check, 5.0, 6.0)
    )

    assert not reached, f"a pure record builder reached {reached}"
    assert record is not None, "the record must still be built"
    assert (record["started"], record["finished"]) == (5.0, 6.0), (
        "the record must carry the readings it was given"
    )
