"""The inventory a run measured: its scenarios, its images and its collection pins.

A fingerprint answers "were these two runs comparable?" by naming the work a run
did and the instruments that did it. Three of those facts are inventories rather
than measurements. The scenarios are the work, in the order the scheduler
launched them; the images are what those scenarios pull; the collection pins are
the versions the lane requested. Installed collection versions are read from
the retained toolchain by :mod:`ci_run_records`. Each is discovered from the
artefact that owns it, so the reported inventory cannot drift from the gate it
describes.

The sources are the ones the rest of the lane already reads. The scenario list
comes from the scheduler's own bounded telemetry, filtered to this run's trace
and latest scheduler lifecycle;
the images come from :mod:`ci_scenario_images`, which the image-pull
measurement also reads; the pins come from the requirements file the gate
installs from.

Every reader returns ``None`` for missing evidence and never raises for it.
The reporting step runs on ``if: always()``, after a gate that may have failed;
a log directory with no telemetry is a fact about the run, and must not become
a failure of the report.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import pathlib
import typing as typ

from ci_evidence_reads import read_telemetry
from ci_molecule_telemetry import run_identity, run_records, scenario_name
from molecule_scenario_telemetry import Operation
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from molecule_telemetry_records import TelemetryRecord

__all__ = [
    "REQUIREMENTS_PATH",
    "SCENARIO_ROOT",
    "collection_pins",
    "scenario_images",
    "scenario_inventory",
]

# The tree the scenarios are discovered under, resolved from this module rather
# than from the working directory, matching the image-pull measurement's own
# default. The disposable profiling fixture lives under `tests/` and declares no
# platform image, so it is not part of this inventory.
SCENARIO_ROOT: typ.Final[pathlib.Path] = (
    pathlib.Path(__file__).resolve().parents[1] / "ansible"
)
# The pinned collections the gate installs. Read from the repository for the
# same reason as the scenario tree: the reporting step runs from wherever the
# workflow invoked Make.
REQUIREMENTS_PATH: typ.Final[pathlib.Path] = SCENARIO_ROOT / "requirements.yml"
# The scheduler's record of one scenario process, in the fixed operation
# vocabulary the telemetry module owns.
SCENARIO_OPERATION: typ.Final[str] = str(Operation.SCENARIO)


def _scheduled(record: TelemetryRecord) -> tuple[int, str] | None:
    """Return one record's scheduled ordinal and scenario, or ``None``.

    Returns
    -------
    tuple[int, str] | None
        The ordinal and identity when the record states both as a whole
        number and non-blank text, and ``None`` otherwise. ``bool`` is
        excluded deliberately: it is an ``int`` subclass, and ``true`` is not
        an ordinal.
    """
    ordinal = record.ordinal
    scenario = scenario_name(record)
    if isinstance(ordinal, bool) or not isinstance(ordinal, int):
        return None
    if scenario is None:
        return None
    return ordinal, scenario


def _this_runs_records(
    records: cabc.Iterable[TelemetryRecord | None], trace: str | None
) -> list[TelemetryRecord]:
    """Return the scenario records this run wrote, in the order the file holds.

    Every scenario record the scheduler writes carries the ordinal it admitted
    the scenario under, including the record it writes when a child cannot
    start, so a returned list is non-empty exactly when this run recorded a
    scenario. The caller reads an empty list as "this run recorded none".

    Returns
    -------
    list[TelemetryRecord]
        Scenario records from the latest matching scheduler lifecycle, or an
        empty list when the file holds none.
    """
    return [
        record
        for record in run_records(records, trace)
        if record.operation == SCENARIO_OPERATION
    ]


def _schedule(records: list[TelemetryRecord]) -> dict[int, str]:
    """Return the first scenario recorded for each scheduled ordinal.

    Returns
    -------
    dict[int, str]
        Ordinal to scenario identity. The first record for an ordinal wins: a
        retried scenario keeps its place in the inventory rather than adding a
        second entry or reordering the run.
    """
    scheduled: dict[int, str] = {}
    for record in records:
        entry = _scheduled(record)
        if entry is not None:
            scheduled.setdefault(*entry)
    return scheduled


def scenario_inventory(
    directory: pathlib.Path | None, run_suffix: str | None = None
) -> tuple[str, ...] | None:
    r"""Return the scenarios this run launched, in the order it scheduled them.

    Parameters
    ----------
    directory
        The run's log directory. Its name supplies the run identity when no
        suffix is provided.
    run_suffix
        The run suffix used by the scheduler, or ``None`` to infer it from
        the directory. An explicit empty suffix does not infer an identity.

    Returns
    -------
    tuple[str, ...] | None
        Scenario identities ordered by the scheduler's ordinal, or ``None``
        when the telemetry cannot be read or carries no record for this run.
        An empty tuple is not returned for either: both would let a comparison
        read a run that recorded no scenario as a run that scheduled none.

    Examples
    --------
    >>> import json, tempfile
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     run = pathlib.Path(directory) / "ci-7-1"
    ...     _ = run.mkdir()
    ...     records = [
    ...         {"event": "start", "operation": "scenario.process",
    ...          "ordinal": 1, "scenario": "second", "trace": "ci-7-1"},
    ...         {"event": "start", "operation": "scenario.process",
    ...          "ordinal": 0, "scenario": "first", "trace": "ci-7-1"},
    ...     ]
    ...     _ = (run / TELEMETRY_FILE_NAME).write_text(
    ...         "".join(json.dumps(record) + "\n" for record in records),
    ...         encoding="utf-8",
    ...     )
    ...     print(scenario_inventory(run))
    ('first', 'second')
    """
    if directory is None:
        return None
    trace = run_identity(directory, run_suffix)
    telemetry = read_telemetry(directory / TELEMETRY_FILE_NAME, trace)
    if not telemetry.is_usable:
        return None
    records = _this_runs_records(telemetry.records, trace)
    if not records:
        return None
    schedule = _schedule(records)
    return tuple(schedule[ordinal] for ordinal in sorted(schedule)) or None


def scenario_images(root: pathlib.Path | None = None) -> tuple[str, ...] | None:
    """Return the image references the scenario tree declares.

    Parameters
    ----------
    root
        The tree to search. Defaults to this repository's ``ansible`` tree,
        which is what the image-pull measurement reads.

    Returns
    -------
    tuple[str, ...] | None
        The distinct image references, sorted, or ``None`` when the tree
        cannot be read or the module that reads it is unavailable. A missing
        YAML parser is a fact about this interpreter, not about the tree, so
        it is reported as unmeasured rather than raised.

    Examples
    --------
    >>> scenario_images(pathlib.Path("/nonexistent/scenario-tree")) is None
    True
    """
    try:
        # Deferred deliberately: importing this module must not require the
        # YAML parser, because this module is read by the profile target as
        # well, and only the image inventory needs it. The fingerprint itself
        # runs on the lane's system `python3`, which is not guaranteed to carry
        # PyYAML. CI at `84a4ad46` shows that runner's interpreter had it, and
        # reported both scenario images; a later image without it reports this
        # inventory as unmeasured rather than failing the reporting step.
        import ci_scenario_images
    except ImportError:
        return None
    try:
        return ci_scenario_images.scenario_images(
            SCENARIO_ROOT if root is None else root
        )
    except ci_scenario_images.ScenarioImageError:
        return None


def _pins(text: str) -> dict[str, str]:
    """Return the name and pinned version of each entry in *text*.

    The requirements document is a short list of two-key mappings, so it is
    read line by line rather than through a parser this module would otherwise
    have to depend on: the two keys it needs are the only two it reads, and a
    line it does not recognize contributes nothing.

    Returns
    -------
    dict[str, str]
        Collection name to pinned version, for each complete entry.
    """
    pins: dict[str, str] = {}
    name: str | None = None
    for line in text.splitlines():
        key, separator, value = line.strip().lstrip("-").strip().partition(":")
        if not separator:
            continue
        key, value = key.strip(), value.strip().strip("'\"")
        if key == "name":
            name = value
        elif key == "version" and name is not None:
            pins[name] = value
            name = None
    return pins


def collection_pins() -> dict[str, str] | None:
    """Return the pinned version of every collection the gate installs.

    The pins are an inventory fact because the task-profiling callback is
    itself a collection plugin: two runs that resolved different collections
    measured with different instruments, and their timings are not comparable.

    Returns
    -------
    dict[str, str] | None
        Collection name to pinned version, or ``None`` when the requirements
        file cannot be read or decoded, or states no complete entry.
    """
    try:
        text = REQUIREMENTS_PATH.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    return _pins(text) or None
