"""Read the run's retained evidence files, and say what each read established.

An empty result is ambiguous. A run killed before the scheduler wrote anything
leaves no telemetry file, and that is a fact about the run: the legacy log
fallback still applies. A file that exists but cannot be read, cannot be
decoded, or is corrupt without carrying this run's trace is different -- it
cannot say which run the retained logs belong to, so no log may be published as
this run's evidence. Callers need that difference to report why evidence is
missing, so the read returns a typed status beside decoded records rather than
collapsing every failure into "nothing". The retained logs get the same
treatment: a directory that cannot be listed and a log that cannot be read are
reported as such, not read as an empty directory or an empty log.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import dataclasses
import enum
import stat
import typing as typ

from ci_molecule_telemetry import run_records, scenario_targets
from molecule_telemetry_records import TelemetryRecord, parse_telemetry_line

if typ.TYPE_CHECKING:
    import pathlib

__all__ = [
    "TelemetryRead",
    "TelemetryStatus",
    "log_text",
    "read_telemetry",
    "retained_logs",
    "target_name",
]


class TelemetryStatus(enum.StrEnum):
    """What one read of the run's telemetry file established.

    Only ``READ`` and ``ABSENT`` supply evidence; the other two mean the file
    exists but cannot establish which run the retained logs belong to.
    """

    READ = "read"
    ABSENT = "absent"
    UNREADABLE = "unreadable"
    UNPROVEN = "unproven"


@dataclasses.dataclass(frozen=True, slots=True)
class TelemetryRead:
    """One read of the run's telemetry file.

    Attributes
    ----------
    status
        What the read established.
    records
        Typed scheduler records when the file is usable, and empty otherwise.
    """

    status: TelemetryStatus
    records: tuple[TelemetryRecord | None, ...]

    @property
    def is_usable(self) -> bool:
        """Whether the read supplies evidence, even if that evidence is empty."""
        return self.status in {TelemetryStatus.READ, TelemetryStatus.ABSENT}


def _establishes_run(
    records: tuple[TelemetryRecord | None, ...], trace: str | None
) -> bool:
    """Return whether decoded records establish the requested run.

    Returns
    -------
    bool
        ``True`` when records carry the requested run's latest lifecycle.
    """
    return scenario_targets(records, trace) is not None and bool(
        run_records(records, trace)
    )


def _classify_telemetry_lines(lines: list[str], trace: str | None) -> TelemetryRead:
    """Classify decoded records without losing an established run to a torn write.

    Returns
    -------
    TelemetryRead
        ``UNPROVEN`` for malformed records without an established run;
        otherwise, ``READ`` with the decoded records.
    """
    records = tuple(parse_telemetry_line(line) for line in lines)
    is_malformed = any(
        record is None or record.event is None or record.operation is None
        for record in records
    )
    if is_malformed and not _establishes_run(records, trace):
        return TelemetryRead(TelemetryStatus.UNPROVEN, ())
    return TelemetryRead(TelemetryStatus.READ, records)


def read_telemetry(telemetry: pathlib.Path, trace: str | None) -> TelemetryRead:
    r"""Read the run's telemetry file and classify what it can establish.

    Parameters
    ----------
    telemetry
        The telemetry file in the run's log directory.
    trace
        This run's identity, as
        :func:`~ci_molecule_telemetry.run_identity` resolved it.

    Returns
    -------
    TelemetryRead
        ``ABSENT`` for a missing file, ``UNREADABLE`` for one that cannot be
        read or decoded, ``UNPROVEN`` for one that holds a line that is not a
        scheduler record and no traced record of the requested run, and
        ``READ`` otherwise. A trace belonging only to another run does not
        count. A malformed line beside this run's traced records is an
        interrupted final write, and it does not discard them. Decoded records
        leave this adapter as typed values, not JSON dictionaries.

    Examples
    --------
    >>> import pathlib, tempfile
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     path = pathlib.Path(directory) / "telemetry.jsonl"
    ...     print(read_telemetry(path, "ci-1-1").status)
    ...     _ = path.write_text("{broken\n", encoding="utf-8")
    ...     print(read_telemetry(path, "ci-1-1").status)
    absent
    unproven
    """
    try:
        lines = telemetry.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return TelemetryRead(TelemetryStatus.ABSENT, ())
    except (OSError, UnicodeError):
        return TelemetryRead(TelemetryStatus.UNREADABLE, ())
    return _classify_telemetry_lines(lines, trace)


def target_name(log: pathlib.Path) -> str:
    """Return the scheduled target one retained log was written under.

    A filename is bytes on disk, and one that is not valid UTF-8 reaches the
    reader as lone surrogates. Those cannot be encoded back, so they would
    travel into the step summary -- which is written as strict UTF-8 -- and
    fail there, turning a strange filename into a reporting failure that
    replaces the gate's own status in exactly the way this module exists to
    prevent. Undecodable bytes are therefore replaced here, at the one point
    where the filesystem's own naming is turned into text.

    Parameters
    ----------
    log
        One retained scenario log.

    Returns
    -------
    str
        The log's stem with any undecodable bytes replaced.

    Examples
    --------
    >>> import pathlib
    >>> target_name(pathlib.Path("molecule-scenario-demo-rocky10.log"))
    'molecule-scenario-demo-rocky10'
    """
    return log.stem.encode("utf-8", "replace").decode("utf-8", "replace")


def retained_logs(log_directory: pathlib.Path) -> dict[str, pathlib.Path] | None:
    """Map each retained log in the run's log directory to its scheduled target.

    Parameters
    ----------
    log_directory
        The run's log directory.

    Returns
    -------
    dict[str, pathlib.Path] | None
        The logs by target, empty for a directory that does not exist, or
        ``None`` when the directory exists but cannot be listed. A log that
        cannot be examined is kept, so reading it reports the failure instead
        of the log silently vanishing.

    Examples
    --------
    >>> import pathlib, tempfile
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     _ = (pathlib.Path(directory) / "demo.log").write_text("", encoding="utf-8")
    ...     print(sorted(retained_logs(pathlib.Path(directory))))
    ['demo']
    """
    try:
        return {
            target_name(path): path
            for path in log_directory.glob("*.log")
            if _may_be_log(path)
        }
    except OSError:
        return None


def _may_be_log(path: pathlib.Path) -> bool:
    """Return whether a listed entry is a log, or might be one.

    ``Path.is_file`` answers ``False`` for any ``OSError``, which would drop a
    log this process cannot examine as though it had never been written.

    Returns
    -------
    bool
        ``True`` for a regular file or an entry whose status cannot be read,
        ``False`` for anything else, including an entry removed since listing.
    """
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except FileNotFoundError:
        return False
    except OSError:
        return True


def log_text(log: pathlib.Path | None) -> str | None:
    """Return one retained log's text.

    Parameters
    ----------
    log
        The scenario's retained log, or ``None`` when it left none.

    Returns
    -------
    str | None
        The text, empty when the scenario left no log, or ``None`` when the
        log exists but cannot be read.

    Examples
    --------
    >>> log_text(None)
    ''
    """
    if log is None:
        return ""
    try:
        return log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
