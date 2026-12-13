"""One sampler run: ingest the journal, read systemd, publish the metrics.

The order protects the counters. State is saved *before* the textfile is
published, so a crash between the two re-publishes the same totals; the other
order could publish totals whose journal entries would then be counted again.
"""

from __future__ import annotations

import typing as typ

from codegraph_telemetry import schema

from . import (
    exposition,
    journal_reader,
    launcher_metrics,
    lifecycle,
    lifecycle_metrics,
    report,
    resource_metrics,
    resources,
    state,
)
from .unit_properties import Runner, read_lifecycle

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib


class Options(typ.NamedTuple):
    """The command line's targets."""

    engine_unit: str
    liveness_unit: str
    state_path: pathlib.Path
    textfile: pathlib.Path
    owner_uid: str | None = None
    engine_user: str | None = None
    lody_mount_point: str | None = None


class Host(typ.NamedTuple):
    """Every effect a run has besides its two output files."""

    runner: Runner
    opener: journal_reader.Opener
    wall: cabc.Callable[[], float]
    monotonic: cabc.Callable[[], float]
    paths: resources.Paths = resources.Paths()
    uid_lookup: cabc.Callable[[str], int | None] = resources.lookup_uid


def ingest(
    current: state.State, batch: journal_reader.Batch, trust: lifecycle.Trust
) -> None:
    """Apply a batch's entries, count what was rejected and advance the cursor."""
    for entry in batch.entries:
        rejection = lifecycle.apply_entry(current, entry, trust)
        if rejection is not None:
            current.increment("rejected", rejection)
    if batch.malformed:
        current.increment("rejected", lifecycle.REJECTED_INVALID, batch.malformed)
    if batch.cursor is not None:
        current.cursor = batch.cursor


def _sections(options: Options, readings: resources.Readings) -> dict[str, bool]:
    """Say which configured measurements were made in full.

    Returns
    -------
    dict[str, bool]
        Section name to whether it was measured; a section that is not
        configured is not listed, so it cannot make a run incomplete.
    """
    sections = {report.SECTION_CGROUP: readings.memory is not None}
    if options.engine_user is not None:
        # A partial scan is a lower bound, which is not a full measurement.
        sections[report.SECTION_INOTIFY] = (
            readings.inotify is not None and readings.inotify.is_complete
        )
    if options.lody_mount_point is not None:
        sections[report.SECTION_STORAGE] = readings.is_lody_mounted is not None
    return sections


def collect(options: Options, host: Host) -> tuple[state.State, str]:
    """Measure everything once.

    Returns
    -------
    tuple[state.State, str]
        The updated state to persist and the exposition document to publish.
    """
    started = host.monotonic()
    loaded = state.load(options.state_path)
    current = loaded.state
    batch = journal_reader.read_batch(
        current.cursor,
        options.engine_unit,
        lifecycle.SYSTEMD_MESSAGE_IDS,
        host.opener,
    )
    if batch.is_available:
        ingest(
            current,
            batch,
            lifecycle.Trust(
                options.engine_unit, options.liveness_unit, options.owner_uid
            ),
        )
    unit = read_lifecycle(options.engine_unit, host.runner)
    readings = resources.measure(
        resources.Targets(options.engine_user, options.lody_mount_point),
        unit,
        host.paths,
        (host.monotonic, host.uid_lookup),
    )
    facts = report.RunFacts(
        now=host.wall(),
        duration_seconds=host.monotonic() - started,
        sections={
            report.SECTION_SYSTEMD: unit is not None,
            report.SECTION_JOURNAL: batch.is_available,
            **_sections(options, readings),
        },
        has_backlog=batch.has_backlog,
        is_state_reset=loaded.is_reset,
    )
    document = exposition.render([
        *lifecycle_metrics.counters(current),
        *launcher_metrics.counters(current),
        *lifecycle_metrics.gauges(current, unit, (facts.now, host.monotonic())),
        *launcher_metrics.gauges(current),
        *resource_metrics.families(readings),
        *report.families(current, facts, schema.SCHEMA_VERSION),
    ])
    return current, document


def run(options: Options, host: Host) -> None:
    """Measure, persist the state, then publish the textfile."""
    current, document = collect(options, host)
    state.save(options.state_path, current)
    exposition.publish(options.textfile, document)
