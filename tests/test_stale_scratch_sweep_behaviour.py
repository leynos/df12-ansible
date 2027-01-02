"""What an operator sees when the installed sweep runs over a glob list."""

import collections.abc as cabc
import contextlib
import dataclasses as dc
import functools
import os
import time
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when
from scratch_sweep import cli
from scratch_sweep.judging import Policy
from scratch_sweep.sweep import Sweeper
from scratch_sweep_support import DAY, age, holder, listing, make_tree
from test_scratch_sweep_recovery import _kill_at

scenarios("features/stale_scratch_sweep.feature")

pytestmark = pytest.mark.skipif(os.getuid() == 0, reason="the command refuses root")


@dc.dataclass(slots=True)
class World:
    """One scenario's fixtures and what the command printed."""

    base: Path
    tree: Path
    held: contextlib.ExitStack
    before: list[str] = dc.field(default_factory=list)
    before_elsewhere: list[str] = dc.field(default_factory=list)
    out: str = ""


@pytest.fixture
def held() -> cabc.Iterator[contextlib.ExitStack]:
    """Stop any process a step started."""
    with contextlib.ExitStack() as stack:
        yield stack


@given("a scratch directory that has been idle for days", target_fixture="world")
def idle_directory(
    tmp_path: Path, held: contextlib.ExitStack, request: pytest.FixtureRequest
) -> World:
    """Build an idle tree.

    No test can set a change time in the past, so only the scenarios that are
    about it run under the real rule.
    """
    if request.node.get_closest_marker("real_change_time") is None:
        request.getfixturevalue("aged_by_mtime")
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


@given("a file in the directory was modified just now")
def modified_file(world: World) -> None:
    """Write a file two levels down."""
    (world.tree / "a" / "b" / "file").write_text("more")


@given("a file in the directory was read just now")
def read_file(world: World) -> None:
    """Move a file's access time to now, leaving its modification time."""
    file = world.tree / "a" / "b" / "file"
    os.utime(file, (time.time(), file.stat().st_mtime))


@given("the directory holds a link to a directory elsewhere")
def linked_elsewhere(world: World) -> None:
    """Link out of the tree, keeping the tree idle."""
    elsewhere = make_tree(world.base, "elsewhere")
    (world.tree / "link").symlink_to(elsewhere)
    age(world.tree)
    world.before_elsewhere = listing(elsewhere)


@given("the directory holds a read-only tree")
def read_only_tree(world: World) -> None:
    """Take away every write permission, as a source snapshot has it."""
    for path in sorted(world.tree.rglob("*"), reverse=True):
        path.chmod(0o500 if path.is_dir() else 0o400)
    (world.tree / "a").chmod(0o500)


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


@when("the sweep runs two days later")
def run_later(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the sweep with a clock two days on."""
    later = Policy(clock=lambda: time.time() + 2 * DAY)
    monkeypatch.setattr(cli, "Sweeper", functools.partial(Sweeper, policy=later))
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


@then("the report says it was kept as recent")
def says_recent(world: World) -> None:
    """Require the path listed as recent."""
    assert f"kept: {world.tree} (recent)" in world.out, world.out


@then("the directory elsewhere is untouched")
def elsewhere_untouched(world: World) -> None:
    """Require what the link led to, whole."""
    assert listing(world.base / "elsewhere") == world.before_elsewhere, world.out


@then("the report says it was restored")
def says_restored(world: World) -> None:
    """Require the recovery to be reported."""
    assert f"recovery: {world.tree}: restored" in world.out, world.out


@then("the report says it would be removed")
def says_would(world: World) -> None:
    """Require the dry run to name the path."""
    assert f"would remove: {world.tree} (" in world.out, world.out
