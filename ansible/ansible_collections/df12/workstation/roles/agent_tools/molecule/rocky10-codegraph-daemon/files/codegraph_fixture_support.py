"""Small process and cgroup probes shared by the CodeGraph fixture verifier."""

from __future__ import annotations

import json
import pathlib
import socket
import typing as typ

from codegraph_fixture_processes import engine_processes, processes_in_slice
from codegraph_fixture_systemd import SERVICE, unit_properties

# Under the engine home rather than `/run/codegraph`: the runtime directory is
# removed whenever the unit stops, which would reset the start counters this
# verifier compares across stop and start cycles.
EVENTS = pathlib.Path("/var/lib/codegraph/fixture-events.jsonl")
type Event = dict[str, object]
START_EVENT = "start"


def read_events() -> list[Event]:
    """Read the stand-in engine's append-only event log.

    Returns
    -------
    list[Event]
        Parsed engine start, attach, and disconnect records.
    """
    try:
        lines = EVENTS.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    return [typ.cast("Event", json.loads(line)) for line in lines]


def event_count(name: str) -> int:
    """Count engine events with one event name.

    Parameters
    ----------
    name
        Event discriminator from the fixture server.

    Returns
    -------
    int
        Number of matching records observed so far.
    """
    return sum(event.get("event") == name for event in read_events())


def assert_down_startup_left_no_processes(
    starts_before: int,
    socket_path: pathlib.Path,
    simulation_slice: str,
) -> None:
    """Require failed clients to leave no engine, socket, or slice PID.

    Parameters
    ----------
    starts_before
        Number of fixture engine starts recorded before down-state launches.
    socket_path
        Managed socket that must have no listener after rejected launches.
    simulation_slice
        Transient Lody simulation slice that must contain no client process.

    """
    _assert_no_new_engine_starts(starts_before)
    _assert_no_engine_processes()
    _assert_no_socket_listener(socket_path)
    _assert_empty_simulation_slice(simulation_slice)


def _assert_no_new_engine_starts(starts_before: int) -> None:
    """Reject a new engine start recorded while the service was down.

    Raises
    ------
    RuntimeError
        If startup attempts created a new engine while the unit was down.
    """
    starts = [event for event in read_events() if event.get("event") == START_EVENT]
    if len(starts) != starts_before:
        message = (
            "failed MCP startups overlapped an unexpected engine start: "
            f"before={starts_before}, after={len(starts)}, starts={starts!r}, "
            f"service={unit_properties(SERVICE)!r}"
        )
        raise RuntimeError(message)


def _assert_no_engine_processes() -> None:
    """Require that failed MCP startups left no CodeGraph engine process.

    Raises
    ------
    RuntimeError
        If a fixture engine process remains after failed client startup.
    """
    surviving_engines = engine_processes()
    if surviving_engines:
        message = (
            f"engine processes survived while service was down: {surviving_engines}"
        )
        raise RuntimeError(message)


def _assert_no_socket_listener(socket_path: pathlib.Path) -> None:
    """Require the failed startups to leave the managed socket unclaimed.

    Raises
    ------
    RuntimeError
        If a process accepts connections at the managed socket.
    """
    if _socket_has_listener(socket_path):
        message = f"a CodeGraph process still listens at {socket_path}"
        raise RuntimeError(message)


def _assert_empty_simulation_slice(simulation_slice: str) -> None:
    """Require no client process to remain in the Lody simulation slice.

    Raises
    ------
    RuntimeError
        If the simulated slice still contains a process.
    """
    if processes_in_slice(simulation_slice):
        message = "failed MCP starts left processes in the Lody simulation slice"
        raise RuntimeError(message)


def _socket_has_listener(socket_path: pathlib.Path) -> bool:
    """Check whether a process accepts clients on the managed socket.

    Returns
    -------
    bool
        Whether a connection probe succeeds.
    """
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(0.2)
    try:
        probe.connect(str(socket_path))
    except OSError:
        return False
    finally:
        probe.close()
    return True
