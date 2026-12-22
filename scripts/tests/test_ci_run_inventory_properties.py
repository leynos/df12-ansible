"""What the run inventory must read from any mix of runs and retries.

``test_ci_run_inventory`` pins hand-built files. This module draws files that
interleave two runs, restart one of them, repeat and reorder ordinals, and mix
in records the inventory must ignore, then compares the inventory with an
independent model of the same rule: take this run's latest lifecycle, keep the
first valid record for each ordinal, and list the scenarios in ordinal order.
"""

from __future__ import annotations

import json
import pathlib
import tempfile
import typing as typ

from ci_run_inventory import scenario_inventory
from hypothesis import given, settings
from hypothesis import strategies as st
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME

RUN = "ours"
SCENARIOS: typ.Final[tuple[str, ...]] = ("alpha", "beta", "gamma")

# One generated record: its kind, its run, its ordinal, and its scenario. Most
# records are valid records of this run over few ordinals, so retries that
# collide on an ordinal are common; the rest are what the inventory must
# ignore: another run, a restart, noise, a rejected ordinal or a bad identity.
type Record = tuple[str, str, object, str]
VALID_RECORDS = st.tuples(
    st.sampled_from(["start", "finish"]),
    st.just(RUN),
    st.integers(min_value=0, max_value=2),
    st.sampled_from(SCENARIOS),
)
OTHER_RECORDS = st.tuples(
    st.sampled_from(["run-start", "start", "finish", "noise"]),
    st.sampled_from([RUN, "other"]),
    st.sampled_from([0, 1, None, True, "1"]),
    st.sampled_from([*SCENARIOS, "bad/name"]),
)
RECORDS = st.one_of(VALID_RECORDS, VALID_RECORDS, OTHER_RECORDS)


def _encode(record: Record) -> str:
    """Serialize one generated record as the scheduler would write it."""
    kind, trace, ordinal, scenario = record
    if kind == "run-start":
        return json.dumps({
            "event": "start",
            "operation": "scheduler.run",
            "trace": trace,
        })
    return json.dumps({
        "event": kind,
        "operation": "scenario.process",
        "ordinal": ordinal,
        "scenario": scenario,
        "trace": trace,
    })


def _latest_lifecycle(records: list[Record]) -> list[Record]:
    """Return this run's records after its latest run start, if it has one."""
    ours = [record for record in records if record[1] == RUN]
    starts = [index for index, record in enumerate(ours) if record[0] == "run-start"]
    return ours[starts[-1] + 1 :] if starts else ours


def _is_scheduled(record: Record) -> bool:
    """Return whether *record* names a whole-number ordinal and a valid scenario."""
    kind, _trace, ordinal, scenario = record
    is_lifecycle_record = kind in {"start", "finish"}
    return is_lifecycle_record and type(ordinal) is int and scenario in SCENARIOS


def _model(records: list[Record]) -> tuple[str, ...] | None:
    """Return the inventory the rule describes, computed independently."""
    first: dict[int, str] = {}
    for _kind, _trace, ordinal, scenario in filter(
        _is_scheduled, _latest_lifecycle(records)
    ):
        first.setdefault(typ.cast("int", ordinal), scenario)
    return tuple(first[ordinal] for ordinal in sorted(first)) or None


@given(st.lists(RECORDS, max_size=30))
# No deadline: each example does file work, so its time tracks machine load.
@settings(max_examples=150, deadline=None)
def test_the_inventory_matches_an_independent_model(records: list[Record]) -> None:
    """Interleaved runs, restarts and retries must not change the schedule read.

    A retried scenario keeps the place it was first scheduled in, a restarted
    run discards its earlier lifecycle, and another run's records are never
    read, whatever order the file holds them in.
    """
    with tempfile.TemporaryDirectory() as directory:
        run = pathlib.Path(directory) / RUN
        run.mkdir()
        lines = [json.dumps({"trace": RUN}), *map(_encode, records)]
        (run / TELEMETRY_FILE_NAME).write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

        read = scenario_inventory(run, RUN)

    assert read == _model(records), (
        "the inventory must keep the first valid record per ordinal of this "
        "run's latest lifecycle, in ordinal order"
    )
