"""Unit tests for the scenario's run history and PID ownership.

The reader may attribute an unattributed record by ``ExecMainPID`` only when no
earlier run of the unit used that PID. The fixture records every run it starts
as ``INVOCATION PID`` in a history file, and the reader refuses (fails closed,
with a named reason) unless that history is established to be complete: the
timer never fired, and PID 1's own start records for the unit match the history
one for one. It also refuses when the history is missing, unreadable, lacks this
run or shows the PID under another invocation.

Run with::

    uv run pytest tests/test_codegraph_fixture_liveness_history.py
"""

from __future__ import annotations

import json
import pathlib
import types

import pytest
from codegraph_fixture_world import (
    INVOCATION,
    fake_timing,
    load_scenario_module,
    ownership,
    start_record,
    timer_show,
)

PID = 8083
START_USEC = 5_000_000
EARLIER = "e" * 32


@pytest.fixture(name="history_module", scope="module")
def history_fixture() -> types.ModuleType:
    """Return the run history module."""
    return load_scenario_module("codegraph_fixture_history")


@pytest.fixture(name="liveness", scope="module")
def liveness_fixture() -> types.ModuleType:
    """Return the liveness reader module."""
    return load_scenario_module("codegraph_fixture_liveness")


@pytest.mark.parametrize(
    ("history", "is_clean"),
    [
        ([(INVOCATION, PID)], True),
        ([(EARLIER, 7000), (INVOCATION, PID)], True),
        ([(EARLIER, PID), (INVOCATION, PID)], False),
        ([(INVOCATION, PID), (EARLIER, PID)], False),
        ([(EARLIER, 7000)], False),
        ([(INVOCATION, 4242)], False),
        ([], False),
        (None, False),
    ],
)
def test_ownership_needs_this_run_listed_and_the_pid_unshared(
    history_module: types.ModuleType,
    history: list[tuple[str, int]] | None,
    is_clean: bool,
) -> None:
    """Only a history listing this run once with this PID alone establishes it."""
    problem = history_module.pid_ownership_problem(history, INVOCATION, PID)

    assert (problem is None) == is_clean, f"{history!r} gave {problem!r}"
    if not is_clean:
        assert problem, "a refusal must say why"


def test_history_is_read_from_lines_of_invocation_and_pid(
    history_module: types.ModuleType, tmp_path: pathlib.Path
) -> None:
    """The file format is one ``INVOCATION PID`` pair per line."""
    path = tmp_path / "runs"
    path.write_text(f"{INVOCATION} {PID}\n{EARLIER} 7000\n", encoding="utf-8")

    pairs = history_module.read_history(path)
    assert pairs == [(INVOCATION, PID), (EARLIER, 7000)], f"read {pairs!r}"


@pytest.mark.parametrize(
    "content", ["garbage\n", f"{INVOCATION} notapid\n", f"{INVOCATION}\n"]
)
def test_an_unreadable_history_is_none(
    history_module: types.ModuleType, tmp_path: pathlib.Path, content: str
) -> None:
    """A malformed line makes the whole history untrustworthy."""
    path = tmp_path / "runs"
    path.write_text(content, encoding="utf-8")

    assert history_module.read_history(path) is None, "must fail closed"


def test_a_missing_history_is_none(
    history_module: types.ModuleType, tmp_path: pathlib.Path
) -> None:
    """No file means no run was recorded."""
    assert history_module.read_history(tmp_path / "absent") is None, "must fail closed"


def test_a_timer_that_never_fired_is_clean(history_module: types.ModuleType) -> None:
    """A stopped timer that never triggered cannot have started the unit."""
    assert history_module.timer_problem(timer_show()) is None, "must be clean"


def test_a_stopped_timers_residual_next_elapse_is_not_an_arming(
    history_module: types.ModuleType,
) -> None:
    """Systemd keeps the last computed elapse after a stop, as the guest showed.

    The first Molecule run that enforced this refused a stopped timer whose
    ``NextElapseUSecMonotonic`` was still set; an inactive timer cannot fire.
    """
    shown = timer_show(NextElapseUSecMonotonic="59min", NextElapseUSecRealtime="x")

    assert history_module.timer_problem(shown) is None, "residue is not armed state"


def test_a_stopped_timer_may_show_a_trigger_the_service_start_caused(
    history_module: types.ModuleType,
) -> None:
    """Starting the service by hand updated the stopped timer's last trigger.

    The guest showed ``LastTriggerUSec`` empty before the first run and set
    after it, with the timer still inactive, so at read time only the timer
    being stopped is judged; the baseline is judged before the first run.
    """
    shown = timer_show(LastTriggerUSec="Sat 2026-12-05 03:01:44 GMT")

    assert history_module.timer_problem(shown) is None, "not evidence of a fire"
    assert history_module.timer_baseline_problem(shown), "but it is before a run"


@pytest.mark.parametrize(
    "shown",
    [
        timer_show(ActiveState="active"),
        timer_show(ActiveState="activating"),
        "LastTriggerUSec=",
        "",
    ],
)
def test_a_timer_that_may_fire_is_refused(
    history_module: types.ModuleType, shown: str
) -> None:
    """An active timer, or no answer, fails closed."""
    assert history_module.timer_problem(shown), f"{shown!r} must be refused"


@pytest.mark.parametrize(
    "shown",
    [
        timer_show(LastTriggerUSec="Fri 2026-12-04 12:18:28 GMT"),
        timer_show(LastTriggerUSecMonotonic="3d 17min"),
        timer_show(ActiveState="active"),
        "",
    ],
)
def test_the_baseline_timer_must_never_have_triggered(
    history_module: types.ModuleType, shown: str
) -> None:
    """Before the first run, any trigger or an active timer is refused."""
    assert history_module.timer_baseline_problem(shown), f"{shown!r} must be refused"


def test_a_baseline_timer_that_never_fired_is_clean(
    history_module: types.ModuleType,
) -> None:
    """The recorded guest values before the first run are accepted."""
    assert history_module.timer_baseline_problem(timer_show()) is None, "must be clean"


def _starts(*invocations: str | None) -> str:
    """Render PID 1's start records, one per invocation (``None`` names none).

    Returns
    -------
    str
        JSON lines.
    """
    return "\n".join(start_record(i, job) for job, i in enumerate(invocations, 1))


@pytest.mark.parametrize(
    ("history", "starts", "is_complete"),
    [
        ([(INVOCATION, PID)], _starts(INVOCATION), True),
        ([(EARLIER, 7000), (INVOCATION, PID)], _starts(EARLIER, INVOCATION), True),
        ([(INVOCATION, PID)], _starts(EARLIER, INVOCATION), False),
        ([(INVOCATION, PID)], _starts(None, INVOCATION), False),
        ([(INVOCATION, PID)], _starts(INVOCATION, INVOCATION), False),
        ([(EARLIER, 7000), (INVOCATION, PID)], _starts(INVOCATION), False),
        ([(INVOCATION, PID)], "", False),
        # Equal counts and every ID listed, yet not one-to-one: A twice, B never.
        (
            [(EARLIER, 7000), (INVOCATION, PID), ("d" * 32, 7001)],
            _starts(EARLIER, EARLIER, "d" * 32),
            False,
        ),
        (
            [(EARLIER, 7000), (INVOCATION, PID)],
            _starts(INVOCATION, INVOCATION),
            False,
        ),
    ],
)
def test_pid_1_start_records_must_match_the_history_one_for_one(
    history_module: types.ModuleType,
    history: list[tuple[str, int]],
    starts: str,
    is_complete: bool,
) -> None:
    """An unlisted, unnamed, repeated or missing start means the history is partial."""
    problem = history_module.start_records_problem(history, starts)

    assert (problem is None) == is_complete, f"{starts!r} gave {problem!r}"


def test_only_pid_1_start_records_of_the_unit_are_counted(
    history_module: types.ModuleType,
) -> None:
    """Other PIDs, messages and units sharing the journal do not skew the count."""
    noise = [
        json.dumps({"_PID": "8083", "MESSAGE_ID": "x", "MESSAGE": "outcome=healthy"}),
        json.dumps({
            "_PID": "1",
            "MESSAGE_ID": "other",
            "UNIT": "codegraph-engine-liveness.service",
        }),
        json.dumps({
            "_PID": "1",
            "MESSAGE_ID": "7d4958e842da4a758f6c1cdc7b36dcc5",
            "UNIT": "other.service",
        }),
        "not json",
    ]
    text = "\n".join([*noise, start_record(INVOCATION)])

    problem = history_module.start_records_problem([(INVOCATION, PID)], text)
    assert problem is None, f"noise was counted: {problem!r}"


def _read(liveness: types.ModuleType, evidence: object) -> list[str]:
    """Read a late unattributed record with *evidence* scripted.

    Returns
    -------
    list[str]
        The outcome lines.
    """
    record = json.dumps({
        "MESSAGE": "outcome=healthy attempt=1",
        "_PID": str(PID),
        "_STREAM_ID": "s1",
        "__MONOTONIC_TIMESTAMP": str(START_USEC + 10),
    })

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer the indexed query empty and the unit query with the record."""
        del timeout_seconds
        return "" if any(a.startswith("_SYSTEMD") for a in argv) else record

    environment = liveness.Environment(
        journal,
        fake_timing().timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=evidence,
    )
    return liveness.read_outcome(INVOCATION, 100, environment)


def test_a_clean_history_lets_the_late_record_through(
    liveness: types.ModuleType,
) -> None:
    """With ownership established the late record is the run's outcome."""
    found = _read(liveness, ownership([(INVOCATION, PID)]))
    assert found == ["outcome=healthy attempt=1"], f"got {found!r}"


@pytest.mark.parametrize(
    "evidence",
    [
        ownership([(EARLIER, PID), (INVOCATION, PID)]),
        ownership([]),
        ownership(None),
        # The case that motivated the completeness checks: an earlier run the
        # ledger lacks, whose own start record names no invocation, on a PID
        # this run reused, with its outcome arriving late.
        ownership(
            [(INVOCATION, PID)], starts=[start_record(None), start_record(INVOCATION)]
        ),
        ownership(
            [(INVOCATION, PID)],
            starts=[start_record(EARLIER), start_record(INVOCATION)],
        ),
        ownership([(INVOCATION, PID)], timer=timer_show(ActiveState="active")),
        ownership([(INVOCATION, PID)], timer=""),
    ],
)
def test_an_unestablished_ownership_fails_closed_with_its_reason(
    liveness: types.ModuleType, evidence: object
) -> None:
    """A colliding, partial or untrustworthy history names itself in the failure."""
    with pytest.raises(liveness.MissingOutcomeError) as raised:
        _read(liveness, evidence)

    assert "PID ownership" in raised.value.reason, raised.value.reason


def test_an_attributed_record_needs_no_history(liveness: types.ModuleType) -> None:
    """Attributed records never depended on PIDs, so a missing history is fine."""
    record = json.dumps({
        "MESSAGE": "outcome=healthy attempt=1",
        "_SYSTEMD_INVOCATION_ID": INVOCATION,
    })

    def journal(argv: list[str], timeout_seconds: float) -> str:
        """Answer both queries with the attributed record."""
        del argv, timeout_seconds
        return record

    environment = liveness.Environment(
        journal,
        fake_timing().timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=ownership(None),
    )

    found = liveness.read_outcome(INVOCATION, 100, environment)
    assert found == ["outcome=healthy attempt=1"], f"got {found!r}"


def test_an_attributed_outcome_never_consults_the_ownership_sources(
    liveness: types.ModuleType, history_module: types.ModuleType
) -> None:
    """The extra journal and systemd queries are made only when a PID decides."""

    def forbidden(*_args: object) -> object:
        """Fail if the reader reaches for ownership evidence."""
        message = "ownership evidence was consulted"
        raise AssertionError(message)

    record = json.dumps({
        "MESSAGE": "outcome=healthy attempt=1",
        "_SYSTEMD_INVOCATION_ID": INVOCATION,
    })
    environment = liveness.Environment(
        lambda _argv, _timeout: record,
        fake_timing().timing,
        run_facts=lambda _i, _t: liveness.RunFacts(PID, START_USEC),
        ownership=history_module.Ownership(forbidden, forbidden, forbidden),
    )

    found = liveness.read_outcome(INVOCATION, 100, environment)
    assert found == ["outcome=healthy attempt=1"], f"got {found!r}"
