"""Verify pressure telemetry from the disposable admission role's user journal.

Run with the installed buildlimits interpreter and the builder's runtime
environment. This proves request retention and reclamation; it does not claim
real accept exhaustion or drain-fault recovery in the high-limit fixture.
"""

from __future__ import annotations

import argparse
import json
import typing as typ

from buildlimits import metrics_query, metrics_report, status_client
from buildlimits.metrics import MAX_COUNTER

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import subprocess

RECORD_CAP = 10_000


def _require(*, condition: bool, message: str) -> None:
    """Fail acceptance explicitly instead of treating missing telemetry as empty.

    Raises
    ------
    RuntimeError
        When required acceptance evidence is missing or invalid.
    """
    if not condition:
        raise RuntimeError(message)


def _mapping(value: object) -> dict[str, object]:
    """Require the installed consumer's report section to be a mapping.

    Returns
    -------
    dict[str, object]
        The validated report mapping.
    """
    _require(
        condition=isinstance(value, dict), message="missing pressure report mapping"
    )
    return typ.cast("dict[str, object]", value)


class JournalCapture:
    """Capture bounded raw fields while retaining the public query's validation.

    Attributes
    ----------
    records : list[dict[str, object]]
        Raw records from one capped, byte-bounded, deadline-bounded query.
    """

    def __init__(self) -> None:
        """Begin without journal observations."""
        self.records: list[dict[str, object]] = []

    def run(self, argv: cabc.Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Run the unchanged installed transport and retain only JSON objects.

        Parameters
        ----------
        argv : Sequence[str]
            Fixed command produced by the public metrics query.

        Returns
        -------
        subprocess.CompletedProcess[str]
            Original result for normal error, raw-cap and trust validation.
        """
        result = metrics_query.journal_runner(argv)
        self.records = [
            value
            for line in result.stdout.splitlines()
            if line.strip() and isinstance(value := json.loads(line), dict)
        ]
        return result


def _trusted(records: cabc.Sequence[dict[str, object]]) -> list[dict[str, object]]:
    """Keep the fixed unit and source without weakening consumer trust.

    Returns
    -------
    list[dict[str, object]]
        Raw records with the exact fixed schema, source and user unit.
    """
    return [
        record
        for record in records
        if record.get("BUILD_LIMITS_SCHEMA") == "1"
        and record.get("BUILD_LIMITS_SOURCE") == "supervisor"
        and record.get("_SYSTEMD_USER_UNIT") == metrics_query.SUPERVISOR_UNIT
    ]


def _pressure_record(record: dict[str, object]) -> bool:
    """Recognize a known-budget retained-request observation without coercion.

    Returns
    -------
    bool
        Whether present retained descriptors fit a known effective budget.
    """
    retained = record.get("BUILD_LIMITS_FD_RETAINED")
    budget = record.get("BUILD_LIMITS_FD_BUDGET")
    return (
        record.get("BUILD_LIMITS_FD_BUDGET_KNOWN") == "1"
        and isinstance(retained, str)
        and retained.isdecimal()
        and isinstance(budget, str)
        and budget.isdecimal()
        and 0 < int(retained) <= int(budget)
    )


def _bounded_high_water(record: dict[str, object]) -> bool:
    """Keep the lifetime maximum distinct from a later reconfigured budget.

    Returns
    -------
    bool
        Whether the lifetime maximum includes retained descriptors and is capped.
    """
    high_water = record.get("BUILD_LIMITS_FD_HIGH_WATER")
    retained = record.get("BUILD_LIMITS_FD_RETAINED")
    if not isinstance(high_water, str) or not isinstance(retained, str):
        return False
    if not high_water.isdecimal() or not retained.isdecimal():
        return False
    return int(retained) <= int(high_water) <= MAX_COUNTER


def verify(*, stopped: bool) -> dict[str, object]:
    """Verify trusted raw pressure records and the installed consumer report.

    Parameters
    ----------
    stopped : bool
        Require the final native shutdown snapshot after the fixture is stopped.

    Returns
    -------
    dict[str, object]
        Small receipt containing counts and bounded lifetime observations only.

    Notes
    -----
    Missing trusted telemetry, pressure evidence or reclamation propagates a
    RuntimeError from the mandatory acceptance checks.
    """
    capture = JournalCapture()
    window = metrics_query.query(
        since="1h", max_records=RECORD_CAP, source="supervisor", runner=capture.run
    )
    _require(
        condition=not window.truncated,
        message="pressure journal query reached its raw record cap",
    )
    raw = _trusted(capture.records)
    _require(
        condition=bool(raw),
        message="no trusted native supervisor records in the user journal",
    )
    pressure_records = [record for record in raw if _pressure_record(record)]
    _require(
        condition=bool(pressure_records),
        message="missing retained-descriptor pressure record",
    )
    _require(
        condition=all(_bounded_high_water(record) for record in pressure_records),
        message="invalid descriptor lifetime high-water",
    )
    latest, descriptor_maximum, queue_maximum = _report_evidence(
        metrics_report.report(window)
    )
    if stopped:
        _verify_stopped(raw, latest)
    else:
        status = status_client.query()
        _require(
            condition=status.get("held") == 0,
            message="the live supervisor still holds tokens",
        )
        _require(
            condition=_mapping(status.get("descriptors")).get("retained") == 0,
            message="the live supervisor still retains request descriptors",
        )
    return {
        "trusted_records": len(raw),
        "truncated": window.truncated,
        "descriptor_lifetime_high_water": descriptor_maximum,
        "queue_lifetime_high_water": queue_maximum,
        "stopped": stopped,
    }


def _report_evidence(
    summary: dict[str, object],
) -> tuple[dict[str, object], int, int]:
    """Require the consumer's cached state and positive lifetime maxima.

    Returns
    -------
    tuple[dict[str, object], int, int]
        Latest descriptor state, descriptor high-water and queue high-water.
    """
    pressure = _mapping(summary.get("pressure"))
    descriptors = _mapping(pressure.get("descriptors"))
    latest = _mapping(descriptors.get("latest_observed"))
    queue = _mapping(pressure.get("queue"))
    descriptor_maximum = descriptors.get("maximum_observed_lifetime_high_water")
    queue_maximum = queue.get("maximum_observed_lifetime_high_water")
    _require(
        condition=isinstance(descriptor_maximum, int) and descriptor_maximum > 0,
        message="missing descriptor lifetime high-water",
    )
    _require(
        condition=isinstance(queue_maximum, int) and queue_maximum > 0,
        message="missing queue lifetime high-water",
    )
    _require(
        condition=latest.get("budget_known") is True,
        message="latest descriptor baseline is unavailable",
    )
    return latest, typ.cast("int", descriptor_maximum), typ.cast("int", queue_maximum)


def _verify_stopped(
    records: cabc.Sequence[dict[str, object]], latest: dict[str, object]
) -> None:
    """Require actual post-reclamation evidence rather than a fabricated zero."""
    stops = [
        (index, record)
        for index, record in enumerate(records)
        if record.get("BUILD_LIMITS_EVENT") == "supervisor_stopped"
    ]
    _require(condition=bool(stops), message="missing native supervisor-stopped record")
    index, final = stops[-1]
    _require(
        condition=final.get("BUILD_LIMITS_OUTCOME") == "completed",
        message="fixture supervisor did not stop cleanly",
    )
    _require(
        condition=final.get("BUILD_LIMITS_HELD") == "0",
        message="shutdown journal snapshot still holds tokens",
    )
    # The installed package publishes supervisor-wide descriptors on periodic
    # `gauges` records and forces one final record immediately before the
    # terminal event, which therefore carries no descriptor snapshot of its
    # own. Requiring the adjacent record proves the exit observed final
    # reclamation rather than merely exiting before the counters were read.
    _require(
        condition=index > 0,
        message="missing shutdown gauge record before the terminal event",
    )
    snapshot = records[index - 1]
    _require(
        condition=snapshot.get("BUILD_LIMITS_EVENT") == "gauges",
        message=(
            "shutdown gauge record does not immediately precede the terminal "
            f"event: snapshot={snapshot}; final={final}"
        ),
    )
    _require(
        condition=snapshot.get("BUILD_LIMITS_FD_RETAINED") == "0",
        message=(
            f"shutdown gauge record retains request descriptors: snapshot={snapshot}"
        ),
    )
    _require(
        condition=snapshot.get("BUILD_LIMITS_FD_BUDGET_KNOWN") == "1",
        message="shutdown gauge record lacks a known descriptor baseline",
    )
    _require(
        condition=latest.get("retained") == 0,
        message="consumer lacks the final zero-retention snapshot",
    )


def main() -> None:
    """Run acceptance against the disposable builder's installed package.

    Examples
    --------
    ``python pressure_journal.py active`` verifies pressure and live reclamation;
    ``python pressure_journal.py stopped`` requires the final native snapshot.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("active", "stopped"))
    args = parser.parse_args()
    print(json.dumps(verify(stopped=args.phase == "stopped"), sort_keys=True))


if __name__ == "__main__":
    main()
