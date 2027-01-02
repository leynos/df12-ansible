"""Sequences of runs keep the sccache drop-in, the manager and kernel in step.

Each step runs the task files once with chosen settings, with or without
activation, perhaps with a manager that fails a reload or a write, and perhaps
killed after one of its tasks. Expected kernel values are written out here.
"""

from __future__ import annotations

import dataclasses as dc
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from sccache_memory_host import GIB, Host
from sccache_memory_stops import task_names

HELD = {None: "max", "3G": "3221225472", "4G": "4294967296", "6G": "6442450944"}


@dc.dataclass(frozen=True, slots=True)
class Step:
    """One converge: its limits, activation, the manager's fault and any kill."""

    high: str | None = None
    limit: str | None = None
    activate: bool = True
    fault: str = "current"
    kill_after: str = ""


STEPS = st.builds(
    Step,
    high=st.sampled_from((None, "3G")),
    limit=st.sampled_from((None, "4G", "6G")),
    activate=st.booleans() | st.just(True),
    fault=st.sampled_from(("current", "current", "daemon-reload", "set-property")),
    kill_after=st.just("") | st.sampled_from(task_names()),
)


def _drop_in(host: Host) -> str | None:
    """Return the role drop-in's text, if there is one."""
    return host.drop_in.read_text() if host.drop_in.exists() else None


def _check(host: Host, step: Step) -> None:
    """Run one step and require what must hold after it."""
    wanted = {
        name: value
        for name, value in (("MemoryHigh", step.high), ("MemoryMax", step.limit))
        if value
    }
    before, kernel = _drop_in(host), host.kernel()
    host.behave(step.fault)
    host.trace.unlink(missing_ok=True)

    succeeded = host.converge(
        admission_activate=step.activate,
        admission_sccache_memory_high=step.high,
        admission_sccache_memory_max=step.limit,
        memory_test_kill_after=step.kill_after,
    )

    if step.kill_after:
        # It may stop anywhere; the runs that follow must put it right.
        assert not (host.killed and succeeded), "a killed run does not succeed"
        return
    assert host.runtime_files() == [], "no runtime drop-in survives a run"
    if not step.activate:
        assert succeeded, "a deferred run succeeds"
        assert (_drop_in(host), host.kernel()) == (before, kernel), "unchanged"
        assert "daemon-reload" not in host.calls(), "a deferred run does not reload"
        assert "set-property" not in host.calls(), "a deferred run does not write"
        return
    if not wanted and before is None:
        assert succeeded, "there is nothing to do"
        assert not host.calls(), "nothing managed, nothing asked"
        return
    if not succeeded:
        assert step.fault != "current", "only an injected fault fails a run"
        assert host.directives() == {}, "no setting survives a failed apply"
        assert host.kernel() == ["max", "max", "max"], "the bound leaves the kernel"
        return
    assert host.directives() == wanted, "the drop-in states the settings"
    assert host.drop_in.exists() is bool(wanted), "an unwanted drop-in goes"
    held = [HELD[step.high], HELD[step.limit], "max"]
    assert host.kernel() == held, "the kernel holds them"
    assert host.manager_limits() == held, "the manager reports them"
    if _drop_in(host) != before:
        assert "daemon-reload" in host.calls(), "a changed drop-in is reloaded"


@given(st.lists(STEPS, min_size=2, max_size=4))
@example([Step(limit="4G"), Step(activate=False), Step()])
@example([Step(limit="4G"), Step(limit="6G", fault="daemon-reload"), Step(limit="6G")])
@example([Step(high="3G", fault="set-property"), Step(high="3G"), Step(high="3G")])
@example([
    Step(limit="4G"),
    Step(kill_after="Reload the owner's user manager for the memory bound"),
    Step(),
])
@example([
    Step(limit="4G", kill_after="Install the sccache server memory drop-in"),
    Step(limit="6G"),
])
@settings(
    max_examples=8,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
def test_the_drop_in_follows_any_sequence_of_runs(steps: list[Step]) -> None:
    """The last run, left whole, ends right; repeating it does nothing."""
    with tempfile.TemporaryDirectory() as root:
        host = Host(Path(root), anonymous=GIB, systemd=257)
        for step in steps:
            _check(host, step)
        repeat = dc.replace(steps[-1], fault="current", activate=True, kill_after="")
        _check(host, repeat)
        host.trace.unlink(missing_ok=True)
        _check(host, repeat)
        assert "daemon-reload" not in host.calls(), "nothing changed, no reload"
        assert "set-property" not in host.calls(), "nothing changed, no write"


# Stop points that no run below passes: a rescue of a check that does not
# fail here, and what follows a task that always fails.
_NEVER = {
    "Report a sccache server memory limit that must not be loaded",
    "Record that the server may still hold the withdrawn bound",
    "Report the sccache server memory bound that was not applied",
    "Take back the sccache server memory bound that was not applied",
}
# Passed only when an application fails.
_ROLLBACK = {
    "Keep why the sccache server memory bound was not applied",
    "Look for a sccache server memory drop-in to withdraw",
    "Take the withdrawn bound from the running server",
    "Empty the sccache server memory drop-in",
    "Record that the drop-in holds none of the settings",
    "Reload the owner's user manager without the memory bound",
    "Make the kernel let the withdrawn bound go",
    "Remove the withdrawn sccache server memory drop-in",
}
# Passed only when a bound is withdrawn.
_REMOVE = {
    "Delete the emptied sccache server memory drop-in",
    "Reload the owner's user manager without the memory drop-in",
}
# Not passed when the reload for a new drop-in fails.
_AFTER_RELOAD = {
    "Apply the sccache server memory settings",
    "Write or withdraw the sccache server memory bound",
    "Bring the sccache server memory drop-in up to date",
    "Reload the owner's user manager for the memory bound",
    "Make the kernel hold the sccache server's memory limits",
    "Remove the sccache server memory drop-in that is no longer wanted",
    "State the sccache server memory limits in force",
}


@dc.dataclass(frozen=True, slots=True)
class Interrupted:
    """The run that is killed, the one that follows and what cannot be passed."""

    killed: Step
    following: Step
    unreached: set[str]


@pytest.mark.parametrize("task", task_names())
@pytest.mark.parametrize(
    "case",
    [
        Interrupted(Step(), Step(), _NEVER | _ROLLBACK),
        Interrupted(Step(limit="6G"), Step(high="3G"), _NEVER | _ROLLBACK | _REMOVE),
        Interrupted(
            Step(limit="6G", fault="daemon-reload"), Step(), _NEVER | _AFTER_RELOAD
        ),
    ],
    ids=["withdrawal", "application", "rollback"],
)
def test_a_run_killed_after_any_task_is_put_right(
    tmp_path: Path, task: str, case: Interrupted
) -> None:
    """A bound is in force; the next run is killed; the one after ends right."""
    host = Host(tmp_path, anonymous=GIB, systemd=257)
    _check(host, Step(limit="4G"))

    _check(host, dc.replace(case.killed, kill_after=task))
    assert host.killed is (task not in case.unreached), "the run stops where it should"

    _check(host, case.following)
