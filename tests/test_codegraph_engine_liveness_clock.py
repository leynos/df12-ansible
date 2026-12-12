"""How the restart budget behaves when the wall clock steps.

The restart history is kept in wall-clock time so it survives reboots, which
means a clock step can leave recorded restarts in the future or age them early.
:func:`codegraph_liveness.policy.recent_restarts` counts a future restart as
made now, and the decision saves it that way, so a backward step never grants
extra restarts. These tests pin that policy and its documented limits: a failed
rewrite keeps the budget spent, and further steps move the window.

Run with::

    make test
"""

from __future__ import annotations

import typing as typ

import pytest
from codegraph_liveness_support import FakeHost, engine_state, liveness_module, settings

if typ.TYPE_CHECKING:
    import pathlib

budget = liveness_module("budget")
check = liveness_module("check")
exchange = liveness_module("exchange")
policy = liveness_module("policy")

TIMEOUT = exchange.INITIALIZE_TIMEOUT
NOW = 1_000_000.0
WINDOW = 3600.0
STEPPED = [NOW + 7200.0, NOW + 7800.0, NOW + 8400.0]
SUPPRESSED = check.OutcomeKind.RESTART_SUPPRESSED
RESTARTED = check.OutcomeKind.RESTARTED
SUPPRESSED_UNWRITABLE = check.Outcome(
    SUPPRESSED,
    failure=TIMEOUT,
    attempts=3,
    restarts_in_window=3,
    is_history_written=False,
)


class _UnwritableHistory(budget.FileHistory):
    """A file history whose writes always fail, as on a full or read-only disk."""

    def save(self, history: list[float]) -> bool:
        """Fail to write.

        Returns
        -------
        bool
            Always ``False``.
        """
        del history
        return False


class _Outcome(typ.Protocol):
    """The part of a check's ``Outcome`` these tests read."""

    kind: object


def _check_at(store: object, wall: float) -> _Outcome:
    """Run one check of an unresponsive engine over ``store`` at ``wall``.

    Returns
    -------
    _Outcome
        The check's ``Outcome``.
    """
    host = FakeHost(states=[engine_state()], probes=[TIMEOUT])
    clocks = check.Clocks(lambda: 10_000.0, lambda: wall, host.sleeps.append)
    boundaries = check.Boundaries(host, clocks, host.probe, store)
    return check.run(settings(), boundaries)


@pytest.mark.parametrize(
    "future",
    [[NOW + 600.0] * 3, STEPPED, [1e300] * 3],
    ids=["step-within-window", "step-beyond-window", "corrupt"],
)
def test_future_restarts_count_as_made_now(future: list[float]) -> None:
    """A backward clock step never grants restarts, and the stamps are rewritten."""
    host = FakeHost(
        states=[engine_state()],
        probes=[TIMEOUT],
        history=policy.HistoryRead(future, None),
    )

    assert check.run(settings(), host.boundaries()).kind == SUPPRESSED, (
        "three future restarts must spend the budget"
    )
    assert host.restarts == 0, "a spent budget must not restart the engine"
    assert host.saved == [NOW] * 3, (
        "future restarts must be saved as made now, starting their window"
    )


def test_a_backward_clock_step_holds_the_budget_for_one_window(
    tmp_path: pathlib.Path,
) -> None:
    """After a large step back, later checks wait one window, then restart."""
    store = budget.FileHistory(tmp_path / "restarts.json")
    assert store.save(STEPPED), "the stepped history must be written"

    assert _check_at(store, NOW).kind == SUPPRESSED, (
        "genuine restarts left ahead by the step must still count"
    )
    assert store.load() == policy.HistoryRead([NOW] * 3, None), (
        "the stepped restarts must be saved as made at the first check"
    )
    assert _check_at(store, NOW + WINDOW - 1).kind == SUPPRESSED, (
        "the budget must stay spent within the window"
    )
    assert _check_at(store, NOW + WINDOW).kind == RESTARTED, (
        "the budget must renew one window after the step was seen"
    )
    assert store.load() == policy.HistoryRead([NOW + WINDOW], None), (
        "the renewed window must hold only the new restart"
    )


def test_a_failed_rewrite_keeps_the_budget_spent_beyond_one_window(
    tmp_path: pathlib.Path,
) -> None:
    """Until a rewrite lands, the future stamps stay in force, and every run says so."""
    path = tmp_path / "restarts.json"
    assert budget.save_history(path, STEPPED), "the stepped history must be written"
    store = _UnwritableHistory(path)

    for wall in (NOW, NOW + WINDOW, NOW + 2 * WINDOW):
        assert _check_at(store, wall) == SUPPRESSED_UNWRITABLE, (
            "each run must stay suppressed and report the unwritable history"
        )
    assert budget.load_history(path) == policy.HistoryRead(STEPPED, None), (
        "the failed rewrites must leave the stepped stamps on disk"
    )


def test_a_further_backward_step_extends_the_window(tmp_path: pathlib.Path) -> None:
    """A second step back re-dates the saved restarts to the later check."""
    store = budget.FileHistory(tmp_path / "restarts.json")
    assert store.save(STEPPED), "the stepped history must be written"
    assert _check_at(store, NOW).kind == SUPPRESSED, (
        "the first step must spend the budget"
    )

    assert _check_at(store, NOW - 1800.0).kind == SUPPRESSED, (
        "a second step back must not grant restarts"
    )
    assert store.load() == policy.HistoryRead([NOW - 1800.0] * 3, None), (
        "the restarts must be re-dated to the stepped-back check"
    )
    assert _check_at(store, NOW - 1800.0 + WINDOW).kind == RESTARTED, (
        "the budget must renew one window after the second step"
    )


def test_a_forward_step_expires_the_window_early(tmp_path: pathlib.Path) -> None:
    """A step forward ages recorded restarts, so the budget renews sooner."""
    store = budget.FileHistory(tmp_path / "restarts.json")
    assert store.save([NOW] * 3), "a spent history must be written"

    assert _check_at(store, NOW + 60.0).kind == SUPPRESSED, (
        "the budget must be spent a minute later"
    )
    assert _check_at(store, NOW + 60.0 + WINDOW).kind == RESTARTED, (
        "a forward step past the window must renew the budget"
    )
