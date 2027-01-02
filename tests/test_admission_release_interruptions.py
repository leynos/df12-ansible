"""A switch, migration or retirement stopped at any step leaves commands working.

Every change the layout makes is one rename, unlink or directory removal. These
tests stop after each possible number of them, check that every public link
still runs a whole build, and check that repeating the work finishes it.
"""

from __future__ import annotations

import contextlib
import tempfile
import typing as typ
from pathlib import Path
from unittest import mock

from admission_release_support import (
    REVS,
    SCRIPTS,
    deploy,
    idle,
    install_legacy,
    make_layout,
    runs,
    wanted,
    write_environment,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_layout as layouts,
)
from hypothesis import given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc


class InterruptedRunError(Exception):
    """Stands in for the run being killed."""


@contextlib.contextmanager
def stopping_after(steps: int) -> cabc.Iterator[None]:
    """Let *steps* filesystem changes happen, then raise.

    Yields
    ------
    None
        While the fault is armed.
    """
    remaining = [steps]

    def limited(change: cabc.Callable[..., object]) -> cabc.Callable[..., object]:
        """Wrap one kind of change.

        Returns
        -------
        Callable
            The wrapped change.
        """

        def run(*args: object, **kwargs: object) -> object:
            """Apply the change unless the run is over.

            Returns
            -------
            object
                What the change returns.

            Raises
            ------
            InterruptedRunError
                Once the allowed changes are used up.
            """
            if remaining[0] == 0:
                raise InterruptedRunError
            remaining[0] -= 1
            return change(*args, **kwargs)

        return run

    with (
        mock.patch.object(layouts, "point", limited(layouts.point)),
        mock.patch.object(layouts, "remove", limited(layouts.remove)),
    ):
        yield


def assert_every_command_runs(layout: layouts.Layout) -> None:
    """Each public link runs one of the builds."""
    for script in SCRIPTS:
        assert runs(layout, script) in REVS.values(), script


@settings(max_examples=40, deadline=None)
@given(
    steps=st.integers(min_value=0, max_value=12),
    start=st.sampled_from(["legacy", "release"]),
    target=st.sampled_from(["old", "new"]),
)
def test_an_interrupted_switch_never_loses_a_command(
    steps: int, start: str, target: str
) -> None:
    """Upgrade, rollback, reinstall and first migration all survive a stop."""
    with tempfile.TemporaryDirectory() as root:
        layout = make_layout(Path(root))
        if start == "legacy":
            install_legacy(layout, wanted("old"))
        else:
            deploy(layout, wanted("old"))

        with stopping_after(steps), contextlib.suppress(InterruptedRunError):
            deploy(layout, wanted(target))
        assert_every_command_runs(layout)

        deploy(layout, wanted(target))
        assert layouts.is_current(layout, wanted(target)), "a rerun finishes"
        for script in SCRIPTS:
            assert runs(layout, script) == wanted(target).rev, script


def _commits_run(layout: layouts.Layout) -> set[str]:
    """Return the commits that the public links run between them.

    Returns
    -------
    set[str]
        One commit when every command is from the same build.
    """
    return {runs(layout, script) for script in SCRIPTS}


def _stopped(layout: layouts.Layout, steps: int) -> bool:
    """Move to the new build, stopping after *steps* changes.

    Returns
    -------
    bool
        True when the move was stopped before it finished.
    """
    try:
        with stopping_after(steps):
            deploy(layout, wanted("new"))
    except InterruptedRunError:
        return True
    return False


def test_a_twice_stopped_first_move_runs_one_build_at_every_point() -> None:
    """With the old commit kept, no stop or rerun leaves commands on two builds."""
    first, stopped_first = 0, True
    while stopped_first:
        second, stopped_second = 0, True
        while stopped_second:
            with tempfile.TemporaryDirectory() as root:
                layout = make_layout(Path(root))
                install_legacy(layout, wanted("old"))
                kept = wanted("old")
                write_environment(layout.tool_dir(kept.key) / layouts.PACKAGE, kept)
                layouts.point(layout.releases / layouts.PREVIOUS, kept.key)
                where = f"stopped after {first}, then after {second}"

                stopped_first = _stopped(layout, first)
                assert len(_commits_run(layout)) == 1, where
                stopped_second = _stopped(layout, second)
                assert len(_commits_run(layout)) == 1, where
                deploy(layout, wanted("new"))
                assert _commits_run(layout) == {wanted("new").rev}, where
            second += 1
        first += 1
    assert first > len(SCRIPTS), "the stops reach into the relinking"


@settings(max_examples=15, deadline=None)
@given(steps=st.integers(min_value=0, max_value=4))
def test_an_interrupted_retirement_never_loses_a_command(steps: int) -> None:
    """Retirement stopped part way leaves the active and previous releases."""
    with tempfile.TemporaryDirectory() as root:
        layout = make_layout(Path(root))
        install_legacy(layout, wanted("old"))
        deploy(layout, wanted("old"))
        deploy(layout, wanted("new"))
        deploy(layout, wanted("newest"))

        with stopping_after(steps), contextlib.suppress(InterruptedRunError):
            for path in layouts.retirable(layout, idle):
                layouts.remove(path)

        assert_every_command_runs(layout)
        assert (layout.releases / wanted("new").key).is_dir(), "previous is kept"
