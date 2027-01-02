"""The tier service takes back only the work scores it set itself.

A launcher's child seen before it execs the agent CLI is raised as work. The
running service remembers that by PID and start time, so that a score somebody
else chose is never lowered.
"""

from __future__ import annotations

import contextlib
import types
import typing as typ

import pytest
from test_agent_tools_lody_oom_tiers import _Tree, tiers

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path


class _Stop(Exception):  # ruff: ignore[error-suffix-on-exception-name] - not an error.
    """Ends the service loop after the last pass."""


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Tree:
    """Provide a unit whose agent CLI has not yet exec'd."""
    unit = _Tree(tmp_path, monkeypatch)
    unit.add(10, 1)
    unit.set_command(10, "daemon-runner")
    unit.add(11, 10)
    unit.add(12, 11, 300)
    unit.add(13, 12, 300)
    return unit


def _serve(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch, *between: cabc.Callable[[], None]
) -> None:
    """Run the service for one pass, then one more after each change."""
    changes = iter(between)

    def sleep(_seconds: float) -> None:
        """Apply the next change in place of waiting, or end the loop."""
        change = next(changes, None)
        if change is None:
            raise _Stop
        change()

    monkeypatch.setattr(tiers, "time", types.SimpleNamespace(sleep=sleep))
    with contextlib.suppress(_Stop):
        tiers.main([f"--proc-root={tree.proc}", f"--cgroup-root={tree.cgroups}"])


def _exec_agent(tree: _Tree) -> None:
    """Replace the launcher's child with the agent CLI, keeping its PID."""
    (tree.proc / "13/exe").unlink()
    (tree.proc / "13/exe").symlink_to(tree.agent_binary())


def _reuse_pid(tree: _Tree) -> None:
    """Give the PID to another process, which somebody set to the work score."""
    stat = tree.proc / "13/stat"
    stat.write_text(stat.read_text().replace(" 500 ", " 900 "))
    _exec_agent(tree)


def _restart(tree: _Tree) -> None:
    """Forget what an earlier instance of the service raised."""
    tree.run()
    _exec_agent(tree)


def test_a_score_the_service_set_is_taken_back(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The agent CLI ranks with the agents once it has exec'd."""
    _serve(tree, monkeypatch, lambda: _exec_agent(tree))

    assert tree.scores()[13] == 300, "its own raise is undone"
    assert capsys.readouterr().out.endswith("rescored 1 agent\n"), "one correction"


def test_a_reused_pid_is_not_taken_for_the_process_that_was_raised(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another start time means another process."""
    _serve(tree, monkeypatch, lambda: _reuse_pid(tree))

    assert tree.scores()[13] == 800, "left alone"


def test_a_restarted_service_leaves_the_score(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The memory goes with the process, and doubt leaves the score."""
    _restart(tree)

    _serve(tree, monkeypatch)

    assert tree.scores()[13] == 800, "left alone"


def test_an_exited_process_is_forgotten(tree: _Tree) -> None:
    """The memory holds only processes that are still running."""
    raised: dict[int, str] = {}
    options = tiers.parse([f"--proc-root={tree.proc}", f"--cgroup-root={tree.cgroups}"])
    tiers.run_pass(options, raised)
    assert raised == {13: "500"}, "the raised process and its start time"
    (tree.proc / "13/stat").unlink()

    tiers.run_pass(options, raised)

    assert not raised, "dropped once it has exited"


def test_an_unreadable_start_time_leaves_the_score(tree: _Tree) -> None:
    """A process that cannot be identified is not one the service raised."""
    (tree.proc / "13/oom_score_adj").write_text("800\n")
    # The status line goes between the listing of the unit and the decision.
    (tree.proc / "13/stat").unlink()
    options = tiers.parse([f"--proc-root={tree.proc}"])

    tiers.set_score(options, 13, "agent", tiers.Pass())

    assert tree.scores()[13] == 800, "left alone"


def _set_score(tree: _Tree, score: int) -> None:
    """Give the agent a score from outside the service."""
    (tree.proc / "13/oom_score_adj").write_text(f"{score}\n")


@pytest.mark.parametrize("meanwhile", [None, 300], ids=["corrected", "already-low"])
def test_a_raise_is_forgotten_once_the_process_is_an_agent(
    tree: _Tree, monkeypatch: pytest.MonkeyPatch, meanwhile: int | None
) -> None:
    """A later work score on the agent is somebody else's, and stays."""

    def become_agent() -> None:
        """Exec the agent CLI, and perhaps lower its score from outside."""
        _exec_agent(tree)
        if meanwhile is not None:
            _set_score(tree, meanwhile)

    _serve(tree, monkeypatch, become_agent, lambda: _set_score(tree, 800))

    assert tree.scores()[13] == 800, "left alone"


# Lody at its configured score; the launcher and its child where they were.
ADOPTED = {10: 100, 11: 100, 12: 200, 13: 200}


def test_adoption_moves_only_lody(tree: _Tree) -> None:
    """A one-off pass forgets what it raised, so it raises nothing."""
    for pid in (10, 11, 12, 13):
        (tree.proc / str(pid) / "oom_score_adj").write_text("200\n")

    assert tree.run("--adopt-lody") == 0, "adoption succeeds"

    assert tree.scores() == ADOPTED, "Lody only"
