#!/usr/bin/env python3
"""Tier the OOM-killer scores of the processes in Lody's unit.

Lody, every agent it runs and every build an agent starts share one control
group, and all of them inherit one score, so at the group's memory limit the
kernel kills the largest process, which may be the Lody worker. This helper
ranks them: Lody's own processes keep the unit's score, agents are raised, and
what agents start is raised further.

The tree is the worker, then a launcher it starts for each agent, then the
agent CLI, then what that runs. A worker's child is an agent by its position. A
launcher's child is an agent only when its program, as `/proc/<pid>/exe` names
it, lies under the directory of agent binaries. Command lines never place a
process, so an agent cannot pose as Lody.

The service loop raises scores and never signals anything, with one exception:
a launcher's child can be seen before it execs the agent CLI and be raised as
work. The loop remembers what it raised as work, by PID and start time, and
brings such a process back to the agent score once it is classed as an agent.
After a restart that memory is gone and the score is left.

`--once --adopt-lody` is the role's one-off step that moves an already running
Lody to the unit's new score, up or down, so that no restart is needed, and
moves nothing else.

Examples
--------
>>> parents = {10: 1, 11: 10, 12: 11, 13: 12, 14: 13}
>>> tiers = classify(
...     parents, main_pid=10, supervised=True, runs_agent_binary={13}.__contains__
... )
>>> [tiers[pid] for pid in (10, 11, 12, 13, 14)]
['lody', 'lody', 'agent', 'agent', 'work']
"""

from __future__ import annotations

import argparse
import dataclasses
import subprocess  # ruff: ignore[suspicious-subprocess-import] - asks the user manager.
import sys
import time
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# The supervising subcommand: its child, not itself, starts the agents.
SUPERVISOR_ARGUMENT = b"daemon-runner"


@dataclasses.dataclass(frozen=True, slots=True)
class Options:
    """The command line settings of one run."""

    unit: str
    scores: dict[str, int]
    interval: float
    once: bool
    adopt_lody: bool
    proc_root: Path
    cgroup_root: Path
    agent_binaries: Path


@dataclasses.dataclass(slots=True)
class Pass:
    """The scores one pass changed, per tier, and the writes refused.

    ``raised`` outlives the pass: it maps each running process that was raised
    as work to its start time.
    """

    changed: dict[str, int] = dataclasses.field(default_factory=dict)
    refused: int = 0
    raised: dict[int, str] = dataclasses.field(default_factory=dict)


def classify(
    parents: dict[int, int],
    *,
    main_pid: int,
    supervised: bool,
    runs_agent_binary: cabc.Callable[[int], bool],
) -> dict[int, str]:
    """Place each process of the unit in a tier.

    Parameters
    ----------
    parents : dict[int, int]
        Each process in the unit's control group, mapped to its parent.
    main_pid : int
        The unit's main process.
    supervised : bool
        Whether the main process is Lody's supervisor, whose children are Lody
        too, rather than the worker itself.
    runs_agent_binary : Callable[[int], bool]
        Whether a process's program is one of the agent binaries.

    Returns
    -------
    dict[int, str]
        ``lody``, ``agent`` or ``work`` for each process. A process whose
        parent has gone, or is outside the unit, is ``work``.
    """
    lody = {main_pid}
    if supervised:
        lody |= {pid for pid, parent in parents.items() if parent == main_pid}
    workers = lody - {main_pid} if supervised else lody

    def tier(pid: int) -> str:
        """Name the tier of one process.

        Returns
        -------
        str
            "lody", "agent" or "work".
        """
        if pid in lody:
            return "lody"
        parent = parents[pid]
        if parent in workers:
            return "agent"
        if parents.get(parent) in workers and runs_agent_binary(pid):
            return "agent"
        return "work"

    return {pid: tier(pid) for pid in parents}


def stat_fields(proc_root: Path, pid: int) -> list[str] | None:
    """Read the fields of a process's status line after its command name.

    Returns
    -------
    list[str] | None
        The fields from the state on, or None once the process has exited.
    """
    try:
        text = (proc_root / str(pid) / "stat").read_text(
            encoding="utf-8", errors="replace"
        )
    except OSError:
        return None
    # The command name is parenthesised and may itself hold spaces or brackets.
    return text.rpartition(")")[2].split()


def parent_of(proc_root: Path, pid: int) -> int | None:
    """Read a process's parent.

    Returns
    -------
    int | None
        The parent, or None once the process has exited.
    """
    fields = stat_fields(proc_root, pid)
    return None if fields is None else int(fields[1])


def start_of(proc_root: Path, pid: int) -> str | None:
    """Read when a process started, which tells a reused PID apart.

    Returns
    -------
    str | None
        The start time in clock ticks, or None once the process has exited.
    """
    fields = stat_fields(proc_root, pid)
    return None if fields is None else fields[19]


def group_parents(proc_root: Path, group: Path) -> dict[int, int]:
    """Map every process in a control group and its subgroups to its parent.

    Returns
    -------
    dict[int, int]
        Each process still running, with its parent.
    """
    parents: dict[int, int] = {}
    for members in group.rglob("cgroup.procs"):
        try:
            pids = members.read_text(encoding="ascii").split()
        except OSError:
            continue
        for pid in map(int, pids):
            parent = parent_of(proc_root, pid)
            if parent is not None:
                parents[pid] = parent
    return parents


def is_supervised(proc_root: Path, main_pid: int) -> bool:
    """Report whether the unit's main process is Lody's supervisor.

    Returns
    -------
    bool
        True when its arguments name the supervising subcommand.
    """
    try:
        command = (proc_root / str(main_pid) / "cmdline").read_bytes()
    except OSError:
        return False
    return SUPERVISOR_ARGUMENT in command.split(b"\0")


def runs_from(proc_root: Path, pid: int, directory: Path) -> bool:
    """Report whether a process's program lies under a directory.

    Returns
    -------
    bool
        False as well when the program cannot be read. A program replaced while
        it runs still counts: the link keeps its path.
    """
    try:
        program = (proc_root / str(pid) / "exe").readlink()
    except OSError:
        return False
    return program.is_relative_to(directory)


def unit_processes(options: Options) -> tuple[int, dict[int, int]]:
    """Ask the user manager for the unit and read its processes.

    Returns
    -------
    tuple[int, dict[int, int]]
        The main process, or 0 when the unit is not running, and each process
        with its parent.
    """
    command = ["systemctl", "--user", "show", options.unit]
    command.append("--property=MainPID,ControlGroup")
    # The arguments are fixed but for the unit name the owner configured, and
    # systemctl is found on the service's own PATH.
    shown = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true]
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    properties = dict(line.partition("=")[::2] for line in shown.splitlines())
    main_pid = int(properties.get("MainPID") or 0)
    group = properties.get("ControlGroup", "").lstrip("/")
    if not main_pid or not group:
        return 0, {}
    return main_pid, group_parents(options.proc_root, options.cgroup_root / group)


def set_score(options: Options, pid: int, tier: str, result: Pass) -> None:
    """Move one process to its tier's score, if the direction is allowed."""
    path = options.proc_root / str(pid) / "oom_score_adj"
    target = options.scores[tier]
    try:
        current = int(path.read_text(encoding="ascii"))
        adopting = tier == "lody" and options.adopt_lody and current != target
        raising = tier != "lody" and current < target
        # The one score the service takes back: its own, on an agent that it
        # raised as work before the agent had exec'd.
        start = start_of(options.proc_root, pid)
        correcting = (
            tier == "agent"
            and current == options.scores["work"]
            and current > target
            and start is not None
            and result.raised.get(pid) == start
        )
        # Once the process is an agent the raise is spent: a work score it gets
        # later is somebody else's.
        if tier == "agent" and not correcting:
            result.raised.pop(pid, None)
        if not (adopting or raising or correcting):
            return
        path.write_text(f"{target}\n", encoding="ascii")
    except (FileNotFoundError, ProcessLookupError):
        return
    except OSError:
        result.refused += 1
        return
    if tier == "work" and start is not None:
        result.raised[pid] = start
    elif correcting:
        del result.raised[pid]
    result.changed[tier] = result.changed.get(tier, 0) + 1


def run_pass(options: Options, raised: dict[int, str]) -> Pass:
    """Tier the unit's processes once, updating what was raised as work.

    Returns
    -------
    Pass
        What the pass changed and what was refused.
    """
    for pid, start in list(raised.items()):
        if start_of(options.proc_root, pid) != start:
            del raised[pid]
    result = Pass(raised=raised)
    main_pid, parents = unit_processes(options)
    if main_pid not in parents:
        return result
    supervised = is_supervised(options.proc_root, main_pid)
    # The kernel names a program by its resolved path.
    binaries = options.agent_binaries.resolve()
    tiers = classify(
        parents,
        main_pid=main_pid,
        supervised=supervised,
        runs_agent_binary=lambda pid: runs_from(options.proc_root, pid, binaries),
    )
    for pid, tier in tiers.items():
        # The one-off step ends with its memory, so it must raise nothing.
        if tier == "lody" or not options.adopt_lody:
            set_score(options, pid, tier, result)
    return result


def report(result: Pass) -> None:
    """Log counts, never command lines, for a pass that did or missed something."""
    if result.changed:
        counts = ", ".join(
            f"{count} {tier}" for tier, count in sorted(result.changed.items())
        )
        print(f"rescored {counts}", flush=True)
    if result.refused:
        print(f"refused {result.refused}", file=sys.stderr, flush=True)


def parse(argv: list[str]) -> Options:
    """Read the command line.

    Returns
    -------
    Options
        The settings of this run.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--unit", default="lody-daemon.service")
    parser.add_argument("--lody-score", type=int, default=100)
    parser.add_argument("--agent-score", type=int, default=300)
    parser.add_argument("--work-score", type=int, default=800)
    parser.add_argument(
        "--agent-binaries", type=Path, default=Path("~/.lody/agent-binaries")
    )
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--adopt-lody", action="store_true")
    parser.add_argument("--proc-root", type=Path, default=Path("/proc"))
    parser.add_argument("--cgroup-root", type=Path, default=Path("/sys/fs/cgroup"))
    args = parser.parse_args(argv)
    if args.adopt_lody and not args.once:
        parser.error("--adopt-lody needs --once: the service never moves Lody")
    return Options(
        unit=args.unit,
        scores={
            "lody": args.lody_score,
            "agent": args.agent_score,
            "work": args.work_score,
        },
        interval=args.interval,
        once=args.once,
        adopt_lody=args.adopt_lody,
        proc_root=args.proc_root,
        cgroup_root=args.cgroup_root,
        agent_binaries=args.agent_binaries.expanduser(),
    )


def main(argv: list[str]) -> int:
    """Tier once, or until stopped.

    Returns
    -------
    int
        1 when a single pass had a write refused, otherwise 0.
    """
    options = parse(argv)
    if options.once:
        result = run_pass(options, {})
        report(result)
        return 1 if result.refused else 0
    raised: dict[int, str] = {}
    while True:
        try:
            report(run_pass(options, raised))
        except (OSError, subprocess.SubprocessError) as error:
            # The manager may be busy or reloading; the next pass retries.
            print(f"pass failed: {type(error).__name__}", file=sys.stderr, flush=True)
        time.sleep(options.interval)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
