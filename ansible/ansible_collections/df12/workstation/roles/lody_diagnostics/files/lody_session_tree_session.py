"""Match local agent processes to a Lody session for ``lody-session-tree``.

The module decides which snapshot rows belong to the requested session, lifts
them to their outermost acp wrapper, and renders each tree. It reads procfs
only; no probe starts a process.
"""

import dataclasses
import os
import time
from pathlib import Path

import lody_session_tree_labels as labels
import lody_session_tree_procs as procs

SECONDS_PER_DAY = 86400
CONNECTORS = ("├── ", "└── ")
LAST_CONNECTOR = CONNECTORS[1]
# An acp wrapper hosts one session per argument vector, so ascending into a
# wrapper that names another session would report a different tree.
ACP_SCRIPTS = ("claude-acp.js", "codex-acp.js")


@dataclasses.dataclass(frozen=True, slots=True)
class HostClock:
    """Clock and page-size facts shared by every rendered process row."""

    uptime: float
    ticks: int
    page_size: int


def session_matches(
    process: procs.Process,
    session_id: str,
    native_id: str,
) -> bool:
    """Report whether this process belongs to the requested Lody session.

    Parameters
    ----------
    process : procs.Process
        Row to test against the session identity.
    session_id : str
        Lody session UUID, which can appear directly in an argument vector.
    native_id : str
        Native agent transcript identifier, or an empty string when unknown.

    Returns
    -------
    bool
        Whether the process names the session in its arguments or rollouts.
    """
    if any(session_id in argument for argument in process.argv):
        return True
    if not native_id or "codex" not in process.name:
        return False
    return _rollout_references(process.pid, native_id)


def _rollout_references(pid: int, native_id: str) -> bool:
    """Report whether an open rollout transcript names the native session.

    Parameters
    ----------
    pid : int
        Process whose open descriptors are inspected.
    native_id : str
        Native agent transcript identifier to look for.

    Returns
    -------
    bool
        Whether a codex rollout descriptor names the native session.
    """
    try:
        descriptors = list((Path("/proc") / str(pid) / "fd").iterdir())
    except OSError:
        return False
    for descriptor in descriptors:
        try:
            target = str(descriptor.readlink())
        except OSError:
            continue
        if "rollout-" in target and native_id in target:
            return True
    return False


def session_candidates(
    processes: dict[int, procs.Process],
    session_id: str,
    native_id: str,
) -> set[int]:
    """Return the PIDs that belong to the session and are local agents.

    Parameters
    ----------
    processes : dict[int, procs.Process]
        Snapshot rows keyed by PID.
    session_id : str
        Lody session UUID to match.
    native_id : str
        Native agent transcript identifier, or an empty string when unknown.

    Returns
    -------
    set[int]
        Matching PIDs, excluding the reporting process itself.
    """
    return {
        pid
        for pid, process in processes.items()
        if pid != os.getpid()
        and session_matches(process, session_id, native_id)
        and _is_agent_process(process)
    }


def _is_agent_process(process: procs.Process) -> bool:
    """Report whether a row names a supported agent runtime or its wrapper.

    Parameters
    ----------
    process : procs.Process
        Row to classify.

    Returns
    -------
    bool
        Whether the row names a supported agent runtime.
    """
    if "codex" in process.name or "claude" in process.name:
        return True
    return any(
        script in argument for script in ACP_SCRIPTS for argument in process.argv
    )


def _is_acp_host(process: procs.Process) -> bool:
    """Report whether a row is an acp wrapper or a codex app-server supervisor.

    Parameters
    ----------
    process : procs.Process
        Candidate parent row.

    Returns
    -------
    bool
        Whether the row is an acp wrapper or a codex app-server supervisor.
    """
    if any(script in argument for script in ACP_SCRIPTS for argument in process.argv):
        return True
    return "codex app-server" in " ".join(process.argv)


def session_roots(
    candidates: set[int],
    processes: dict[int, procs.Process],
    session_id: str,
    native_id: str,
) -> set[int]:
    """Lift candidate PIDs to their outermost matching acp wrapper.

    Parameters
    ----------
    candidates : set[int]
        Matching session processes.
    processes : dict[int, procs.Process]
        Snapshot rows keyed by PID.
    session_id : str
        Lody session UUID to match.
    native_id : str
        Native agent transcript identifier, or an empty string when unknown.

    Returns
    -------
    set[int]
        Roots to render, with any root nested below another removed.
    """
    roots = {
        _outermost_wrapper(pid, processes, session_id, native_id) for pid in candidates
    }
    return {pid for pid in roots if processes[pid].parent not in roots}


def _outermost_wrapper(
    pid: int,
    processes: dict[int, procs.Process],
    session_id: str,
    native_id: str,
) -> int:
    """Ascend through matching acp wrappers to the outermost session host.

    Parameters
    ----------
    pid : int
        Candidate process to lift.
    processes : dict[int, procs.Process]
        Snapshot rows keyed by PID.
    session_id : str
        Lody session UUID to match.
    native_id : str
        Native agent transcript identifier, or an empty string when unknown.

    Returns
    -------
    int
        The outermost wrapper that hosts this same session.
    """
    while processes[pid].parent in processes:
        parent = processes[processes[pid].parent]
        if not _hosts_session(parent, session_id, native_id):
            break
        pid = parent.pid
    return pid


def _hosts_session(
    process: procs.Process,
    session_id: str,
    native_id: str,
) -> bool:
    """Report whether a parent row hosts sessions and names this one.

    Parameters
    ----------
    process : procs.Process
        Candidate parent row.
    session_id : str
        Lody session UUID to match.
    native_id : str
        Native agent transcript identifier, or an empty string when unknown.

    Returns
    -------
    bool
        Whether the row hosts sessions and names this one.
    """
    if not _is_acp_host(process):
        return False
    return session_matches(process, session_id, native_id)


def host_clock() -> HostClock:
    """Read the host uptime and the process-clock conversions.

    Returns
    -------
    HostClock
        Uptime and the two clock constants used to derive a process age.
    """
    uptime = float(
        Path("/proc/uptime").read_text(encoding="utf-8", errors="replace").split()[0]
    )
    return HostClock(uptime, os.sysconf("SC_CLK_TCK"), os.sysconf("SC_PAGE_SIZE"))


def render_tree(
    processes: dict[int, procs.Process],
    roots: set[int],
    clock: HostClock,
) -> None:
    """Print each root process and its descendants as an indented tree.

    Parameters
    ----------
    processes : dict[int, procs.Process]
        Snapshot rows keyed by PID.
    roots : set[int]
        PIDs whose trees are rendered, in ascending order.
    clock : HostClock
        Uptime and clock-conversion facts for process ages.
    """
    renderer = _TreeRenderer(processes, _children_by_parent(processes), clock)
    for root in sorted(roots):
        print(f"Agent tree (parent PID {processes[root].parent} excluded):")
        renderer.render(root)


def _children_by_parent(
    processes: dict[int, procs.Process],
) -> dict[int, list[int]]:
    """Group process identifiers by their parent.

    Parameters
    ----------
    processes : dict[int, procs.Process]
        Snapshot rows keyed by PID.

    Returns
    -------
    dict[int, list[int]]
        Child PIDs keyed by parent PID.
    """
    children: dict[int, list[int]] = {}
    for process in processes.values():
        children.setdefault(process.parent, []).append(process.pid)
    return children


@dataclasses.dataclass(slots=True)
class _TreeRenderer:
    """Render one process tree with box-drawing connectors."""

    processes: dict[int, procs.Process]
    children: dict[int, list[int]]
    clock: HostClock

    def render(self, pid: int, prefix: str = "", connector: str = "") -> None:
        """Print one row, then each of its descendants.

        Parameters
        ----------
        pid : int
            Process to render.
        prefix : str
            Indentation carried down from the ancestors.
        connector : str
            Branch characters for this row, empty at a root.
        """
        process = self.processes[pid]
        age = max(0, int(self.clock.uptime - process.start / self.clock.ticks))
        memory = process.rss * self.clock.page_size / (1024 * 1024)
        print(
            f"{prefix}{connector}{pid} {labels.process_label(process)}"
            f" [{process.state}] age={_duration(age)} rss={memory:.1f}MiB"
            f" threads={process.threads}"
        )
        descendants = sorted(self.children.get(pid, []))
        next_prefix = prefix + _indent(connector)
        for index, child in enumerate(descendants):
            self.render(
                child,
                next_prefix,
                CONNECTORS[int(index == len(descendants) - 1)],
            )


def _duration(age: int) -> str:
    """Format an age in seconds, adding a day count past the first day.

    Parameters
    ----------
    age : int
        Process age in whole seconds.

    Returns
    -------
    str
        ``HH:MM:SS``, prefixed with a day count when the age reaches one.
    """
    duration = time.strftime("%H:%M:%S", time.gmtime(age % SECONDS_PER_DAY))
    if age >= SECONDS_PER_DAY:
        return f"{age // SECONDS_PER_DAY}d {duration}"
    return duration


def _indent(connector: str) -> str:
    """Return the indentation a rendered row contributes to its children.

    Parameters
    ----------
    connector : str
        Branch characters used for the rendered row.

    Returns
    -------
    str
        Spaces below a final child, a vertical rule below another, or nothing.
    """
    if connector == LAST_CONNECTOR:
        return "    "
    return "│   " if connector else ""
