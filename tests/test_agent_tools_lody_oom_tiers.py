"""OOM-score tiers for lody-daemon.service: the helper and its role tasks.

At the unit's memory limit the kernel must take a build or test before an agent,
and an agent before Lody. The helper is run against a controlled `/proc` and
control group tree.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
HELPER = ROLE / "files/lody_oom_tiers.py"
# Supervisor 10, worker 11, launcher 12, agent CLI 13, its build 14 and compiler
# 15, a second program of the launcher 16, and an orphan 20 that lost its parent.
PARENTS = {10: 1, 11: 10, 12: 11, 13: 12, 14: 13, 15: 14, 16: 12, 20: 1}
# Which of them run a program from the agent binaries directory, and its name.
FROM_AGENT_BINARIES = {13: "claude", 15: "claude"}
# Process 16 has the same name as the agent CLI but lives elsewhere.
ELSEWHERE = {16: "claude"}
RAISED = {10: 100, 11: 100, 12: 300, 13: 300, 14: 800, 15: 800, 16: 800, 20: 800}
BINARIES = ".lody/agent-binaries"
# Worker 10, launcher 11, agent CLI 12 and its build 13, with no supervisor.
UNSUPERVISED = {10: 100, 11: 300, 12: 300, 13: 800}


def _load() -> types.ModuleType:
    """Import the helper from the role's files."""
    spec = importlib.util.spec_from_file_location("lody_oom_tiers", HELPER)
    assert spec is not None and spec.loader is not None, "the helper must be importable"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tiers = _load()


class _Tree:
    """A controlled `/proc`, control group and `systemctl`."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Lay out a fake process tree and control group under `root`."""
        self.proc = tmp_path / "proc"
        self.cgroups = tmp_path / "cgroup"
        group = self.cgroups / "user.slice/lody-daemon.service"
        group.mkdir(parents=True)
        self.members = group / "cgroup.procs"
        self.members.write_text("")
        binary = tmp_path / "bin"
        binary.mkdir()
        systemctl = binary / "systemctl"
        systemctl.write_text(
            "#!/bin/sh\nprintf 'MainPID=10\\nControlGroup="
            "/user.slice/lody-daemon.service\\n'\n"
        )
        systemctl.chmod(0o755)
        monkeypatch.setenv("PATH", f"{binary}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        self.binaries = tmp_path / "home" / BINARIES

    def add(
        self,
        pid: int,
        parent: int,
        score: int = 100,
        *,
        exe: Path | None = Path("/usr/bin/x"),
    ) -> None:
        """Add one process to the unit; `exe` None makes its program unreadable."""
        directory = self.proc / str(pid)
        directory.mkdir(parents=True)
        # A command name with spaces and brackets must not move the fields.
        (directory / "stat").write_text(f"{pid} (a) b) c) S {parent} 0 0\n")
        (directory / "cmdline").write_bytes(b"x\0")
        (directory / "oom_score_adj").write_text(f"{score}\n")
        if exe is not None:
            (directory / "exe").symlink_to(exe)
        with self.members.open("a") as members:
            members.write(f"{pid}\n")

    def set_command(self, pid: int, command: str) -> None:
        """Give a process the arguments it was started with."""
        (self.proc / str(pid) / "cmdline").write_bytes(command.encode() + b"\0")

    def agent_binary(self, name: str = "claude") -> Path:
        """Return a program path inside the default agent binaries directory."""
        return self.binaries / "1.0" / name

    def populate(self, score: int = 100) -> None:
        """Add a supervised Lody with a launcher, its agent CLI and a build."""
        for pid, parent in PARENTS.items():
            exe = Path("/usr/bin") / ELSEWHERE.get(pid, "x")
            if pid in FROM_AGENT_BINARIES:
                exe = self.agent_binary(FROM_AGENT_BINARIES[pid])
            self.add(pid, parent, score, exe=exe)
        self.set_command(10, "daemon-runner")

    def scores(self) -> dict[int, int]:
        """Return each process's score."""
        return {
            int(path.parent.name): int(path.read_text())
            for path in self.proc.glob("*/oom_score_adj")
        }

    def run(self, *extra: str) -> int:
        """Run one pass of the helper."""
        return tiers.main([
            "--once",
            f"--proc-root={self.proc}",
            f"--cgroup-root={self.cgroups}",
            *extra,
        ])


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Tree:
    """Provide a controlled unit."""
    return _Tree(tmp_path, monkeypatch)


def test_an_unsupervised_worker_starts_the_launchers_itself(tree: _Tree) -> None:
    """Without the supervisor the main process is the worker."""
    tree.add(10, 1)
    tree.add(11, 10)
    tree.add(12, 11, exe=tree.agent_binary())
    tree.add(13, 12)

    assert tree.run() == 0, "the pass must succeed"

    assert tree.scores() == UNSUPERVISED, "one level fewer"


def test_an_agent_seen_before_it_execs_is_brought_back(
    tree: _Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A launcher's child looks like work until it becomes the agent CLI."""
    tree.add(10, 1)
    tree.set_command(10, "daemon-runner")
    tree.add(11, 10)
    tree.add(12, 11, 300)
    tree.add(13, 12, 300)
    tree.run()
    assert tree.scores()[13] == 800, "before the exec it is work"
    (tree.proc / "13/exe").unlink()
    (tree.proc / "13/exe").symlink_to(tree.agent_binary())
    capsys.readouterr()

    assert tree.run() == 0, "the pass must succeed"

    assert tree.scores()[13] == 300, "the agent CLI ranks with the agents"
    assert capsys.readouterr().out == "rescored 1 agent\n", "one correction"


@pytest.mark.parametrize("score", [301, 799, 801, 900])
def test_only_the_work_score_is_taken_back_from_an_agent(
    tree: _Tree, score: int
) -> None:
    """Any other higher score was somebody's choice."""
    tree.add(10, 1)
    tree.set_command(10, "daemon-runner")
    tree.add(11, 10)
    tree.add(12, 11, score)

    tree.run()

    assert tree.scores()[12] == score, "left alone"


@pytest.mark.parametrize(
    ("place", "expected"),
    [("inside", 300), ("same name outside", 800), ("unreadable", 800)],
)
def test_the_agent_cli_is_known_by_its_program(
    tree: _Tree, place: str, expected: int
) -> None:
    """A launcher's child is an agent only if its program is an agent binary."""
    exe = {
        "inside": tree.agent_binary(),
        "same name outside": Path("/usr/bin/claude"),
        "unreadable": None,
    }[place]
    tree.add(10, 1)
    tree.set_command(10, "daemon-runner")
    tree.add(11, 10)
    tree.add(12, 11)
    # Its arguments name the agent binary, which must count for nothing.
    tree.add(13, 12, exe=exe)
    tree.set_command(13, str(tree.agent_binary()))

    tree.run()

    assert tree.scores()[13] == expected, place


def test_a_replaced_agent_binary_still_counts(tree: _Tree) -> None:
    """An update unlinks the running program, which the link then says."""
    tree.add(10, 1)
    tree.set_command(10, "daemon-runner")
    tree.add(11, 10)
    tree.add(12, 11)
    tree.add(13, 12, exe=Path(f"{tree.agent_binary()} (deleted)"))

    tree.run()

    assert tree.scores()[13] == 300, "still the agent CLI"


@st.composite
def _trees(draw: st.DrawFn) -> tuple[dict[int, int], set[int]]:
    """Draw a unit's processes and which of them run an agent binary."""
    parents = {10: 1}
    for pid in range(11, 11 + draw(st.integers(0, 14))):
        parents[pid] = draw(st.sampled_from([1, *parents]))
    return parents, draw(st.sets(st.sampled_from(sorted(parents))))


def _depth(parents: dict[int, int], pid: int) -> int | None:
    """Count the steps from a process up to the main process, if it gets there."""
    steps = 0
    while pid != 10:
        if pid not in parents:
            return None
        pid = parents[pid]
        steps += 1
    return steps


@given(tree=_trees(), supervised=st.booleans())
def test_lody_and_agents_are_placed_only_by_the_rules(
    tree: tuple[dict[int, int], set[int]], supervised: bool
) -> None:
    """Lody by position, agents by the two rules, everything else work."""
    parents, binaries = tree
    worker = 1 if supervised else 0

    found = tiers.classify(
        parents,
        main_pid=10,
        supervised=supervised,
        runs_agent_binary=binaries.__contains__,
    )

    for pid in parents:
        depth = _depth(parents, pid)
        launched = pid in binaries and depth == worker + 2
        if depth is not None and depth <= worker:
            expected = "lody"
        elif depth == worker + 1 or launched:
            expected = "agent"
        else:
            expected = "work"
        assert found[pid] == expected, (pid, depth)


def test_a_pass_raises_agents_and_work_only(
    tree: _Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """Lody keeps the unit's score; the log carries counts, not commands."""
    tree.populate()

    assert tree.run() == 0, "the pass must succeed"

    assert tree.scores() == RAISED, "agents and work are raised"
    assert capsys.readouterr().out == "rescored 2 agent, 4 work\n", (
        "counts only, no command lines"
    )


def test_a_higher_score_is_never_lowered(tree: _Tree) -> None:
    """Something else raised it, so it stays."""
    tree.populate(score=900)

    assert tree.run() == 0, "the pass must succeed"

    assert set(tree.scores().values()) == {900}, "nothing is lowered"


def test_a_new_worker_and_its_work_are_picked_up(tree: _Tree) -> None:
    """A worker restart changes every PID below the supervisor."""
    tree.add(10, 1)
    tree.set_command(10, "daemon-runner")
    tree.add(31, 10)
    tree.add(32, 31)

    tree.run()

    assert tree.scores() == {10: 100, 31: 100, 32: 300}, (
        "the new worker's tree is tiered"
    )


def test_moving_lody_is_a_separate_one_off(tree: _Tree) -> None:
    """A running Lody moves to the unit's score; nothing else is lowered."""
    tree.populate(score=200)
    assert tree.run() == 0, "the plain pass must succeed"
    assert tree.scores()[11] == 200, "a plain pass never lowers"

    assert tree.run("--adopt-lody") == 0, "lowering must succeed"

    assert tree.scores() == RAISED, "only Lody is lowered"


def test_a_higher_lody_score_reaches_the_running_lody(tree: _Tree) -> None:
    """Raising the configured score must not wait for a restart."""
    tree.populate(score=100)

    assert tree.run("--adopt-lody", "--lody-score=150") == 0, "adoption succeeds"

    assert [tree.scores()[pid] for pid in (10, 11)] == [150, 150], "Lody moved up"


def test_adoption_leaves_higher_agent_and_work_scores(tree: _Tree) -> None:
    """Only Lody's own processes move to the configured score."""
    tree.populate(score=900)

    assert tree.run("--adopt-lody") == 0, "adoption succeeds"

    scores = tree.scores()
    assert [scores.pop(pid) for pid in (10, 11)] == [100, 100], "Lody moved down"
    assert set(scores.values()) == {900}, "nothing else is lowered"


def test_the_service_cannot_be_asked_to_lower(tree: _Tree) -> None:
    """The long-running loop only raises."""
    with pytest.raises(SystemExit):
        tiers.main(["--adopt-lody"])
