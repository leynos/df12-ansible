"""The shared CodeGraph telemetry schema, emitter and decoder.

The emitter and the sampler's decoder share one schema, so a record that the
emitter accepts decodes to the same values and anything off-schema is dropped
at both ends. Run with::

    make test
"""

from __future__ import annotations

import socket
import tempfile
import typing as typ

import pytest
from codegraph_telemetry_support import RecordingSink, telemetry_module
from hypothesis import given
from hypothesis import strategies as st

schema = telemetry_module("codegraph_telemetry", "schema")
journal = telemetry_module("codegraph_telemetry", "journal")
decode = telemetry_module("codegraph_telemetry", "decode")
emit_cli = telemetry_module("codegraph_telemetry", "emit_cli")

PROBE_FIELDS = {
    "outcome": "restarted",
    "probe_failure": "initialize_timeout",
    "history": "ok",
    "attempts": 3,
    "restarts_in_window": 1,
    "elapsed_seconds": 1.23456,
}


def _emit_probe(sink: RecordingSink, **overrides: object) -> bool:
    """Emit one ``engine_probe`` record through ``sink``.

    Returns
    -------
    bool
        What the emitter reported.
    """
    fields = {**PROBE_FIELDS, **overrides}
    return journal.Emitter(sink).emit("liveness", "engine_probe", **fields)


def test_a_record_carries_only_prefixed_authored_fields() -> None:
    """Every field beyond the journal's own is ``CODEGRAPH_`` prefixed."""
    sink = RecordingSink()

    assert _emit_probe(sink), "the sink accepted the record"

    entry = sink.entries()[0]
    authored = {key for key in entry if not key.startswith("CODEGRAPH_")}
    assert authored == {"MESSAGE", "PRIORITY", "SYSLOG_IDENTIFIER"}, (
        "only the journal's own fields may be unprefixed"
    )
    assert entry["CODEGRAPH_SCHEMA"] == "1", "the schema version is on the record"
    assert entry["CODEGRAPH_ELAPSED_SECONDS"] == "1.235", (
        "a duration is rounded to three decimal places"
    )
    assert entry["MESSAGE"] == "codegraph telemetry engine_probe", (
        "the message is fixed text with no data"
    )


@pytest.mark.parametrize(
    ("source", "event"),
    [
        ("launcher", "engine_probe"),
        ("provisioning", "engine_probe"),
        ("liveness", "invented_event"),
        ("", "engine_probe"),
    ],
)
def test_an_unknown_event_or_a_source_that_may_not_emit_it_is_dropped(
    source: str, event: str
) -> None:
    """The catalogue fixes which source may emit which event."""
    sink = RecordingSink()

    assert not journal.Emitter(sink).emit(source, event, outcome="healthy"), (
        "an off-catalogue record must be refused"
    )
    assert not sink.payloads, "nothing may reach the journal"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("outcome", "/etc/shadow"),
        ("outcome", "healthy\nCODEGRAPH_EVENT=forged"),
        ("attempts", -1),
        ("attempts", 10**12 + 1),
        ("attempts", True),
        ("attempts", 1.5),
        ("elapsed_seconds", float("nan")),
        ("elapsed_seconds", float("inf")),
        ("elapsed_seconds", -0.001),
        ("pid", 4242),
        ("restart_reason", "provisioning"),
    ],
)
def test_an_off_schema_field_is_dropped_and_the_record_survives(
    name: str, value: object
) -> None:
    """One bad field never smuggles data in and never loses its neighbours."""
    sink = RecordingSink()

    _emit_probe(sink, **{name: value})

    entry = sink.entries()[0]
    assert f"CODEGRAPH_{name.upper()}" not in entry, (
        "an invalid, unknown or foreign field must be dropped, not sent"
    )
    assert entry["CODEGRAPH_HISTORY"] == "ok", "valid neighbours are kept"
    assert "forged" not in sink.payloads[0].decode(), "no value may inject a field"


def test_a_sink_failure_is_reported_but_never_raised() -> None:
    """Emission is best-effort: a refusing sink returns false and nothing else."""
    assert not _emit_probe(RecordingSink(is_accepting=False)), (
        "a refused datagram is reported, not raised"
    )


def test_the_datagram_sink_drops_silently_without_a_journal_socket() -> None:
    """A host without the journal socket loses the record and keeps running."""
    sink = journal.DatagramSink("/nonexistent/journal/socket")
    try:
        assert not sink.send(b"CODEGRAPH_SCHEMA=1\n"), (
            "a missing socket is a dropped record"
        )
    finally:
        sink.close()


def test_the_datagram_sink_delivers_one_datagram() -> None:
    """The sink writes exactly one datagram to a listening socket."""
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        path = f"{directory}/journal"
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
            receiver.bind(path)
            sink = journal.DatagramSink(path)
            try:
                assert sink.send(b"A=1\n"), "the listening socket accepts"
            finally:
                sink.close()
            assert receiver.recv(64) == b"A=1\n", "one datagram arrives intact"


def test_a_record_round_trips_through_the_decoder() -> None:
    """What the emitter writes decodes to the values it was given."""
    sink = RecordingSink()
    _emit_probe(sink)

    record = decode.decode_entry(sink.entries()[0])

    assert record is not None, "a valid record decodes"
    assert (record.source, record.event) == ("liveness", "engine_probe"), (
        "expected (record.source, record.event) == ('liveness', 'engine_probe')"
    )
    tokens = {k: v for k, v in record.fields.items() if isinstance(v, str)}
    numbers = {k: v for k, v in record.fields.items() if not isinstance(v, str)}
    assert tokens == {
        "outcome": "restarted",
        "probe_failure": "initialize_timeout",
        "history": "ok",
    }, "every token survives"
    assert numbers == {
        "attempts": 3,
        "restarts_in_window": 1,
        "elapsed_seconds": 1.235,
    }, "every number survives with its native type"


@pytest.mark.parametrize(
    "entry",
    [
        {},
        {
            "CODEGRAPH_SCHEMA": "2",
            "CODEGRAPH_SOURCE": "liveness",
            "CODEGRAPH_EVENT": "engine_probe",
        },
        {
            "CODEGRAPH_SCHEMA": "1",
            "CODEGRAPH_SOURCE": "launcher",
            "CODEGRAPH_EVENT": "engine_probe",
        },
        {
            "CODEGRAPH_SCHEMA": "1",
            "CODEGRAPH_SOURCE": "liveness",
            "CODEGRAPH_EVENT": ["engine_probe", "engine_probe"],
        },
        {
            "CODEGRAPH_SCHEMA": "1",
            "CODEGRAPH_SOURCE": "liveness",
            "CODEGRAPH_EVENT": "engine_probe",
            "CODEGRAPH_OUTCOME": [1, 2],
        },
    ],
)
def test_the_decoder_rejects_entries_the_emitter_could_not_have_written(
    entry: dict[str, object],
) -> None:
    """A forged or malformed entry never becomes a record, or loses its field."""
    record = decode.decode_entry(entry)
    assert record is None or not record.fields, (
        "an entry off the schema yields no record or no fields"
    )


def test_the_decoder_drops_an_off_schema_value_and_keeps_the_rest() -> None:
    """A forged field value is dropped without discarding the record."""
    record = decode.decode_entry({
        "CODEGRAPH_SCHEMA": "1",
        "CODEGRAPH_SOURCE": "liveness",
        "CODEGRAPH_EVENT": "engine_probe",
        "CODEGRAPH_OUTCOME": "/home/owner/secret",
        "CODEGRAPH_HISTORY": "ok",
        "CODEGRAPH_ATTEMPTS": "-3",
    })
    assert record is not None, "the record header is valid"
    assert dict(record.fields) == {"history": "ok"}, (
        "only on-schema values survive decoding"
    )


def test_the_emit_command_sends_one_converted_record() -> None:
    """The provisioning command line becomes one schema-valid record."""
    sink = RecordingSink()

    status = emit_cli.main(
        [
            "--source",
            "provisioning",
            "--event",
            "engine_restart",
            "restart_reason=provisioning",
            "restart_action=restart",
        ],
        journal.Emitter(sink),
    )

    assert status == 0, "emission always succeeds"
    entry = sink.entries()[0]
    assert (entry["CODEGRAPH_RESTART_REASON"], entry["CODEGRAPH_RESTART_ACTION"]) == (
        "provisioning",
        "restart",
    ), "the fields arrive as given"
    assert sink.is_closed, "the command releases its sink"


def test_the_emit_command_exits_zero_when_the_record_is_dropped() -> None:
    """A refused record never fails provisioning."""
    sink = RecordingSink(is_accepting=False)
    status = emit_cli.main(
        ["--source", "provisioning", "--event", "no_such_event"],
        journal.Emitter(sink),
    )
    assert status == 0, "a dropped record is not an error"


def test_the_emit_command_refuses_a_field_without_a_value() -> None:
    """A malformed field is a usage error."""
    with pytest.raises(SystemExit) as refusal:
        emit_cli.main(["--source", "x", "--event", "y", "restart_reason"])
    assert refusal.value.code == emit_cli.USAGE_STATUS, "argparse refuses it"


_TEXT = st.one_of(
    st.text(max_size=40),
    st.sampled_from(sorted(schema.FIELDS["OUTCOME"].tokens)),
)
_VALUES = st.one_of(
    _TEXT,
    st.integers(min_value=-(10**13), max_value=10**13),
    st.floats(allow_nan=True, allow_infinity=True),
    st.booleans(),
    st.none(),
)


@given(values=st.dictionaries(st.text(max_size=20), _VALUES, max_size=12))
def test_any_input_yields_a_bounded_ascii_record_that_decodes(
    values: dict[str, typ.Any],
) -> None:
    """No input makes the emitter produce an oversized or off-schema record."""
    payload = journal.encode_record("liveness", "engine_probe", values)

    assert payload is not None, "a catalogued event always encodes"
    assert len(payload) <= schema.MAX_RECORD_BYTES, "the size cap holds"
    text = payload.decode("ascii")
    assert all("=" in line for line in text.splitlines()), (
        "every line is one KEY=value field"
    )
    entry = dict(line.split("=", 1) for line in text.splitlines())
    assert decode.decode_entry(entry) is not None, "the decoder accepts the output"
    assert set(entry) <= {
        "MESSAGE",
        "PRIORITY",
        "SYSLOG_IDENTIFIER",
        *(
            f"CODEGRAPH_{name}"
            for name in {
                "SCHEMA",
                "SOURCE",
                "EVENT",
                *schema.EVENTS["engine_probe"].fields,
            }
        ),
    }, "no field outside the event's catalogue is ever authored"
