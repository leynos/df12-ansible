"""Tests for how the pool observation binds argv evidence to an invocation."""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_pool,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.test_guildmaster_info import (
    FakeCommands,
    Scripted,
    show_output,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.test_guildmaster_process import (
    write_process,
)
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

ROTATED = "client 9 connected\n"


def observe(
    proc: Path,
    scripted: Scripted,
    *,
    argv: cabc.Sequence[str] | None = None,
    pid: int = 812,
) -> guildmaster_pool.PoolObservation:
    """Observe a scripted unit whose main process runs *argv* under *proc*.

    Returns
    -------
    guildmaster_pool.PoolObservation
        What the observation concluded.
    """
    if argv is not None:
        write_process(proc, pid, list(argv))
    return guildmaster_pool.read_pool(
        FakeCommands(scripted), "guildmaster.service", proc
    )


@pytest.mark.parametrize(
    ("journal", "argv", "expected"),
    [
        (ROTATED, ("/usr/bin/guildmaster", "--tokens=4"), (4, None)),
        ("token pool capacity 2\n", ("guildmaster", "--tokens", "2"), (2, 2)),
        ("token pool capacity 2\n", ("guildmaster", "--tokens=4"), (4, 2)),
    ],
    ids=["rotated-journal", "journal-agrees", "journal-disagrees"],
)
def test_the_argv_and_the_journal_are_reported_independently(
    tmp_path: Path,
    journal: str,
    argv: tuple[str, ...],
    expected: tuple[int, int | None],
) -> None:
    """The argv decides its capacity; the journal is reported, never resolved.

    A rotated journal is normal rather than missing evidence, and a journal
    that disagrees is surfaced for the role to reject.
    """
    observation = observe(tmp_path, Scripted(journals={"7c1d": journal}), argv=argv)
    assert (observation.argv_capacity, observation.capacity) == expected, observation
    assert not observation.argv_error, observation
    assert observation.argv == argv, observation
    assert observation.invocation_changed is False, observation


@dataclasses.dataclass(frozen=True, slots=True)
class Withheld:
    """One observation whose argv must not establish a capacity.

    Attributes
    ----------
    scripted : Scripted
        The unit reads and journals the observation meets.
    reason : str
        A fragment the argv error must contain: every withheld capacity
        states why.
    argv : tuple[str, ...] | None
        The main process's arguments, or ``None`` for no readable process.
    invocation_changed : bool
        Whether the observation must report a replaced invocation.
    """

    scripted: Scripted
    reason: str
    argv: tuple[str, ...] | None = ("guildmaster", "--tokens=4")
    invocation_changed: bool = False


WITHHELD = {
    # A restart between reads leaves no evidence about either process.
    "changed-invocation": Withheld(
        Scripted(
            shows=(show_output(invocation="7c1d"), show_output(invocation="9f2e"))
        ),
        reason="invocation changed from 7c1d to 9f2e",
        invocation_changed=True,
    ),
    # The same invocation on another process is not the process that was read.
    "changed-main-pid": Withheld(
        Scripted(shows=(show_output(main_pid="812"), show_output(main_pid="813"))),
        reason="MainPID changed from 812 to 813",
    ),
    # A unit that stops during the read is reported by its state.
    "stopped-during-read": Withheld(
        Scripted(
            shows=(show_output(), show_output(active_state="inactive", main_pid="0"))
        ),
        reason="the unit is inactive, not active",
    ),
    # A process first read while activating is retried, not trusted.
    "became-active-during-read": Withheld(
        Scripted(shows=(show_output(active_state="activating"), show_output())),
        reason="activating when its main process",
    ),
    "no-main-pid": Withheld(
        Scripted(shows=(show_output(main_pid="0"),)), "no MainPID", argv=None
    ),
    "no-process": Withheld(Scripted(), "cannot read", argv=None),
    # With no invocation there is no process to read, and the state says why.
    "stopped-unit": Withheld(
        Scripted(shows=(show_output(invocation="", active_state="failed"),)),
        "the unit is failed and reports no InvocationID",
        argv=None,
    ),
    "active-without-invocation": Withheld(
        Scripted(shows=(show_output(invocation=""),)),
        "the unit is active and reports no InvocationID",
    ),
}


@pytest.mark.parametrize("case", WITHHELD.values(), ids=WITHHELD.keys())
def test_an_unattributable_argv_establishes_no_capacity(
    tmp_path: Path, case: Withheld
) -> None:
    """Every withheld capacity states why, so no failure message lacks a cause."""
    observation = observe(tmp_path, case.scripted, argv=case.argv)
    assert observation.argv_capacity is None, observation
    assert observation.invocation_changed is case.invocation_changed, observation
    assert case.reason in observation.argv_error, observation
    if case.invocation_changed:
        assert observation.argv == (), "a replaced invocation's argv is withheld"


# No deadline: each example does file work, so its time tracks machine load.
@settings(deadline=None)
@given(
    journal=st.one_of(st.none(), st.integers(1, 64)),
    argv_value=st.integers(1, 64),
)
def test_the_argv_never_depends_on_the_journal(
    tmp_path_factory: pytest.TempPathFactory, journal: int | None, argv_value: int
) -> None:
    """Whatever the journal holds, the argv alone decides the argv capacity."""
    proc = tmp_path_factory.mktemp("proc")
    text = ROTATED if journal is None else f"token pool capacity {journal}\n"
    observation = observe(
        proc,
        Scripted(journals={"7c1d": text}),
        argv=["guildmaster", f"--tokens={argv_value}"],
    )
    assert observation.argv_capacity == argv_value, observation
    assert observation.capacity == journal, observation
