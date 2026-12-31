"""OOM-score tiers for lody-daemon.service: the helper and its role tasks.

At the unit's memory limit the kernel must take a build or test before an agent,
and an agent before Lody. The helper is run against a controlled `/proc` and
control group tree; the role tasks against a controlled `systemctl`.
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
from role_harness import RoleHarness, RoleHarnessConfig

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
HELPER = ROLE / "files/lody_oom_tiers.py"
_SYSTEMCTL = """\
import os
import sys
from pathlib import Path

words = [a for a in sys.argv[1:] if not a.startswith("-")]
with Path(os.environ["TIER_TEST_TRACE"]).open("a") as trace:
    trace.write(" ".join(words) + "\\n")
if words[0] == "show":
    print("Id=" + words[-1])
    print("LoadState=loaded")
    print("ActiveState=inactive")
    print("UnitFileState=disabled")
    print("MainPID=0")
    print("OOMScoreAdjust=" + os.environ["TIER_TEST_SCORE"])
elif words[0] == "is-enabled":
    print("disabled")
    sys.exit(1)
"""
DROP_IN = ".config/systemd/user/lody-daemon.service.d/zz-agent-tools-oom.conf"
SERVICE = ".config/systemd/user/lody-oom-tiers.service"
INSTALLED = ".local/libexec/lody-oom-tiers"
# Supervisor 10, worker 11, launcher 12, agent CLI 13, its build 14 and compiler
# 15, a second program of the launcher 16, and an orphan 20 that lost its parent.
PARENTS = {10: 1, 11: 10, 12: 11, 13: 12, 14: 13, 15: 14, 16: 12, 20: 1}
# Which of them run a program from the agent binaries directory, and its name.
FROM_AGENT_BINARIES = {13: "claude", 15: "claude"}
# Process 16 has the same name as the agent CLI but lives elsewhere.
ELSEWHERE = {16: "claude"}
RAISED = {10: 100, 11: 100, 12: 300, 13: 300, 14: 800, 15: 800, 16: 800, 20: 800}
BINARIES = ".lody/agent-binaries"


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
        command: str = "x",
        exe: Path | None = Path("/usr/bin/x"),
    ) -> None:
        """Add one process to the unit; `exe` None makes its program unreadable."""
        directory = self.proc / str(pid)
        directory.mkdir(parents=True)
        # A command name with spaces and brackets must not move the fields.
        (directory / "stat").write_text(f"{pid} (a) b) c) S {parent} 0 0\n")
        (directory / "cmdline").write_bytes(command.encode() + b"\0")
        (directory / "oom_score_adj").write_text(f"{score}\n")
        if exe is not None:
            (directory / "exe").symlink_to(exe)
        with self.members.open("a") as members:
            members.write(f"{pid}\n")

    def agent_binary(self, name: str = "claude") -> Path:
        """Return a program path inside the default agent binaries directory."""
        return self.binaries / "1.0" / name

    def populate(self, score: int = 100) -> None:
        """Add a supervised Lody with a launcher, its agent CLI and a build."""
        for pid, parent in PARENTS.items():
            exe = Path("/usr/bin") / ELSEWHERE.get(pid, "x")
            if pid in FROM_AGENT_BINARIES:
                exe = self.agent_binary(FROM_AGENT_BINARIES[pid])
            command = "daemon-runner" if pid == 10 else "x"
            self.add(pid, parent, score, command, exe)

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

    assert tree.scores() == {10: 100, 11: 300, 12: 300, 13: 800}, "one level fewer"


def test_an_agent_seen_before_it_execs_is_brought_back(
    tree: _Tree, capsys: pytest.CaptureFixture[str]
) -> None:
    """A launcher's child looks like work until it becomes the agent CLI."""
    tree.add(10, 1, command="daemon-runner")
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
    tree.add(10, 1, command="daemon-runner")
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
    tree.add(10, 1, command="daemon-runner")
    tree.add(11, 10)
    tree.add(12, 11)
    # Its arguments name the agent binary, which must count for nothing.
    tree.add(13, 12, command=str(tree.agent_binary()), exe=exe)

    tree.run()

    assert tree.scores()[13] == expected, place


def test_a_replaced_agent_binary_still_counts(tree: _Tree) -> None:
    """An update unlinks the running program, which the link then says."""
    tree.add(10, 1, command="daemon-runner")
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
    tree.add(10, 1, command="daemon-runner")
    tree.add(31, 10)
    tree.add(32, 31)

    tree.run()

    assert tree.scores() == {10: 100, 31: 100, 32: 300}, (
        "the new worker's tree is tiered"
    )


def test_lowering_lody_is_a_separate_one_off(tree: _Tree) -> None:
    """A running Lody moves to the unit's score; nothing else is lowered."""
    tree.populate(score=200)
    assert tree.run() == 0, "the plain pass must succeed"
    assert tree.scores()[11] == 200, "a plain pass never lowers"

    assert tree.run("--lower-lody") == 0, "lowering must succeed"

    assert tree.scores() == RAISED, "only Lody is lowered"


def test_the_service_cannot_be_asked_to_lower(tree: _Tree) -> None:
    """The long-running loop only raises."""
    with pytest.raises(SystemExit):
        tiers.main(["--lower-lody"])


class _Host:
    """A controlled owner home and user manager for the role tasks."""

    def __init__(self, tmp_path: Path, *, score: str = "100") -> None:
        """Lay out the fake host under `root`."""
        collections = tmp_path / "ansible_collections"
        role = collections / "fixture/lody/roles/tiers"
        for name in ("tasks", "files"):
            (role / name).mkdir(parents=True)
        (role / "tasks/main.yml").write_bytes(
            (ROLE / "tasks/lody_oom_tiers.yml").read_bytes()
        )
        (role / "files/lody_oom_tiers.py").write_bytes(HELPER.read_bytes())
        self.home = tmp_path / "home"
        self.home.mkdir()
        state = tmp_path / "state"
        state.mkdir()
        binary = tmp_path / "bin"
        binary.mkdir()
        systemctl = binary / "systemctl"
        systemctl.write_text(f"#!{sys.executable}\n{_SYSTEMCTL}", encoding="utf-8")
        systemctl.chmod(0o755)
        self.trace = tmp_path / "trace"
        self.harness = RoleHarness(
            state,
            "fixture.lody.tiers",
            config=RoleHarnessConfig(
                collections_path=collections,
                repo_root=tmp_path,
                extra_envvars={
                    "PATH": f"{binary}{os.pathsep}{os.environ['PATH']}",
                    "TIER_TEST_TRACE": str(self.trace),
                    "TIER_TEST_SCORE": score,
                },
            ),
        )

    def converge(self, **settings: object) -> bool:
        """Run the tasks against the controlled user manager."""
        return self.harness.converge(self.variables(**settings)).is_successful()

    def calls(self) -> list[str]:
        """Return the `systemctl` calls made since the trace was cleared."""
        return self.trace.read_text().splitlines() if self.trace.exists() else []

    def check(self, **settings: object) -> bool:
        """Run the tasks in check mode, which touches no user manager."""
        return self.harness.check(self.variables(**settings)).is_successful()

    def variables(self, **settings: object) -> dict[str, object]:
        """Return the role variables."""
        return {
            "ansible_env": {"HOME": str(self.home)},
            "agent_tools_enable_lody": True,
            "agent_tools_systemd_user_environment": {},
            "agent_tools_lody_oom_tiers_enabled": True,
            "agent_tools_lody_oom_score_lody": 100,
            "agent_tools_lody_oom_score_agent": 300,
            "agent_tools_lody_oom_score_work": 800,
            "agent_tools_lody_oom_tier_interval": 2,
            "agent_tools_lody_oom_agent_binaries": "~/.lody/agent-binaries",
            **settings,
        }


@pytest.mark.parametrize(
    "settings",
    [
        {"agent_tools_lody_oom_score_agent": 900},
        {"agent_tools_lody_oom_score_work": 1001},
        {"agent_tools_lody_oom_score_lody": -1},
        {"agent_tools_lody_oom_tier_interval": 0},
        {"agent_tools_lody_oom_agent_binaries": "agents"},
        {"agent_tools_lody_oom_agent_binaries": "/opt/a dir"},
    ],
    ids=[
        "agent-above-work",
        "work-too-high",
        "negative",
        "no-interval",
        "relative",
        "space",
    ],
)
def test_an_unsupported_setting_is_refused(
    tmp_path: Path, settings: dict[str, object]
) -> None:
    """Out-of-order tiers would invert the ranking."""
    assert not _Host(tmp_path).check(**settings), (
        "an unsupported setting must be refused"
    )


def test_converge_installs_the_tiers_without_touching_lody(tmp_path: Path) -> None:
    """The drop-in, helper and service arrive by reload alone."""
    host = _Host(tmp_path)

    assert host.converge(), "the tiers must install"

    assert "OOMScoreAdjust=100" in (host.home / DROP_IN).read_text().splitlines(), (
        "the drop-in sets the Lody score"
    )
    assert (host.home / INSTALLED).read_bytes() == HELPER.read_bytes(), (
        "the shipped helper is installed"
    )
    unit = (host.home / SERVICE).read_text()
    assert "--agent-score 300" in unit and "--work-score 800" in unit, (
        "the unit passes the tier scores"
    )
    assert "--agent-binaries ~/.lody/agent-binaries" in unit, "the directory"
    assert "--once" not in unit and "--lower-lody" not in unit, (
        "the long-running service only raises"
    )
    calls = host.calls()
    wanted = {
        "daemon-reload",
        "start lody-oom-tiers.service",
        "enable lody-oom-tiers.service",
    }
    assert wanted <= set(calls), "a reload, then the helper started and enabled"
    lody = [call for call in calls if call.endswith("lody-daemon.service")]
    assert all(call.startswith("show ") for call in lody), lody


def test_configured_scores_reach_the_drop_in_and_service(tmp_path: Path) -> None:
    """An owner's own tiers are rendered, not the defaults."""
    host = _Host(tmp_path, score="150")

    assert host.converge(
        agent_tools_lody_oom_score_lody=150,
        agent_tools_lody_oom_score_agent=350,
        agent_tools_lody_oom_score_work=850,
        agent_tools_lody_oom_tier_interval=7,
        agent_tools_lody_oom_agent_binaries="/opt/agents",
    ), "the tiers must install"

    drop_in = (host.home / DROP_IN).read_text().splitlines()
    assert "OOMScoreAdjust=150" in drop_in, "the configured Lody score"
    words = (host.home / SERVICE).read_text().split()
    for flag, value in (
        ("--lody-score", "150"),
        ("--agent-score", "350"),
        ("--work-score", "850"),
        ("--interval", "7"),
        ("--agent-binaries", "/opt/agents"),
    ):
        assert words[words.index(flag) + 1] == value, flag


def test_disabling_removes_what_the_role_installed(tmp_path: Path) -> None:
    """The owner's own drop-ins stay."""
    host = _Host(tmp_path)
    assert host.converge(), "the tiers must install"
    owner = (host.home / DROP_IN).with_name("override.conf")
    owner.write_text("[Service]\n")
    host.trace.unlink()

    assert host.converge(agent_tools_lody_oom_tiers_enabled=False), (
        "removal must succeed"
    )

    for path in (DROP_IN, SERVICE, INSTALLED):
        assert not (host.home / path).exists(), path
    assert owner.exists(), "the owner's drop-ins stay"
    assert "daemon-reload" in host.calls(), "removal needs a reload"


def test_disabled_tiers_leave_an_untouched_host_alone(tmp_path: Path) -> None:
    """By default the role does not call the user manager at all."""
    host = _Host(tmp_path)

    assert host.converge(agent_tools_lody_oom_tiers_enabled=False), (
        "a disabled run must succeed"
    )

    assert not host.calls(), "no manager call by default"


def test_the_tiers_are_off_by_default() -> None:
    """The role changes nothing until the owner opts in."""
    defaults = (ROLE / "defaults/main.yml").read_text(encoding="utf-8")
    assert "\nagent_tools_lody_oom_tiers_enabled: false\n" in defaults, "off by default"


def test_nothing_in_the_tier_tasks_restarts_lody() -> None:
    """A restart would cut off every running agent turn."""
    text = (ROLE / "tasks/lody_oom_tiers.yml").read_text(encoding="utf-8")
    for block in text.split("- name:"):
        if "state: restarted" in block:
            assert "name: lody-oom-tiers.service" in block, "only the helper restarts"
