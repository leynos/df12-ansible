"""Which of a telemetry file's records belong to the run being reported on.

The scheduler appends to its telemetry file while each scenario log is
truncated, so a reused log directory holds earlier runs' records beside the
latest run's logs. Every case below is a way of getting that wrong: attaching
an earlier run's duration, letting a later file position win, or publishing
figures for a run whose identity cannot be established at all.

The readers are exercised directly, and once through
:func:`~ci_molecule_profile.collect_gate_evidence`, because that is how the
reporting step reaches them.
"""

from __future__ import annotations

import collections.abc as cabc
import json
from pathlib import Path

import pytest
from ci_molecule_profile import collect_gate_evidence
from ci_molecule_profile_fixtures import (
    PACKAGES,
    RUN_SUFFIX,
    log_directory,
    run_telemetry_line,
    start_telemetry_line,
    telemetry_line,
)
from ci_molecule_telemetry import (
    elapsed_seconds,
    run_seconds,
    scenario_records,
    scenario_targets,
)
from hypothesis import given
from hypothesis import strategies as st
from molecule_profile_records import ScenarioEvidence
from molecule_scenario_telemetry import Outcome
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME
from molecule_telemetry_records import TelemetryRecord, parse_telemetry_line


def _records(lines: cabc.Iterable[str]) -> tuple[TelemetryRecord | None, ...]:
    """Decode fixture lines into the records the policy layer consumes."""
    return tuple(parse_telemetry_line(line) for line in lines)


class TestTheRecordsOfOneRun:
    """A file holding several runs must yield exactly one run's records."""

    def test_an_earlier_runs_terminal_record_is_not_attached(
        self, tmp_path: Path
    ) -> None:
        """Only this run's records may supply an outcome or a duration.

        The latest run was killed after scheduling its scenario but before it
        finished. Reading the earlier run's terminal record would publish its
        outcome and duration as this run's measurement.
        """
        earlier = "ci-38210798376-1"
        directory = log_directory(
            tmp_path,
            telemetry=[
                telemetry_line(PACKAGES, elapsed_ms=214_500, trace=earlier),
                run_telemetry_line(305_700, trace=earlier),
                start_telemetry_line(PACKAGES),
            ],
        )
        evidence = collect_gate_evidence(directory)

        assert evidence.run_seconds is None, (
            "an earlier run's run duration must not be published as this run's"
        )
        assert evidence.readings[0].outcome is None, (
            "an earlier run's outcome must not be attached to this run's log"
        )
        assert evidence.readings[0].process_seconds is None, (
            "an earlier run's duration must not be attached to this run's log"
        )

    def test_this_runs_records_are_read_beside_an_earlier_runs(
        self, tmp_path: Path
    ) -> None:
        """A reused directory must still yield this run's own figures.

        Filtering must not be so strict that a directory holding two runs'
        records loses the run being reported on.
        """
        earlier = "ci-38210798376-1"
        directory = log_directory(
            tmp_path,
            telemetry=[
                telemetry_line(PACKAGES, elapsed_ms=214_500, trace=earlier),
                run_telemetry_line(305_700, trace=earlier),
                telemetry_line(PACKAGES, elapsed_ms=91_200),
                run_telemetry_line(120_000),
            ],
        )
        evidence = collect_gate_evidence(directory)

        assert evidence.run_seconds == pytest.approx(120.0), (
            "this run's own run duration must be read"
        )
        assert evidence.readings[0].process_seconds == pytest.approx(91.2), (
            "this run's own scenario duration must be read"
        )

    def test_only_this_runs_later_record_decides_a_retried_scenario(
        self, tmp_path: Path
    ) -> None:
        """An earlier run's later record must not override this run's one.

        The file's order is append order, so the last matching record in the
        file can belong to another run when the directory was reused. It must
        not decide a scenario this run already finished.
        """
        earlier = "ci-38210798376-1"
        directory = log_directory(
            tmp_path,
            telemetry=[
                telemetry_line(PACKAGES, elapsed_ms=9000),
                telemetry_line(
                    PACKAGES, outcome=Outcome.FAILURE, elapsed_ms=5000, trace=earlier
                ),
            ],
        )
        by_target = scenario_records(
            _records((directory / TELEMETRY_FILE_NAME).read_text().splitlines()),
            RUN_SUFFIX,
        )

        assert by_target[PACKAGES].outcome == "success", (
            "only a record carrying this run's trace may decide its outcome"
        )
        assert by_target[PACKAGES].process_seconds == pytest.approx(9.0), (
            "only a record carrying this run's trace may decide its duration"
        )


class TestAFileWithNoTraces:
    """A file from before the field existed must remain readable."""

    def test_a_wholly_traceless_file_is_still_read(self, tmp_path: Path) -> None:
        """A file carrying no trace anywhere must remain readable.

        That is what a handwritten fixture and a run from before the trace
        field existed look like. Requiring a trace such a file never had would
        erase evidence that is real.
        """
        directory = log_directory(
            tmp_path,
            telemetry=[
                telemetry_line(PACKAGES, elapsed_ms=214_500, trace=None),
                run_telemetry_line(305_700, trace=None),
            ],
        )
        records = _records((directory / TELEMETRY_FILE_NAME).read_text().splitlines())

        assert run_seconds(records, RUN_SUFFIX) == pytest.approx(305.7), (
            "a wholly traceless file's run duration must still be read"
        )
        assert scenario_records(records, RUN_SUFFIX)[PACKAGES].process_seconds == (
            pytest.approx(214.5)
        ), "a wholly traceless file's scenario duration must still be read"

    def test_a_traceless_record_beside_a_traced_one_is_not_this_runs(
        self, tmp_path: Path
    ) -> None:
        """Once the file carries a trace, an untraced record has no provenance.

        It cannot be shown to belong to this run, so it is not read as this
        run's evidence -- even when this run's own identity is unavailable.
        """
        directory = log_directory(
            tmp_path,
            telemetry=[
                telemetry_line(PACKAGES, elapsed_ms=214_500, trace=None),
                telemetry_line(PACKAGES, elapsed_ms=91_200),
            ],
        )
        evidence = collect_gate_evidence(directory, run_suffix="ci-unrelated-9")

        assert evidence.run_seconds is None, "no run record belongs to this run"
        assert not evidence.readings, (
            "logs with no matching run provenance must not supply task evidence"
        )


def test_an_unestablished_identity_publishes_no_telemetry_figures(
    tmp_path: Path,
) -> None:
    """A run whose identity cannot be established must publish no figures.

    Publishing whichever records were found would attach an unknown run's
    measurement to this one, which is the confusion the whole module exists to
    prevent. A traced file without a matching run identity establishes no
    log provenance, so its logs must not contribute timings either.
    """
    directory = log_directory(
        tmp_path, telemetry=[telemetry_line(PACKAGES, elapsed_ms=214_500)]
    )
    evidence = collect_gate_evidence(directory, run_suffix="")

    assert evidence.run_seconds is None, (
        "no run duration may be published without a run identity"
    )
    assert not evidence.readings, (
        "no scenario evidence may be attributed without its recorded run identity"
    )


def test_a_run_recorded_twice_is_reported_by_its_last_terminal_record(
    tmp_path: Path,
) -> None:
    """A retried scenario must still be decided by its last terminal record.

    Within one run the file's order is the run's order, so the later record is
    the attempt that stands. The trace filter must not disturb that rule.
    """
    directory = log_directory(
        tmp_path,
        telemetry=[
            telemetry_line(PACKAGES, outcome=Outcome.FAILURE, elapsed_ms=5000),
            telemetry_line(PACKAGES, outcome=Outcome.SUCCESS, elapsed_ms=9000),
        ],
    )
    evidence = collect_gate_evidence(directory)

    assert evidence.readings[0].outcome == "success", (
        "the last terminal record of this run must decide the outcome"
    )
    assert evidence.readings[0].process_seconds == pytest.approx(9.0), (
        "the last terminal record of this run must decide the duration"
    )


@given(
    old=st.lists(st.integers(min_value=0, max_value=100000), max_size=8),
    current=st.lists(st.integers(min_value=0, max_value=100000), max_size=8),
    other=st.lists(st.integers(min_value=0, max_value=100000), max_size=8),
)
def test_latest_run_isolated_from_prior_and_other_runs(
    old: list[int], current: list[int], other: list[int]
) -> None:
    """The latest matching lifecycle alone determines a scenario's last finish."""

    def finish(value: int, trace: str) -> str:
        """Build a terminal scenario record for the given run and duration."""
        return json.dumps({
            "event": "finish",
            "operation": "scenario.process",
            "scenario": "demo",
            "trace": trace,
            "outcome": "success",
            "elapsed_ms": value,
        })

    start = json.dumps({
        "event": "start",
        "operation": "scheduler.run",
        "trace": "ours",
    })
    lines = (
        [start]
        + [finish(value, "ours") for value in old]
        + [start]
        + [finish(value, "ours") for value in current]
        + [finish(value, "other") for value in other]
        + ["{broken"]
    )
    expected = (
        {"demo": ScenarioEvidence("success", current[-1] / 1000)} if current else {}
    )
    assert scenario_records(_records(lines), "ours") == expected, (
        "only the last finish in the latest matching lifecycle is evidence"
    )


@given(st.one_of(st.integers(), st.booleans(), st.text(), st.none()))
def test_elapsed_accepts_only_bounded_whole_milliseconds(value: object) -> None:
    """Invalid or implausible measurements never become numeric durations."""
    expected = (
        value / 1000 if type(value) is int and -(10**13) <= value <= 10**13 else None
    )
    record = parse_telemetry_line(
        json.dumps({
            "event": "finish",
            "operation": "scenario.process",
            "elapsed_ms": value,
        })
    )
    assert record is not None, (
        "a JSON object remains typed even with an invalid duration"
    )
    assert elapsed_seconds(record) == expected, (
        "only bounded integer milliseconds are measurements"
    )


# A generated record: kind, trace, scenario name, outcome and elapsed value.
type TelemetryEvent = tuple[str, str | None, str, object, object]

REFERENCE_SCENARIOS = ("alpha", "beta")


def _encode_event(event: TelemetryEvent) -> str:
    """Serialize one generated event as the scheduler would record it."""
    kind, trace, name, outcome, elapsed = event
    record: dict[str, object] = {"trace": trace}
    if kind == "run-start":
        record.update(operation="scheduler.run", event="start")
        return json.dumps(record)
    record.update(operation="scenario.process", event=kind, scenario=name)
    if outcome is not None:
        record["outcome"] = outcome
    record["elapsed_ms"] = elapsed
    return json.dumps(record)


def _latest_lifecycle(events: list[TelemetryEvent]) -> list[TelemetryEvent]:
    """Return our events after the latest matching run start, if any."""
    ours = [event for event in events if event[1] == "ours"]
    starts = [i for i, event in enumerate(ours) if event[0] == "run-start"]
    return ours[starts[-1] + 1 :] if starts else ours


def _reference_terminal(
    current: list[TelemetryEvent], name: str
) -> tuple[str | None, float | None] | None:
    """Return the expected outcome and duration of a scenario's last finish."""
    terminal = next(
        (e for e in reversed(current) if e[0] == "finish" and e[2] == name), None
    )
    if terminal is None:
        return None
    outcome, elapsed = terminal[3:]
    return (
        outcome if isinstance(outcome, str) else None,
        elapsed / 1000 if type(elapsed) is int else None,
    )


@given(
    st.lists(
        st.tuples(
            st.sampled_from(["run-start", "start", "finish", "unknown"]),
            st.sampled_from(["ours", "other", None]),
            st.sampled_from(["alpha", "beta", "bad/name"]),
            st.sampled_from(["success", "failure", None, 42]),
            st.sampled_from([0, 1000, None, True]),
        ),
        max_size=35,
    )
)
def test_interleaved_lifecycles_match_independent_reference(
    events: list[TelemetryEvent],
) -> None:
    """Membership and last outcomes follow the latest matching lifecycle."""
    # An initial trace makes this a traced file even when later records omit it.
    encoded = [json.dumps({"trace": "ours"})]
    encoded.extend(_encode_event(event) for event in events)
    encoded.insert(len(encoded) // 2, "{incomplete")

    current = _latest_lifecycle(events)
    members = {
        name
        for kind, _, name, _, _ in current
        if kind in {"start", "finish"} and name in REFERENCE_SCENARIOS
    }
    terminals = {
        name: _reference_terminal(current, name) for name in REFERENCE_SCENARIOS
    }
    expected = {
        name: ScenarioEvidence(*value)
        for name, value in terminals.items()
        if value is not None
    }
    records = _records(encoded)
    assert scenario_targets(records, "ours") == members, (
        "membership must come only from this run's latest lifecycle"
    )
    assert scenario_records(records, "ours") == expected, (
        "the last finish must preserve only valid outcomes and durations"
    )
    assert scenario_targets(records, None) == set(), (
        "an unknown identity must not claim any traced scenario"
    )
    assert not scenario_records(records, None), (
        "an unknown identity must not claim any terminal measurement"
    )
