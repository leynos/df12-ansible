"""The managed launcher's bounded telemetry records.

The launcher keeps printing its operator diagnostics; beside them it sends one
restricted ``launcher_run`` record per launch. These tests pin the fixed
category vocabulary against the launcher's own constants, the phase timings,
and that nothing a refusal message can carry reaches a record.

Run with::

    make test
"""

from __future__ import annotations

import pytest
from codegraph_telemetry_support import RecordingSink, telemetry_module

common = telemetry_module("codegraph_mcp", "common")
telemetry = telemetry_module("codegraph_mcp", "telemetry")
schema = telemetry_module("codegraph_telemetry", "schema")
journal = telemetry_module("codegraph_telemetry", "journal")
decode = telemetry_module("codegraph_telemetry", "decode")


def _categories() -> list[str]:
    """Return every ``CATEGORY_*`` constant the launcher declares.

    Returns
    -------
    list[str]
        The bracketed diagnostic categories.
    """
    return [
        value
        for name, value in vars(common).items()
        if name.startswith("CATEGORY_") and isinstance(value, str)
    ]


def _recorder(
    sink: RecordingSink, *, ticks: tuple[float, ...] = ()
) -> telemetry.LaunchRecorder:
    """Build a recorder over ``sink`` with a scripted monotonic clock.

    Returns
    -------
    telemetry.LaunchRecorder
        The recorder.
    """
    clock = iter(ticks)
    return telemetry.LaunchRecorder(journal.Emitter(sink), lambda: next(clock))


def test_the_schema_vocabulary_is_exactly_the_launcher_categories() -> None:
    """A new ``CATEGORY_*`` constant must be added to the schema, and vice versa."""
    tokens = {telemetry.category_token(category) for category in _categories()}

    assert tokens == schema.FIELDS["LAUNCHER_CATEGORY"].tokens, (
        "the schema's launcher categories must equal the CATEGORY_* constants"
    )


@pytest.mark.parametrize("category", _categories())
def test_every_category_survives_the_emitter_and_the_decoder(category: str) -> None:
    """Each refusal category is accepted and decodes to its own token."""
    sink = RecordingSink()
    recorder = _recorder(sink)

    recorder.refused(category)

    record = decode.decode_entry(sink.entries()[0])
    assert record.fields["launcher_category"] == telemetry.category_token(category), (
        "the category round-trips as its fixed token"
    )
    assert record.fields["launch_result"] == "refused", "the result is refused"


def test_phases_are_timed_even_when_they_end_in_a_refusal() -> None:
    """The failing phase's elapsed time is recorded with the refusal."""
    sink = RecordingSink()
    recorder = _recorder(sink, ticks=(0.0, 0.25, 1.0, 4.5))

    with recorder.phase("workspace"):
        pass
    with pytest.raises(RuntimeError), recorder.phase("socket"):
        raise RuntimeError

    recorder.refused(common.CATEGORY_DAEMON_UNAVAILABLE)

    fields = decode.decode_entry(sink.entries()[0]).fields
    assert fields["workspace_seconds"] == pytest.approx(0.25), (
        "the finished phase is timed"
    )
    assert fields["socket_seconds"] == pytest.approx(3.5), (
        "the refused phase is timed too"
    )
    assert "attach_seconds" not in fields, "a phase that never ran is absent"


def test_an_attached_launch_carries_no_category() -> None:
    """A successful launch has a result and durations only."""
    sink = RecordingSink()
    recorder = _recorder(sink, ticks=(0.0, 0.1))
    with recorder.phase("attach"):
        pass

    recorder.attached()

    fields = decode.decode_entry(sink.entries()[0]).fields
    assert fields == {"launch_result": "attached", "attach_seconds": 0.1}, (
        "only the result and the timings are recorded"
    )


def test_a_disconnect_is_its_own_record_without_fields() -> None:
    """An attached session that loses the engine adds one bare record."""
    sink = RecordingSink()
    recorder = _recorder(sink)

    recorder.disconnected()

    entry = sink.entries()[0]
    assert entry["CODEGRAPH_EVENT"] == "launcher_disconnect", "the event is its own"
    assert sorted(k for k in entry if k.startswith("CODEGRAPH_")) == [
        "CODEGRAPH_EVENT",
        "CODEGRAPH_SCHEMA",
        "CODEGRAPH_SOURCE",
    ], "no field beyond the three that every record carries"


def test_a_recorder_without_an_emitter_is_silent() -> None:
    """A launcher whose telemetry package is not installed behaves as before."""
    recorder = telemetry.LaunchRecorder(None)

    with recorder.phase("workspace"):
        pass
    recorder.attached()
    recorder.refused(common.CATEGORY_ENGINE_OWNER)
    recorder.disconnected()
    recorder.close()


def test_a_refusal_message_never_reaches_a_record() -> None:
    """The diagnostic's path, PID and OS error text are not telemetry."""
    sink = RecordingSink()
    error = common.LauncherError(
        common.CATEGORY_WORKSPACE_UNREADABLE,
        "cannot read /home/owner/secret-project (pid 4242): token=abc123",
    )

    _recorder(sink).refused(error.category)

    payload = sink.payloads[0].decode()
    for leaked in ("/home", "secret", "4242", "token", "abc123"):
        assert leaked not in payload, f"{leaked!r} must not appear in the record"


def test_an_unknown_category_drops_the_field_not_the_launch() -> None:
    """An off-vocabulary category cannot become a label."""
    sink = RecordingSink()

    _recorder(sink).refused("[codegraph-mcp-/etc/shadow]")

    fields = decode.decode_entry(sink.entries()[0]).fields
    assert fields == {"launch_result": "refused"}, "the bad category is dropped"
