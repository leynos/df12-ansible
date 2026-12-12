"""Read failures are reported as what they are, not as missing evidence.

An absent telemetry file and an unreadable one both yield no readings, but only
the first is a fact about the run; the second is a reporting failure that a
reader must be told about. These cases pin the typed read, the per-log read
status, and the diagnostics the reporting command emits while still exiting
zero.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
from ci_evidence_reads import TelemetryStatus, read_telemetry, retained_logs
from ci_molecule_profile import (
    EVIDENCE_FILE_NAME,
    collect_gate_evidence,
    main,
    read_diagnostics,
)
from ci_molecule_profile_fixtures import (
    PACKAGES,
    RUN_SUFFIX,
    log_directory,
    run_telemetry_line,
    telemetry_line,
)
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _write_telemetry(directory: Path, data: bytes) -> Path:
    """Replace the directory's telemetry file with *data*."""
    path = directory / TELEMETRY_FILE_NAME
    path.write_bytes(data)
    return path


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (None, TelemetryStatus.ABSENT),
        (b"\xff", TelemetryStatus.UNREADABLE),
        (b"{broken\n", TelemetryStatus.UNPROVEN),
        (b"", TelemetryStatus.READ),
    ],
    ids=["absent", "undecodable", "malformed-unproven", "empty"],
)
def test_the_read_names_what_the_file_established(
    tmp_path: Path, data: bytes | None, expected: TelemetryStatus
) -> None:
    """Each way the file can fail is a distinct status."""
    path = tmp_path / TELEMETRY_FILE_NAME
    if data is not None:
        path.write_bytes(data)
    read = read_telemetry(path, RUN_SUFFIX)
    assert read.status is expected, f"expected {expected}, got {read.status}"
    assert read.is_usable is (
        expected in {TelemetryStatus.READ, TelemetryStatus.ABSENT}
    ), "only a read or an absent file may supply evidence"


def test_a_malformed_final_line_beside_traced_records_is_still_read(
    tmp_path: Path,
) -> None:
    """An interrupted final write does not discard this run's records."""
    line = telemetry_line(PACKAGES, elapsed_ms=1000)
    path = _write_telemetry(tmp_path, f"{line}\n{{broken".encode())
    read = read_telemetry(path, RUN_SUFFIX)
    assert read.status is TelemetryStatus.READ, "traced records establish the run"
    record, malformed = read.records
    assert record is not None and record.scenario == PACKAGES, (
        "the valid record must leave the file adapter as typed evidence"
    )
    assert malformed is None, "the interrupted final line must remain distinguishable"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"\xff", TelemetryStatus.UNREADABLE),
        (
            (run_telemetry_line(7000, trace=None) + "\n{broken").encode(),
            TelemetryStatus.UNPROVEN,
        ),
        (b"{}\n", TelemetryStatus.UNPROVEN),
        (
            (telemetry_line(PACKAGES, trace="ci-other-1") + "\n{broken").encode(),
            TelemetryStatus.UNPROVEN,
        ),
    ],
    ids=[
        "undecodable",
        "malformed-unproven",
        "object-that-is-not-a-record",
        "only-another-runs-trace",
    ],
)
def test_unusable_telemetry_is_exposed_and_still_excludes_stale_logs(
    tmp_path: Path, data: bytes, expected: TelemetryStatus
) -> None:
    """The evidence names the failed read instead of looking merely empty."""
    directory = log_directory(tmp_path, telemetry=[])
    _write_telemetry(directory, data)
    evidence = collect_gate_evidence(directory)
    assert evidence.telemetry is expected, f"expected {expected} in the evidence"
    assert not evidence.readings, "unproven logs must not become current readings"
    assert read_diagnostics(evidence), "the failed read must produce a diagnostic"


def test_an_absent_telemetry_file_is_not_a_read_failure(tmp_path: Path) -> None:
    """A run killed before the scheduler wrote anything keeps its logs."""
    evidence = collect_gate_evidence(log_directory(tmp_path))
    assert evidence.telemetry is TelemetryStatus.ABSENT, "the file was never written"
    assert [reading.target for reading in evidence.readings] == [PACKAGES], (
        "the legacy log fallback must still apply"
    )
    assert not read_diagnostics(evidence), "an absent file is not a reporting failure"


def test_public_evidence_keeps_absent_and_unusable_reads_distinct(
    tmp_path: Path,
) -> None:
    """The profiling query preserves why telemetry could not be used."""
    absent = collect_gate_evidence(log_directory(tmp_path / "absent"))
    unreadable_directory = log_directory(tmp_path / "unreadable", telemetry=[])
    _write_telemetry(unreadable_directory, b"\xff")
    unreadable = collect_gate_evidence(unreadable_directory)
    unproven_directory = log_directory(tmp_path / "unproven", telemetry=[])
    _write_telemetry(unproven_directory, b"{broken\n")
    unproven = collect_gate_evidence(unproven_directory)

    assert (
        absent.telemetry,
        unreadable.telemetry,
        unproven.telemetry,
    ) == (
        TelemetryStatus.ABSENT,
        TelemetryStatus.UNREADABLE,
        TelemetryStatus.UNPROVEN,
    ), "the public evidence must distinguish missing, unreadable and unproven files"
    assert absent.readings, "absent telemetry still allows the documented log fallback"
    assert not unreadable.readings and not unproven.readings, (
        "unusable telemetry must not publish stale log evidence"
    )


def test_an_unreadable_log_is_reported_per_scenario(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log that exists but cannot be read is named, not silently emptied."""
    directory = log_directory(
        tmp_path, telemetry=[telemetry_line(PACKAGES, elapsed_ms=2000)]
    )
    log = directory / f"{PACKAGES}.log"
    original = Path.read_text

    def read_text(
        path: Path, encoding: str | None = None, errors: str | None = None
    ) -> str:
        """Fail reads of the scenario log while preserving other reads."""
        if path == log:
            message = "unreadable log"
            raise PermissionError(message)
        return original(path, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", read_text)
    evidence = collect_gate_evidence(directory)
    assert evidence.unreadable_logs == (PACKAGES,), "the unreadable log must be named"
    assert evidence.readings[0].profile.process_seconds == pytest.approx(2.0), (
        "the telemetry measurement must survive an unreadable log"
    )

    summary = tmp_path / "summary.md"
    status = main(["--log-directory", str(directory), "--summary", str(summary)])
    document = json.loads((directory / EVIDENCE_FILE_NAME).read_bytes())
    assert status == 0, "a read failure must never replace the gate's status"
    assert f"log unreadable: {PACKAGES}" in capsys.readouterr().err, (
        "the reporting command must emit the read diagnostic"
    )
    assert f"- log unreadable: {PACKAGES}" in summary.read_bytes().decode(), (
        "the run page must show the read failure, not only the job log"
    )
    assert document["unreadable_logs"] == [PACKAGES], (
        "the evidence file must carry the per-log read status"
    )
    assert document["telemetry"] == "read", "the evidence file must carry the read"


def test_an_unlistable_log_directory_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A directory that cannot be listed is not read as one holding no logs."""
    directory = log_directory(
        tmp_path, telemetry=[telemetry_line(PACKAGES, elapsed_ms=2000)]
    )
    original = Path.glob

    def glob(path: Path, pattern: str) -> cabc.Iterator[Path]:
        """Fail to list the log directory while preserving other listings."""
        if path == directory:
            message = "unlistable directory"
            raise PermissionError(message)
        return original(path, pattern)

    monkeypatch.setattr(Path, "glob", glob)
    evidence = collect_gate_evidence(directory)
    assert evidence.is_log_directory_listed is False, "the failure must be exposed"
    assert evidence.readings[0].profile.process_seconds == pytest.approx(2.0), (
        "the telemetry measurement must survive an unlistable directory"
    )

    status = main(["--log-directory", str(directory)])
    document = json.loads((directory / EVIDENCE_FILE_NAME).read_bytes())
    assert status == 0, "a listing failure must never replace the gate's status"
    assert "log directory unlistable" in capsys.readouterr().err, (
        "the reporting command must emit the listing diagnostic"
    )
    assert document["log_directory_listed"] is False, (
        "the evidence file must carry the listing failure"
    )


def test_a_log_that_cannot_be_examined_is_not_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listed log whose status cannot be read stays in the evidence."""
    directory = log_directory(
        tmp_path, telemetry=[telemetry_line(PACKAGES, elapsed_ms=2000)]
    )
    log = directory / f"{PACKAGES}.log"
    original = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> object:
        """Refuse to examine the scenario log."""
        if path == log:
            message = "not permitted"
            raise PermissionError(message)
        return original(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", stat)
    assert log in (retained_logs(directory) or {}).values(), (
        "a log that cannot be examined must be kept so its read is reported"
    )
