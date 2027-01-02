"""Any short sequence of runs leaves the OOM ranking consistent.

Each run sets or unsets the two scores and activates or defers. A small model of
the drop-ins, of what the user manager last loaded and of the running processes
is compared with the controlled host after every run.
"""

from __future__ import annotations

import typing as typ

from hypothesis import example, given, settings
from hypothesis import strategies as st
from test_buildlimits_oom_ranking import INHERITED, SCCACHE, SUPERVISOR, _Host

if typ.TYPE_CHECKING:
    import pytest

SERVICES = (SUPERVISOR, SCCACHE)


class _Run(typ.NamedTuple):
    """The settings of one converge."""

    supervisor: int | None
    sccache: int | None
    activate: bool


class _Model:
    """What the drop-ins, the manager and the processes should hold."""

    def __init__(self) -> None:
        """Start as a host the role has never ranked."""
        self.disk: dict[str, int] = {}
        self.loaded: dict[str, int] = {}
        self.live = dict.fromkeys(SERVICES, INHERITED)

    def apply(self, run: _Run) -> bool:
        """Apply one run and report whether it should reload the manager."""
        before = self.disk
        scores = zip(SERVICES, (run.supervisor, run.sccache), strict=True)
        self.disk = {unit: score for unit, score in scores if score is not None}
        if not run.activate:
            return False
        reload = self.disk != before or self.disk != self.loaded
        if reload:
            self.loaded = dict(self.disk)
        self.live |= {unit: str(score) for unit, score in self.disk.items()}
        return reload


def _drop_ins(host: _Host) -> dict[str, str]:
    """Return the content of each managed drop-in."""
    return {
        unit: host.drop_in(unit).read_text()
        for unit in SERVICES
        if host.drop_in(unit).exists()
    }


def _check(host: _Host, model: _Model, run: _Run) -> None:
    """Converge once and compare the host with the model."""
    host.trace.unlink(missing_ok=True)
    reload = model.apply(run)

    assert host.converge(
        admission_supervisor_oom_score_adjust=run.supervisor,
        admission_sccache_oom_score_adjust=run.sccache,
        admission_activate=run.activate,
    ), f"{run} must succeed"

    written = _drop_ins(host)
    assert written.keys() == model.disk.keys(), f"drop-ins after {run}"
    for unit, score in model.disk.items():
        assert f"OOMScoreAdjust={score}\n" in written[unit], f"{unit} after {run}"
    calls = host.calls().splitlines()
    assert ("--user daemon-reload" in calls) is reload, f"reload after {run}"
    assert all(
        call == "--user daemon-reload" or call.startswith("--user show ")
        for call in calls
    ), f"nothing may be started, stopped or restarted: {calls}"
    assert {unit: host.score(unit) for unit in SERVICES} == model.live, (
        f"live scores after {run}"
    )


_SCORES = st.sampled_from([None, 0, 100, 799])
_RUNS = st.builds(_Run, _SCORES, _SCORES, st.booleans())


@settings(max_examples=5, deadline=None)
@given(runs=st.lists(_RUNS, min_size=1, max_size=3))
@example(runs=[_Run(100, None, activate=False), _Run(100, None, activate=True)])
@example(
    runs=[
        _Run(100, 150, activate=True),
        _Run(None, None, activate=False),
        _Run(None, None, activate=True),
    ]
)
@example(
    runs=[
        _Run(100, None, activate=True),
        _Run(150, None, activate=True),
        _Run(150, None, activate=True),
    ]
)
def test_any_sequence_of_runs_stays_consistent(
    tmp_path_factory: pytest.TempPathFactory, runs: list[_Run]
) -> None:
    """Drop-ins, reloads and live scores follow the model; nothing restarts."""
    host = _Host(tmp_path_factory.mktemp("sequence"), stale="tracked")
    model = _Model()

    for run in runs:
        _check(host, model, run)
