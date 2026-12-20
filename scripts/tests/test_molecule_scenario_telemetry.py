"""Direct schema tests for the bounded scenario telemetry stream.

The scheduler tests drive telemetry through a simulated run. These tests pin the
schema on its own: fixed vocabularies, bounded labels, and the guarantee that a
path, a command argument, an environment value, or unbounded text is refused at
construction rather than emitted and scrubbed afterwards.
"""

import dataclasses
import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from molecule_scenario_policy import MAX_IDENTIFIER_LENGTH, bounded_identifier
from molecule_scenario_telemetry import (
    Event,
    JsonLineTelemetry,
    Operation,
    Outcome,
    RunCorrelatedTelemetry,
    TelemetryEvent,
    return_code_fields,
    status_outcome,
)
from syrupy.assertion import SnapshotAssertion

LOG_DIRECTORY = Path("/home/agent/worktrees/7f3d9c71/logs")
SCENARIO_TARGET = "molecule-scenario-packages-rocky10"
CLEANUP_TARGET = "molecule-cleanup-packages-rocky10"
RUN_TRACE = "agent-one-101"
SIGTERM = 15
SIGKILL = 9
BOUNDED_LABEL_ERROR = "must be a bounded identifier"
NEGATIVE_COUNT_ERROR = "must not be negative"

# Fields carrying an identity that is bounded before it reaches the event. A
# cleanup's parent is a scenario, so all three obey one rule.
BOUNDED_FIELDS = ("scenario", "trace", "parent")


def _run_start() -> TelemetryEvent:
    """Return the ``scheduler.run`` start event the scheduler emits.

    Returns
    -------
    TelemetryEvent
        Valid event used as the base for the schema cases below.
    """
    return TelemetryEvent(
        event=Event.START,
        operation=Operation.RUN,
        outcome=Outcome.START,
        worker_limit=2,
    )


def _mutated(**changes: object) -> TelemetryEvent:
    """Return the run start event with *changes* applied.

    Returns
    -------
    TelemetryEvent
        Event rebuilt from the base fields with the requested replacements.
    """
    return dataclasses.replace(_run_start(), **changes)


def _cleanup_finish() -> TelemetryEvent:
    """Return a cleanup finish event carrying every field the schema defines.

    A cleanup is the one lifecycle point that reports a parent, so it is the
    event that can populate the whole schema at once.

    Returns
    -------
    TelemetryEvent
        Event populating every field the schema defines.
    """
    return TelemetryEvent(
        event=Event.FINISH,
        operation=Operation.CLEANUP,
        outcome=Outcome.SUCCESS,
        scenario=bounded_identifier(CLEANUP_TARGET),
        ordinal=2,
        exit_status=0,
        elapsed_ms=1234,
        worker_limit=3,
        queue_depth=1,
        active_high_water=3,
        trace=bounded_identifier(RUN_TRACE),
        parent=bounded_identifier(SCENARIO_TARGET),
    )


def _accepts_scenario_label(value: str) -> bool:
    """Return whether the schema accepts *value* as a scenario label."""
    try:
        _mutated(operation=Operation.SCENARIO, scenario=value)
    except ValueError:
        return False
    return True


@pytest.mark.parametrize("event", sorted(Event))
@pytest.mark.parametrize("operation", sorted(Operation))
@pytest.mark.parametrize("outcome", sorted(Outcome))
def test_every_fixed_vocabulary_value_is_accepted(
    event: Event, operation: Operation, outcome: Outcome
) -> None:
    """Each documented event, operation, and outcome must build an event."""
    built = TelemetryEvent(event=event, operation=operation, outcome=outcome)

    assert built.payload() == {
        "event": event.value,
        "operation": operation.value,
        "outcome": outcome.value,
    }, "an event without optional fields must carry only the fixed names"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("event", "progress"),
        ("event", "START"),
        ("operation", "scenario.build"),
        ("operation", ""),
        ("outcome", "maybe"),
        ("outcome", "SUCCESS"),
    ],
)
def test_event_rejects_values_outside_the_fixed_vocabulary(
    field: str, value: str
) -> None:
    """A value outside the fixed vocabulary must be refused, not recorded."""
    with pytest.raises(ValueError, match=f"{field} must be one of") as failure:
        _mutated(**{field: value})

    assert repr(value) in str(failure.value), (
        "the failure must name the rejected value so it can be corrected"
    )


@pytest.mark.parametrize(
    "field",
    [
        "ordinal",
        "exit_status",
        "elapsed_ms",
        "worker_limit",
        "queue_depth",
        "active_high_water",
    ],
)
def test_event_rejects_negative_counts(field: str) -> None:
    """Counts are non-negative, so a negative value must be refused."""
    with pytest.raises(ValueError, match=f"the {field} field {NEGATIVE_COUNT_ERROR}"):
        _mutated(**{field: -1})


@pytest.mark.parametrize("signal", [0, -SIGKILL, -SIGTERM])
def test_event_rejects_a_non_positive_signal(signal: int) -> None:
    """A terminating signal number must be positive."""
    with pytest.raises(ValueError, match="the signal field must be a positive number"):
        _mutated(signal=signal)


def test_payload_omits_unset_fields(snapshot: SnapshotAssertion) -> None:
    """Unset optional fields must be omitted rather than sent as null."""
    assert _run_start().payload() == snapshot, (
        "unset optional fields must be omitted rather than sent as null"
    )


def test_payload_carries_every_field_that_is_set(snapshot: SnapshotAssertion) -> None:
    """A populated event must carry every field it was given a value for."""
    finish = _cleanup_finish()
    field_names = {field.name for field in dataclasses.fields(TelemetryEvent)}

    assert finish.payload() == snapshot, (
        "a populated event must carry every field it was given a value for"
    )
    # One event reports an exit status or a signal, never both, so `signal` is
    # the only field a fully populated exit cannot also carry.
    assert set(finish.payload()) == field_names - {"signal"}, (
        "a populated event must exercise every field the schema declares"
    )


def test_render_is_one_sorted_json_object() -> None:
    """A rendered event must be a single JSON object with sorted keys."""
    finish = _cleanup_finish()

    rendered = finish.render()

    assert "\n" not in rendered, "an event must render as exactly one line"
    assert json.loads(rendered) == finish.payload(), (
        "the rendered line must round-trip to the payload"
    )
    assert list(json.loads(rendered)) == sorted(finish.payload()), (
        "keys must be sorted so the line stays byte-stable between runs"
    )


def test_json_line_telemetry_emits_one_line_per_event() -> None:
    """Each emitted event must reach the sink as exactly one JSON line."""
    lines: list[str] = []
    telemetry = JsonLineTelemetry(lines.append)

    telemetry.emit(_run_start())
    telemetry.emit(_cleanup_finish())

    assert len(lines) == 2, "every event must reach the sink exactly once"
    assert [json.loads(line) for line in lines] == [
        _run_start().payload(),
        _cleanup_finish().payload(),
    ], "the emitted lines must preserve event order and content"
    assert all("\n" not in line for line in lines), (
        "a sink that writes lines must never receive an embedded newline"
    )


def test_run_correlated_telemetry_stamps_every_event_of_one_run() -> None:
    """Every event of a correlated run must carry that run's own identity."""
    lines: list[str] = []
    telemetry = RunCorrelatedTelemetry(JsonLineTelemetry(lines.append), RUN_TRACE)
    event = _run_start()

    telemetry.emit(event)
    telemetry.emit(dataclasses.replace(event, trace="another-run"))

    assert [json.loads(line)["trace"] for line in lines] == [RUN_TRACE] * 2, (
        "a correlated run must own every record it emits"
    )
    assert event.trace is None, (
        "stamping a record must not rewrite the event it was given"
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("PASS", Outcome.SUCCESS),
        ("FAIL", Outcome.FAILURE),
        ("CANCEL", Outcome.CANCEL),
        ("SKIP", Outcome.SKIP),
        ("CLEANUP-FAIL", Outcome.CLEANUP_FAILURE),
    ],
)
def test_status_outcome_maps_the_display_vocabulary(
    status: str, expected: Outcome
) -> None:
    """Every display status must map onto its fixed telemetry outcome."""
    assert status_outcome(status) == expected, f"{status} must map to {expected}"


@pytest.mark.parametrize("status", ["", "pass", "UNKNOWN", "CLEANUP-FAILED", "ERROR"])
def test_unknown_display_statuses_are_reported_as_failures(status: str) -> None:
    """An unrecognised status must never be reported as a success."""
    assert status_outcome(status) == Outcome.FAILURE, (
        f"{status!r} must not be mistaken for a successful outcome"
    )


@pytest.mark.parametrize(
    ("returncode", "expected"),
    [
        (None, (None, None)),
        (0, (0, None)),
        (7, (7, None)),
        (-SIGTERM, (None, SIGTERM)),
        (-SIGKILL, (None, SIGKILL)),
    ],
)
def test_return_code_fields_split_status_from_signal(
    returncode: int | None, expected: tuple[int | None, int | None]
) -> None:
    """A return code must report either an exit status or a signal, never both."""
    exit_status, terminating_signal = return_code_fields(returncode)

    assert (exit_status, terminating_signal) == expected, (
        f"returncode {returncode!r} must split into {expected!r}"
    )


@pytest.mark.parametrize("field", BOUNDED_FIELDS)
@pytest.mark.parametrize(
    "raw",
    [
        f"{LOG_DIRECTORY}/{SCENARIO_TARGET}",
        f"{LOG_DIRECTORY}/{SCENARIO_TARGET}.log",
        SCENARIO_TARGET * 4,
        f"{SCENARIO_TARGET} ",
        SCENARIO_TARGET.replace("-", " "),
        "molecule\tscenario",
        "",
        " ",
        "-",
    ],
)
def test_event_rejects_a_label_that_is_not_bounded(field: str, raw: str) -> None:
    """A path, an over-long name, or blank text must be refused as an identity."""
    with pytest.raises(ValueError, match=BOUNDED_LABEL_ERROR) as failure:
        _mutated(**{field: raw})

    assert f"the {field} field" in str(failure.value), (
        "the failure must name the rejected field so it can be located"
    )


@pytest.mark.parametrize("field", BOUNDED_FIELDS)
def test_bounded_labels_are_accepted_within_the_cap(field: str) -> None:
    """Bounding a raw identity must yield a label the schema accepts."""
    for raw in (
        SCENARIO_TARGET,
        f"{LOG_DIRECTORY}/{SCENARIO_TARGET}",
        CLEANUP_TARGET,
        SCENARIO_TARGET * 4,
    ):
        label = bounded_identifier(raw)
        built = _mutated(**{field: label})

        assert getattr(built, field) == label, f"{raw!r} must be bounded losslessly"
        assert len(label) <= MAX_IDENTIFIER_LENGTH, (
            f"the label for {raw!r} must stay within {MAX_IDENTIFIER_LENGTH} characters"
        )


@given(text=st.text())
def test_arbitrary_text_is_refused_unless_already_bounded(text: str) -> None:
    """A label must be accepted exactly when it is its own bounded form."""
    assert _accepts_scenario_label(text) == (bounded_identifier(text) == text), (
        f"{text!r} must be accepted only when it is already bounded"
    )


@given(text=st.text())
def test_bounding_any_raw_text_yields_an_accepted_label(text: str) -> None:
    """Whatever raw text arrives, its bounded form must be accepted."""
    label = bounded_identifier(text)

    assert _accepts_scenario_label(label), (
        f"the bounded form of {text!r} must be an accepted label"
    )
    assert len(label) <= MAX_IDENTIFIER_LENGTH, (
        f"the bounded form of {text!r} must fit the identifier cap"
    )


def test_run_depth_fields_are_bounded_integers_in_the_payload() -> None:
    """The queue depth and high-water mark are plain counts in the payload."""
    event = TelemetryEvent(
        event=Event.FINISH,
        operation=Operation.RUN,
        outcome=Outcome.SUCCESS,
        worker_limit=4,
        queue_depth=0,
        active_high_water=3,
    )
    payload = event.payload()
    assert (payload["queue_depth"], payload["active_high_water"]) == (0, 3), (
        "the depth fields must be reported as the integers they were given"
    )
