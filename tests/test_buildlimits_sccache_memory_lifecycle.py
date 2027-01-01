"""Sequences of runs keep the sccache drop-in, the manager and kernel in step.

Each step runs the task files once with chosen settings, with or without
activation, and perhaps with a manager that fails a reload or a write. Expected
kernel values are written out here.
"""

from __future__ import annotations

import dataclasses as dc
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from sccache_memory_host import GIB, Host

HELD = {None: "max", "3G": "3221225472", "4G": "4294967296", "6G": "6442450944"}


@dc.dataclass(frozen=True, slots=True)
class Step:
    """One converge: its two limits, activation and the manager's fault."""

    high: str | None = None
    limit: str | None = None
    activate: bool = True
    fault: str = "current"


STEPS = st.builds(
    Step,
    high=st.sampled_from((None, "3G")),
    limit=st.sampled_from((None, "4G", "6G")),
    activate=st.booleans() | st.just(True),
    fault=st.sampled_from(("current", "current", "daemon-reload", "set-property")),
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
    )

    assert host.runtime_files() == [], "no runtime drop-in survives a run"
    if not step.activate:
        assert succeeded, "a deferred run succeeds"
        assert (_drop_in(host), host.kernel()) == (before, kernel), "unchanged"
        assert not host.calls(), "a deferred run asks nothing"
        return
    if not wanted and before is None:
        assert succeeded, "there is nothing to do"
        assert not host.calls(), "nothing managed, nothing asked"
        return
    if not succeeded:
        assert step.fault != "current", "only an injected fault fails a run"
        assert _drop_in(host) is None, "no drop-in survives a failed apply"
        assert host.kernel() == ["max", "max", "max"], "the bound leaves the kernel"
        return
    assert (host.directives() if wanted else _drop_in(host)) == (wanted or None), (
        "the drop-in states the settings"
    )
    assert host.kernel() == [HELD[step.high], HELD[step.limit], "max"], "applied"
    reloaded = "daemon-reload" in host.calls()
    if _drop_in(host) != before:
        assert reloaded, "a changed drop-in is reloaded"


@given(st.lists(STEPS, min_size=2, max_size=4))
@example([Step(limit="4G"), Step(activate=False), Step()])
@example([Step(limit="4G"), Step(limit="6G", fault="daemon-reload"), Step(limit="6G")])
@example([Step(high="3G", fault="set-property"), Step(high="3G"), Step(high="3G")])
@settings(
    max_examples=6,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
def test_the_drop_in_follows_any_sequence_of_runs(steps: list[Step]) -> None:
    """After a successful run, repeating it reloads and writes nothing."""
    with tempfile.TemporaryDirectory() as root:
        host = Host(Path(root), anonymous=GIB, systemd=257)
        for step in steps:
            _check(host, step)
        repeat = dc.replace(steps[-1], fault="current")
        _check(host, repeat)
        host.trace.unlink(missing_ok=True)
        _check(host, repeat)
        assert "daemon-reload" not in host.calls(), "nothing changed, no reload"
        assert "set-property" not in host.calls(), "nothing changed, no write"
