"""Verify transient CodeGraph client process and cgroup ownership."""

from __future__ import annotations

import pathlib

from codegraph_fixture_processes import cgroup_for, processes_in_slice
from codegraph_fixture_systemd import (
    OWNER_HOME,
    Properties,
    unit_properties,
    wait_for,
)

SIMULATION_SLICE = "lody-codegraph-simulation.slice"
# Derived rather than repeated: the scenario changes the owner identity in
# several places at once, and a stale copy here would reject every client with
# a misleading "not the guarded launcher" error.
LAUNCHER_ARGUMENT = str(OWNER_HOME / ".local/bin/codegraph-mcp").encode()


def _assert_client_unit_ownership(unit: str) -> int:
    """Verify one transient unit contains only its managed launcher.

    Returns
    -------
    int
        Main PID of the verified guarded client.
    """
    properties = client_properties(unit)
    pid = int(properties["MainPID"])
    control_group = properties.get("ControlGroup", "")
    _assert_pid_in_client_unit(unit, pid, control_group)
    _assert_guarded_launcher(unit, pid)
    _assert_only_pid_in_cgroup(unit, pid, control_group)
    return pid


def _assert_guarded_launcher(unit: str, pid: int) -> None:
    """Require the transient service's main process to run the guard.

    Raises
    ------
    RuntimeError
        If the main process command line does not name the managed launcher.
    """
    command_line = pathlib.Path(f"/proc/{pid}/cmdline").read_bytes()
    if LAUNCHER_ARGUMENT not in command_line:
        message = (
            f"service {unit} main process is not the guarded launcher: {command_line!r}"
        )
        raise RuntimeError(message)


def _assert_only_pid_in_cgroup(unit: str, pid: int, control_group: str) -> None:
    """Require the thin-client cgroup to contain no engine or indexer child.

    Raises
    ------
    RuntimeError
        If an engine or other unexpected process shares the thin-client cgroup.
    """
    process_file = (
        pathlib.Path("/sys/fs/cgroup") / control_group.lstrip("/") / "cgroup.procs"
    )
    cgroup_processes = {
        int(line) for line in process_file.read_text(encoding="ascii").splitlines()
    }
    if cgroup_processes != {pid}:
        message = f"service {unit} contains unexpected processes: {cgroup_processes}"
        raise RuntimeError(message)


def _assert_pid_in_client_unit(unit: str, pid: int, control_group: str) -> None:
    """Require the transient unit's main PID to match its cgroup path.

    Raises
    ------
    RuntimeError
        If the main PID is outside its reported cgroup.
    """
    if not control_group.startswith("/") or cgroup_for(pid) != control_group:
        message = f"client PID {pid} escaped its transient service {unit}"
        raise RuntimeError(message)


def _command_lines(pids: set[int]) -> dict[int, bytes]:
    """Read available command lines for PIDs under ownership review.

    Returns
    -------
    dict[int, bytes]
        Process IDs mapped to their available raw command lines.
    """
    return {
        pid: pathlib.Path(f"/proc/{pid}/cmdline").read_bytes()
        for pid in sorted(pids)
        if pathlib.Path(f"/proc/{pid}/cmdline").exists()
    }


def client_properties(unit: str) -> Properties:
    """Wait until a transient client service has an active main process.

    Parameters
    ----------
    unit
        Transient `.service` unit name created for one test client.

    Returns
    -------
    Properties
        Active unit properties including its main PID and cgroup.
    """
    result: Properties = {}

    def is_active() -> bool:
        """Return whether this unit has a nonzero main process.

        Returns
        -------
        bool
            Whether systemd reports an active service with a main PID.
        """
        nonlocal result
        result = unit_properties(unit, user_scope=True)
        return (
            result.get("ActiveState") == "active"
            and result.get("MainPID", "").isdigit()
            and result["MainPID"] != "0"
        )

    wait_for(is_active, f"transient client service {unit}")
    return result


def verify_client_ownership(units: list[str]) -> None:
    """Require each simulation service to contain only its guarded launcher.

    Parameters
    ----------
    units
        Active transient client service names.

    Raises
    ------
    RuntimeError
        If a client escapes its unit or the simulated Lody slice contains an
        unexpected process.
    """
    expected_pids = {_assert_client_unit_ownership(unit) for unit in units}
    actual_pids = processes_in_slice(SIMULATION_SLICE)
    if actual_pids != expected_pids:
        commands = _command_lines(actual_pids)
        message = (
            f"Lody simulation slice contains processes beyond its thin clients: "
            f"expected={sorted(expected_pids)}, actual={commands!r}"
        )
        raise RuntimeError(message)
