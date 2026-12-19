"""One whole sampler run against a scripted host.

These tests check what an operator and Prometheus rely on: counters that
persist and never fall across runs, gauges that vanish rather than read zero
when a source is unreadable, an honest completeness signal, and a textfile
that is published only after the state it reflects is saved.

Run with::

    make test
"""

from __future__ import annotations

import json
import re
import subprocess
import typing as typ

import pytest
from codegraph_telemetry_support import (
    ENGINE_UNIT,
    LIVENESS_UNIT,
    STARTED,
    FakeJournalProcess,
    liveness_entry,
    systemd_entry,
    telemetry_module,
)

if typ.TYPE_CHECKING:
    import pathlib

    from syrupy.assertion import SnapshotAssertion

reader = telemetry_module("codegraph_sampler", "journal_reader")
run = telemetry_module("codegraph_sampler", "run")
cli = telemetry_module("codegraph_sampler", "cli")
state = telemetry_module("codegraph_sampler", "state")

SHOW_OK = "ActiveState=active\nNRestarts=2\nActiveEnterTimestampMonotonic=90000000\n"


class FakeJournal:
    """Serves the same scripted entries as ``journalctl`` would, once."""

    def __init__(self, entries: list[dict[str, object]], status: int = 0) -> None:
        """Script the entries and exit status."""
        self.entries = entries
        self.status = status
        self.cursors: list[str | None] = []

    def __call__(self, argv: list[str]) -> object:
        """Return a process serving the entries after the requested cursor."""
        cursor = (
            argv[argv.index("--after-cursor") + 1] if "--after-cursor" in argv else None
        )
        self.cursors.append(cursor)
        fresh = [
            e for e in self.entries if cursor is None or str(e["__CURSOR"]) > cursor
        ]
        payload = b"".join(json.dumps(e).encode() + b"\n" for e in fresh)
        return FakeJournalProcess(payload, self.status)


def _runner(show: str | None) -> object:
    """Build a ``systemctl show`` stand-in.

    Returns
    -------
    object
        A runner returning ``show``, or failing when it is ``None``.
    """

    def runner(argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Answer with the scripted systemctl result."""
        return subprocess.CompletedProcess(
            argv, 0 if show is not None else 1, show or "", ""
        )

    return runner


def _options(tmp_path: pathlib.Path) -> object:
    """Build options targeting files under ``tmp_path``.

    Returns
    -------
    object
        The run options.
    """
    return run.Options(
        ENGINE_UNIT, LIVENESS_UNIT, tmp_path / "state.json", tmp_path / "codegraph.prom"
    )


def _host(journal: FakeJournal, show: str | None = SHOW_OK) -> object:
    """Build a host with fixed clocks.

    Returns
    -------
    object
        The host.
    """
    clock = iter(range(1000, 2000))
    return run.Host(
        _runner(show), journal, lambda: 1_000_000.0, lambda: float(next(clock))
    )


def _metrics(tmp_path: pathlib.Path) -> dict[str, float]:
    """Parse the published textfile into ``series -> value``.

    Returns
    -------
    dict[str, float]
        Each sample line keyed by its name and labels.
    """
    text = (tmp_path / "codegraph.prom").read_text()
    return {
        line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1])
        for line in text.splitlines()
        if line and not line.startswith("#")
    }


def test_a_run_publishes_counters_gauges_and_health(tmp_path: pathlib.Path) -> None:
    """A healthy run reports the journal's events and systemd's state."""
    journal = FakeJournal([
        liveness_entry(
            "engine_restart",
            100.0,
            restart_reason="liveness_check",
            restart_action="restart",
        ),
        systemd_entry(STARTED, 101.0),
    ])

    run.run(_options(tmp_path), _host(journal))

    metrics = _metrics(tmp_path)
    assert metrics['codegraph_engine_restarts_total{reason="liveness_check"}'] == 1, (
        "expected metrics['codegraph_engine_restarts_total{reason='liveness_check'}'] == 1"
    )
    assert metrics["codegraph_engine_starts_total"] == 1, (
        "expected metrics['codegraph_engine_starts_total'] == 1"
    )
    assert metrics["codegraph_engine_active"] == 1, (
        "expected metrics['codegraph_engine_active'] == 1"
    )
    assert metrics["codegraph_engine_systemd_restarts"] == 2, (
        "expected metrics['codegraph_engine_systemd_restarts'] == 2"
    )
    assert metrics["codegraph_telemetry_complete"] == 1, (
        "expected metrics['codegraph_telemetry_complete'] == 1"
    )
    assert metrics['codegraph_telemetry_section_available{section="journal"}'] == 1, (
        "expected metrics['codegraph_telemetry_section_available{section='journal'}'] == 1"
    )


def test_counters_persist_across_runs_without_double_counting(
    tmp_path: pathlib.Path,
) -> None:
    """The second run resumes after the cursor and adds only new entries."""
    entries = [systemd_entry(STARTED, 101.0)]
    journal = FakeJournal(entries)
    run.run(_options(tmp_path), _host(journal))
    entries.append(systemd_entry(STARTED, 202.0))

    run.run(_options(tmp_path), _host(journal))

    assert journal.cursors == [None, "cursor-101.0"], "the cursor is persisted"
    assert _metrics(tmp_path)["codegraph_engine_starts_total"] == 2, (
        "each start is counted exactly once"
    )


def test_an_unreadable_systemd_omits_gauges_instead_of_zeroing_them(
    tmp_path: pathlib.Path,
) -> None:
    """No measurement is no series, and the run says it was incomplete."""
    run.run(_options(tmp_path), _host(FakeJournal([]), show=None))

    text = (tmp_path / "codegraph.prom").read_text()
    assert "codegraph_engine_active " not in text, "no false zero for the state"
    assert "codegraph_engine_state{" not in text, (
        "expected 'codegraph_engine_state{' not in text"
    )
    assert "codegraph_engine_systemd_restarts" not in text, (
        "expected 'codegraph_engine_systemd_restarts' not in text"
    )
    metrics = _metrics(tmp_path)
    assert metrics['codegraph_telemetry_section_available{section="systemd"}'] == 0, (
        "expected metrics['codegraph_telemetry_section_available{section='systemd'}'] == 0"
    )
    assert metrics["codegraph_telemetry_complete"] == 0, "incomplete is explicit"


def test_an_unreadable_journal_keeps_counters_and_the_cursor(
    tmp_path: pathlib.Path,
) -> None:
    """A journalctl failure neither loses counts nor moves the cursor."""
    run.run(_options(tmp_path), _host(FakeJournal([systemd_entry(STARTED, 5.0)])))

    run.run(_options(tmp_path), _host(FakeJournal([], status=1)))

    metrics = _metrics(tmp_path)
    assert metrics["codegraph_engine_starts_total"] == 1, "totals are kept"
    assert metrics['codegraph_telemetry_section_available{section="journal"}'] == 0, (
        "expected metrics['codegraph_telemetry_section_available{section='journal'}'] == 0"
    )
    assert metrics["codegraph_telemetry_complete"] == 0, (
        "expected metrics['codegraph_telemetry_complete'] == 0"
    )
    assert (
        json.loads((tmp_path / "state.json").read_text())["cursor"] == "cursor-5.0"
    ), (
        "expected json.loads((tmp_path / 'state.json').read_text())['cursor'] == 'cursor-5.0'"
    )


def test_a_backlog_is_reported_and_drained_by_later_runs(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hitting the bound is incomplete now and converges on the next runs."""
    monkeypatch.setattr(reader, "MAX_ENTRIES", 2)
    journal = FakeJournal([systemd_entry(STARTED, 10.0 + n) for n in range(5)])

    run.run(_options(tmp_path), _host(journal))
    first = _metrics(tmp_path)
    run.run(_options(tmp_path), _host(journal))
    run.run(_options(tmp_path), _host(journal))
    last = _metrics(tmp_path)

    assert first["codegraph_telemetry_journal_backlog"] == 1, (
        "expected first['codegraph_telemetry_journal_backlog'] == 1"
    )
    assert first["codegraph_telemetry_complete"] == 0, (
        "expected first['codegraph_telemetry_complete'] == 0"
    )
    assert first["codegraph_engine_starts_total"] == 2, (
        "expected first['codegraph_engine_starts_total'] == 2"
    )
    assert last["codegraph_engine_starts_total"] == 5, "every entry is counted once"
    assert last["codegraph_telemetry_complete"] == 1, "caught up is complete again"


def test_rejected_records_are_counted_not_believed(tmp_path: pathlib.Path) -> None:
    """A forged record shows up as a rejection, never as a lifecycle count."""
    forged = liveness_entry("engine_probe", 7.0, outcome="healthy", history="ok")
    forged["_UID"] = "1000"
    journal = FakeJournal([forged, {"__CURSOR": "z", "__REALTIME_TIMESTAMP": "x"}])

    run.run(_options(tmp_path), _host(journal))

    metrics = _metrics(tmp_path)
    assert (
        metrics['codegraph_telemetry_records_rejected_total{reason="untrusted"}'] == 1
    ), (
        "expected metrics['codegraph_telemetry_records_rejected_total{reason='untrusted'}'] == 1"
    )
    assert (
        metrics['codegraph_telemetry_records_rejected_total{reason="invalid"}'] == 1
    ), (
        "expected metrics['codegraph_telemetry_records_rejected_total{reason='invalid'}'] == 1"
    )
    assert metrics['codegraph_engine_liveness_runs_total{outcome="healthy"}'] == 0, (
        "expected metrics['codegraph_engine_liveness_runs_total{outcome='healthy'}'] == 0"
    )


def test_a_damaged_state_is_reported_as_a_reset(tmp_path: pathlib.Path) -> None:
    """Counters restart from zero and the run says so."""
    (tmp_path / "state.json").write_text("garbage")

    run.run(_options(tmp_path), _host(FakeJournal([])))

    assert _metrics(tmp_path)["codegraph_telemetry_state_reset"] == 1, (
        "expected _metrics(tmp_path)['codegraph_telemetry_state_reset'] == 1"
    )
    assert json.loads((tmp_path / "state.json").read_text())["version"] == 1, (
        "a valid state replaces the damaged one"
    )


def test_state_is_saved_before_the_textfile_is_published(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed save must leave the previous textfile in place."""
    options = _options(tmp_path)
    run.run(options, _host(FakeJournal([systemd_entry(STARTED, 1.0)])))
    before = (tmp_path / "codegraph.prom").read_text()

    def refuse(_path: object, _state: object) -> None:
        """Fail the save as a full disk would."""
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(run.state, "save", refuse)

    with pytest.raises(OSError, match="No space"):
        run.run(options, _host(FakeJournal([systemd_entry(STARTED, 2.0)])))

    assert (tmp_path / "codegraph.prom").read_text() == before, "nothing was published"


def test_every_label_value_published_is_in_a_fixed_vocabulary(
    tmp_path: pathlib.Path,
) -> None:
    """The textfile's label values are a closed set, whatever the journal held."""
    journal = FakeJournal([
        systemd_entry(STARTED, 1.0, UNIT_RESULT="/home/owner/x"),
        liveness_entry(
            "engine_probe",
            2.0,
            outcome="restarted",
            probe_failure="initialize_timeout",
            history="ok",
        ),
    ])
    run.run(_options(tmp_path), _host(journal))

    text = (tmp_path / "codegraph.prom").read_text()
    values = set(re.findall(r'="([^"]*)"', text))

    assert all(re.fullmatch(r"[a-z_]+", value) for value in values), (
        f"labels must be lower-case tokens, saw {sorted(values)}"
    )
    assert not any("/" in value or value.isdigit() for value in values), (
        "no path or numeric identifier may become a label"
    )


def test_the_command_line_requires_every_option_and_a_prom_suffix() -> None:
    """A template that rendered an empty value fails instead of defaulting."""
    good = [
        "--engine-unit=e",
        "--liveness-unit=l",
        "--state=/s.json",
        "--textfile=/t/codegraph.prom",
    ]
    assert cli.parse(good).textfile.name == "codegraph.prom", (
        "expected cli.parse(good).textfile.name == 'codegraph.prom'"
    )
    for argv in (good[:-1], [*good[:-1], "--textfile=/t/codegraph.txt"]):
        with pytest.raises(SystemExit) as refusal:
            cli.parse(argv)
        assert refusal.value.code == 2, "argparse refuses the command line"


def test_main_reports_an_unwritable_target_and_exits_one(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A run that cannot publish says so and leaves the old file alone."""
    monkeypatch.setattr(cli, "system_host", lambda: _host(FakeJournal([])))
    argv = [
        "--engine-unit",
        ENGINE_UNIT,
        "--liveness-unit",
        LIVENESS_UNIT,
        "--state",
        str(tmp_path / "state.json"),
        "--textfile",
        str(tmp_path / "missing" / "codegraph.prom"),
    ]

    assert cli.main(argv) == 1, "an unpublished run fails"
    assert "[codegraph-telemetry-unpublished]" in capsys.readouterr().err, (
        "expected '[codegraph-telemetry-unpublished]' in capsys.readouterr().err"
    )


def test_the_published_metric_contract_is_stable(
    tmp_path: pathlib.Path, snapshot: SnapshotAssertion
) -> None:
    """Metric names, types and label sets are pinned; values and times are not."""
    journal = FakeJournal([
        systemd_entry(STARTED, 1.0),
        liveness_entry("engine_probe", 2.0, outcome="healthy", history="ok"),
    ])
    run.run(_options(tmp_path), _host(journal))

    text = (tmp_path / "codegraph.prom").read_text()
    contract = [
        re.sub(r" [-0-9.e+]+$", "", line)
        for line in text.splitlines()
        if not line.startswith("# HELP")
    ]
    assert contract == snapshot, "the metric contract changed; update the ADR and docs"
