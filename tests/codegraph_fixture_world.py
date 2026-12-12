"""A scripted world for the CodeGraph fixture's observation tests.

Each reading a verifier makes (systemd, start events, procfs) is a script, so a
transition happens at a chosen reading rather than by luck. The scripts plug in
at the ``Readers`` seam and the ``Timing`` seam; nothing patches module
internals.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import sys
import types
import typing as typ

from codegraph_fixture_modules import SCENARIO_FILES

ENGINE_PID = 4242
OTHER_PID = 5151
START_TICKS = 9001
CONTROL_GROUP = "/system.slice/codegraph-engine.service"
CODEGRAPH_UID = "991"
INVOCATION = "0123456789abcdef0123456789abcdef"


class Script:
    """Answer successive readings from a list, repeating the last one."""

    def __init__(self, *readings: object) -> None:
        """Store the readings in order."""
        self._readings = list(readings)
        self.calls = 0

    def __call__(self, *_args: object, **_kwargs: object) -> typ.Any:  # ruff: ignore[any-type] - a script returns whatever reading the test scripted.
        """Return the next reading, raising it when it is an exception.

        Returns
        -------
        object
            The scripted reading.
        """
        index = min(self.calls, len(self._readings) - 1)
        self.calls += 1
        reading = self._readings[index]
        if isinstance(reading, BaseException):
            raise reading
        return reading


def load_scenario_module(name: str) -> types.ModuleType:
    """Import one scenario module with its siblings importable.

    Unlike ``codegraph_fixture_modules.load_fixture_module``, which executes a
    private ``<name>_under_test`` copy, this imports the module under its own
    name. The observation and liveness modules import one another, so a test
    must see the same ``Timing``, exception and record classes that the module
    under test uses.

    Returns
    -------
    types.ModuleType
        The imported module.
    """
    if str(SCENARIO_FILES) not in sys.path:
        sys.path.insert(0, str(SCENARIO_FILES))
    return importlib.import_module(name)


def fake_timing() -> types.SimpleNamespace:
    """Build a clock that only advances when something pauses or spends time.

    Returns
    -------
    types.SimpleNamespace
        ``timing`` (a real ``Timing``), and ``clock`` (a mutable ``now`` cell).
    """
    timing_module = load_scenario_module("codegraph_fixture_timing")
    clock = {"now": 0.0}

    def pause(seconds: float) -> None:
        """Advance the fake clock."""
        clock["now"] += seconds

    timing = timing_module.Timing(now=lambda: clock["now"], pause=pause)
    return types.SimpleNamespace(timing=timing, clock=clock)


def unit_state(
    pid: int | None = ENGINE_PID, control_group: str = CONTROL_GROUP
) -> object:
    """Build the unit state an active engine reports.

    Returns
    -------
    object
        A ``UnitState``.
    """
    return load_scenario_module("codegraph_fixture_queries").UnitState(
        pid, control_group
    )


def healthy_readers(**overrides: object) -> object:
    """Build readers that all describe one healthy engine.

    Parameters
    ----------
    **overrides
        Replacement readers by field name (``unit``, ``has_start_event``,
        ``start_ticks``, ``engine_pids``, ``cgroup``, ``uids``).

    Returns
    -------
    object
        A ``Readers``.
    """
    queries = load_scenario_module("codegraph_fixture_queries")
    healthy = queries.Readers(
        unit=Script(unit_state()),
        has_start_event=lambda _pid: True,
        start_ticks=Script(START_TICKS),
        engine_pids=Script({ENGINE_PID}),
        cgroup=Script(CONTROL_GROUP),
        uids=Script(frozenset({CODEGRAPH_UID})),
    )
    return dataclasses.replace(healthy, **overrides)


START_MESSAGE_ID = "7d4958e842da4a758f6c1cdc7b36dcc5"
LIVENESS_UNIT = "codegraph-engine-liveness.service"


def start_record(invocation: str | None, job: int = 1) -> str:
    """Render PID 1's "Starting" record for one start of the liveness unit.

    Returns
    -------
    str
        A JSON journal line; with no *invocation* it names none.
    """
    record = {
        "_PID": "1",
        "MESSAGE_ID": START_MESSAGE_ID,
        "UNIT": LIVENESS_UNIT,
        "JOB_TYPE": "start",
        "JOB_ID": str(job),
        "MESSAGE": f"Starting {LIVENESS_UNIT}...",
    }
    if invocation is not None:
        record["INVOCATION_ID"] = invocation
    return json.dumps(record)


def timer_show(**overrides: str) -> str:
    """Render ``systemctl show`` for a liveness timer that never fired.

    Returns
    -------
    str
        ``KEY=VALUE`` lines; *overrides* replace individual properties.
    """
    properties = {
        "ActiveState": "inactive",
        "LastTriggerUSec": "",
        "LastTriggerUSecMonotonic": "0",
        "NextElapseUSecRealtime": "",
        "NextElapseUSecMonotonic": "0",
        **overrides,
    }
    return "\n".join(f"{key}={value}" for key, value in properties.items())


def ownership(
    history: list[tuple[str, int]] | None,
    starts: list[str] | None = None,
    timer: str | None = None,
) -> object:
    """Build the reader's ownership evidence from scripted answers.

    By default the start records are exactly one per history entry and the
    timer never fired, so a test varies only what it is about.

    Returns
    -------
    object
        An ``Ownership`` whose three sources return the scripted text.
    """
    module = load_scenario_module("codegraph_fixture_history")
    if starts is None:
        starts = [start_record(invocation) for invocation, _pid in history or []]
    shown = timer_show() if timer is None else timer
    return module.Ownership(
        history=lambda: history,
        start_records=lambda _timeout: "\n".join(starts),
        timer_state=lambda _timeout: shown,
    )
