"""What an operator sees when the installed sweep runs over a glob list."""

import collections.abc as cabc
import contextlib
import dataclasses as dc
import os
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when
from scratch_sweep import cli
from scratch_sweep_support import holder, listing, make_tree
from test_scratch_sweep_recovery import _kill_at

scenarios("features/stale_scratch_sweep.feature")

pytestmark = [
    pytest.mark.usefixtures("aged_by_mtime"),
    pytest.mark.skipif(os.getuid() == 0, reason="the command refuses root"),
]


@dc.dataclass(slots=True)
class World:
    """One scenario's fixtures and what the command printed."""

    base: Path
    tree: Path
    held: contextlib.ExitStack
    before: list[str] = dc.field(default_factory=list)
    out: str = ""


@pytest.fixture
def held() -> cabc.Iterator[contextlib.ExitStack]:
    """Stop any process a step started."""
    with contextlib.ExitStack() as stack:
        yield stack


@given("a scratch directory that has been idle for days", target_fixture="world")
def idle_directory(tmp_path: Path, held: contextlib.ExitStack) -> World:
    """Build an idle tree."""
    tree = make_tree(tmp_path, "scratch-1")
    return World(tmp_path, tree, held, before=listing(tree))


@given("a glob list naming it")
def glob_list(world: World) -> None:
    """Write the list the command reads."""
    (world.base / "conf").write_text(f"{world.base}/scratch-* 1\n")


@given("a process working in the directory")
def working_process(world: World) -> None:
    """Start a process whose working directory is in the tree."""
    world.held.enter_context(holder("", cwd=str(world.tree / "a")))


@given("a sweep was killed while removing the directory")
def killed_sweep(world: World) -> None:
    """Kill a sweep after its first file is gone."""
    (world.base / "state").mkdir()
    _kill_at("part-deleted", world.base / "state", world.tree)
    (moved,) = world.base.glob(".sweeping-*")
    world.before = listing(moved)


def _run(world: World, capsys: pytest.CaptureFixture[str], *extra: str) -> None:
    """Run the command as the unit does, and keep what it says."""
    arguments = [
        "--config",
        str(world.base / "conf"),
        "--state-directory",
        str(world.base / "state"),
        "--verbose",
        *extra,
    ]
    assert cli.main(arguments) == 0, "the command failed"
    world.out = capsys.readouterr().out


@when("the sweep runs")
def run_sweep(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """Run the sweep."""
    _run(world, capsys)


@when("the sweep runs as a dry run")
def run_dry(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """Run the sweep without letting it change anything."""
    _run(world, capsys, "--dry-run")


@then("the directory is gone")
def gone(world: World) -> None:
    """Require nothing left under any name."""
    assert not world.tree.exists(), world.out
    assert not list(world.base.glob(".sweeping-*")), world.out


@then("the directory is still there")
def still_there(world: World) -> None:
    """Require the tree whole, under its own name."""
    assert listing(world.tree) == world.before, world.out


@then("the directory has its name back")
def restored(world: World) -> None:
    """Require what the killed sweep left under the old name."""
    assert listing(world.tree) == world.before, world.out


@then("the report says it was removed")
def says_removed(world: World) -> None:
    """Require the path listed as removed."""
    assert f"removed: {world.tree} (" in world.out, world.out


@then("the report says why it was kept")
def says_kept(world: World) -> None:
    """Require the path listed with its reason."""
    assert f"kept: {world.tree} (referenced)" in world.out, world.out


@then("the report says it was restored")
def says_restored(world: World) -> None:
    """Require the recovery to be reported."""
    assert f"recovery: {world.tree}: restored" in world.out, world.out


@then("the report says it would be removed")
def says_would(world: World) -> None:
    """Require the dry run to name the path."""
    assert f"would remove: {world.tree} (" in world.out, world.out
