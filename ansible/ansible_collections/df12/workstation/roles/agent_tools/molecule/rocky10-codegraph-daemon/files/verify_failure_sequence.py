#!/usr/bin/python3
"""Exercise managed CodeGraph recovery and process ownership in Molecule.

The script runs inside the disposable Rocky 10 systemd container. Client
processes execute as the owner in transient ``systemd-run --user`` services
below a synthetic Lody slice of the owner's user manager, while the stand-in
engine runs only in the system unit ``codegraph-engine.service`` as the
dedicated ``codegraph`` user. Run this script as root: engine control belongs
to the system manager.
"""

from __future__ import annotations

import pathlib
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import sys
from itertools import starmap

from codegraph_fixture_clients import (
    LAUNCHER,
    SIMULATION_SLICE,
    collect_client_result,
    send_request,
    start_client,
    stop_clients,
)
from codegraph_fixture_diagnostics import diagnostics
from codegraph_fixture_down_state import (
    _restore_service_restart_policy,
    _verify_down_startup,
)
from codegraph_fixture_observation import verify_active_engine
from codegraph_fixture_ownership import verify_client_ownership
from codegraph_fixture_processes import (
    active_service,
    assert_no_owner_serve_process,
    engine_processes,
    processes_in_slice,
)
from codegraph_fixture_repositories import seeded_repositories
from codegraph_fixture_support import START_EVENT, event_count, read_events
from codegraph_fixture_systemd import (
    SERVICE,
    SYSTEMCTL_TIMEOUT_SECONDS,
    run_command,
    runtime_environment,
    unit_properties,
    wait_for,
)

ATTACH_EVENT = "attach"
CONNECTION_LOST = b"[codegraph-mcp-connection-lost]"


def _verify_active_clients(
    repositories: tuple[pathlib.Path, ...],
) -> tuple[list[tuple[str, subprocess.Popen[bytes]]], int]:
    """Prove concurrent clients share the service engine and retain ownership.

    Returns
    -------
    tuple[list[tuple[str, subprocess.Popen[bytes]]], int]
        Active client processes and the verified managed engine PID.
    """
    engine_pid = verify_active_engine()
    _wait_for_engine_start_record(engine_pid)
    starts_before = event_count(START_EVENT)
    clients: list[tuple[str, subprocess.Popen[bytes]]] = []
    try:
        clients.extend(_start_concurrent_clients(repositories))
        _verify_client_attaches(clients, repositories[:3], engine_pid)
        _verify_shared_process_ownership(clients, engine_pid, starts_before)
    except BaseException:
        stop_clients(clients)
        raise
    return clients, engine_pid


def _wait_for_engine_start_record(engine_pid: int) -> None:
    """Wait until the fixture logs the verified MainPID's listener startup."""
    wait_for(
        lambda: any(
            event.get("event") == START_EVENT and event.get("pid") == engine_pid
            for event in read_events()
        ),
        f"start record for managed engine PID {engine_pid}",
    )


def _start_concurrent_clients(
    repositories: tuple[pathlib.Path, ...],
) -> list[tuple[str, subprocess.Popen[bytes]]]:
    """Start three clients from independent checked-out worktrees.

    Returns
    -------
    list[tuple[str, subprocess.Popen[bytes]]]
        Transient unit names and their open MCP client processes.
    """
    return list(starmap(start_client, enumerate(repositories[:3])))


def _expected_worktree_roots(repositories: tuple[pathlib.Path, ...]) -> set[str]:
    """Resolve fixture repositories through the standard Git executable.

    Returns
    -------
    set[str]
        Canonical Git worktree roots for every fixture path.
    """
    return {
        str(
            pathlib.Path(
                run_command(
                    [
                        "/usr/bin/git",
                        "-C",
                        str(repository),
                        "rev-parse",
                        "--show-toplevel",
                    ],
                    # Git refuses another UID's repository as "dubious
                    # ownership", so root must ask as the owner.
                    as_owner=True,
                )
                .stdout.decode("utf-8")
                .strip()
            ).resolve()
        )
        for repository in repositories
    }


def _verify_client_attaches(
    clients: list[tuple[str, subprocess.Popen[bytes]]],
    repositories: tuple[pathlib.Path, ...],
    engine_pid: int,
) -> None:
    """Require concurrent clients to attach the correct roots to one PID."""
    wait_for(lambda: event_count(ATTACH_EVENT) >= len(clients), "client attaches")
    _send_client_requests(clients)
    attaches = _recent_attach_events(len(clients))
    _assert_attach_engine_pid(attaches, engine_pid)
    _assert_attach_worktree_roots(attaches, repositories)


def _send_client_requests(
    clients: list[tuple[str, subprocess.Popen[bytes]]],
) -> None:
    """Send one probe request through every connected MCP client."""
    for index, (_unit, process) in enumerate(clients, start=1):
        send_request(process, index)


def _recent_attach_events(count: int) -> list[dict[str, object]]:
    """Return the most recent *count* attach records from the fixture log.

    Returns
    -------
    list[dict[str, object]]
        Most recently recorded attach events.
    """
    attaches = [event for event in read_events() if event.get("event") == ATTACH_EVENT]
    return attaches[-count:]


def _assert_attach_engine_pid(
    attaches: list[dict[str, object]], expected_pid: int
) -> None:
    """Require all new attach events to identify the managed engine PID.

    Raises
    ------
    RuntimeError
        If attach records name an unexpected engine process.
    """
    actual_pids = {event.get("pid") for event in attaches}
    if actual_pids != {expected_pid}:
        message = f"clients did not share MainPID {expected_pid}: {attaches!r}"
        raise RuntimeError(message)


def _assert_attach_worktree_roots(
    attaches: list[dict[str, object]], repositories: tuple[pathlib.Path, ...]
) -> None:
    """Require attach events to name exactly the fixture's worktree roots.

    Raises
    ------
    RuntimeError
        If attach records do not match the expected worktree roots.
    """
    actual_roots = {event.get("workspace") for event in attaches}
    if actual_roots != _expected_worktree_roots(repositories):
        message = f"clients attached unexpected worktree roots: {attaches!r}"
        raise RuntimeError(message)


def _verify_shared_process_ownership(
    clients: list[tuple[str, subprocess.Popen[bytes]]],
    engine_pid: int,
    starts_before: int,
) -> None:
    """Require clients and the sole engine to retain their managed cgroups.

    Raises
    ------
    RuntimeError
        If a concurrent client starts another engine or escapes its service.
    """
    if event_count(START_EVENT) != starts_before:
        message = "concurrent MCP clients started a second resident engine"
        raise RuntimeError(message)
    verify_client_ownership([unit for unit, _process in clients])
    if verify_active_engine() != engine_pid:
        message = "the managed engine PID changed during concurrent client use"
        raise RuntimeError(message)


def _verify_disconnect_and_recovery(
    clients: list[tuple[str, subprocess.Popen[bytes]]], old_engine_pid: int
) -> None:
    """Prove disconnects do not spawn replacements and managed restart recovers."""
    _assert_clients_are_still_active(clients)
    starts_before_stop = event_count(START_EVENT)
    run_command(["systemctl", "stop", SERVICE])
    _require_client_disconnect_diagnostics(clients)
    _assert_stopped_engine_left_no_unmanaged_processes(
        old_engine_pid, starts_before_stop
    )
    assert_no_owner_serve_process("after the managed engine stopped")
    _restart_managed_service(old_engine_pid, starts_before_stop)


def _assert_clients_are_still_active(
    clients: list[tuple[str, subprocess.Popen[bytes]]],
) -> None:
    """Ensure disconnect checks begin with live clients and open MCP sessions.

    Raises
    ------
    RuntimeError
        If a client exits before the managed daemon is stopped.
    """
    for unit, process in clients:
        status = process.poll()
        if status is not None:
            message = f"client {unit} exited before daemon loss with status {status}"
            raise RuntimeError(message)


def _require_client_disconnect_diagnostics(
    clients: list[tuple[str, subprocess.Popen[bytes]]],
) -> None:
    """Require each client to exit with the stable loss diagnostic.

    Raises
    ------
    RuntimeError
        If a client exits without the connection-loss category.
    """
    for unit, process in clients:
        # Keep stdin open so only socket EOF can trigger this expected exit.
        _stdout, stderr = collect_client_result(
            unit,
            process,
            expected_status=1,
            close_stdin=False,
        )
        if CONNECTION_LOST not in stderr:
            message = (
                f"client {unit} lost its engine without the stable category: {stderr!r}"
            )
            raise RuntimeError(message)


def _assert_stopped_engine_left_no_unmanaged_processes(
    old_engine_pid: int, starts_before_stop: int
) -> None:
    """Require disconnect handling to leave no promoted engine or client.

    Raises
    ------
    RuntimeError
        If disconnect handling starts a replacement or leaves a process alive.
    """
    wait_for(
        lambda: unit_properties(SERVICE).get("ActiveState") in {"inactive", "failed"},
        f"{SERVICE} to stop after disconnect",
    )
    if event_count(START_EVENT) != starts_before_stop:
        message = "disconnecting clients caused an unmanaged engine replacement"
        raise RuntimeError(message)
    if old_engine_pid in engine_processes():
        message = f"stopped engine process {old_engine_pid} remains alive"
        raise RuntimeError(message)
    if processes_in_slice(SIMULATION_SLICE):
        message = "disconnected clients remain in the Lody simulation slice"
        raise RuntimeError(message)


def _restart_managed_service(old_engine_pid: int, starts_before_stop: int) -> None:
    """Restart the unit and verify one fresh managed engine is serving.

    Raises
    ------
    RuntimeError
        If recovery does not create exactly one fresh managed engine.
    """
    run_command(["systemctl", "reset-failed", SERVICE], check=False)
    run_command(["systemctl", "start", SERVICE])
    wait_for(
        lambda: unit_properties(SERVICE).get("ActiveState") == "active",
        "daemon recovery",
    )
    recovered_pid = verify_active_engine()
    _wait_for_engine_start_record(recovered_pid)
    if recovered_pid == old_engine_pid:
        message = "managed daemon recovery reused the stopped engine process"
        raise RuntimeError(message)
    if event_count(START_EVENT) != starts_before_stop + 1:
        message = "managed recovery did not create exactly one resident engine"
        raise RuntimeError(message)


def main() -> int:
    """Run the isolated daemon failure, sharing, and recovery sequence.

    Returns
    -------
    int
        Zero when systemd-owned recovery and process ownership both pass.

    Raises
    ------
    RuntimeError
        If the daemon lifecycle or process ownership assertions fail.

    Examples
    --------
    Run inside the CodeGraph daemon Molecule scenario after convergence::

        /usr/local/bin/verify-codegraph-failure-sequence
    """
    environment = runtime_environment()
    if not LAUNCHER.is_file():
        message = f"managed launcher is missing: {LAUNCHER}"
        raise RuntimeError(message)
    if not LAUNCHER.stat().st_mode & 0o111:
        message = f"managed launcher is not executable: {LAUNCHER}"
        raise RuntimeError(message)
    # A previous interrupted run may have left the fixture-only Restart=no
    # override behind. Remove it before requiring the converged unit to be up.
    _restore_service_restart_policy()
    repositories = seeded_repositories()
    active_service()
    clients: list[tuple[str, subprocess.Popen[bytes]]] = []
    try:
        _verify_down_startup(repositories)
        _restore_service_restart_policy()
        run_command(["systemctl", "start", SERVICE])
        wait_for(
            lambda: unit_properties(SERVICE).get("ActiveState") == "active",
            "daemon start",
        )
        clients, engine_pid = _verify_active_clients(repositories)
        _verify_disconnect_and_recovery(clients, engine_pid)
        return 0
    finally:
        stop_clients(clients)
        _restore_service_restart_policy()
        if unit_properties(SERVICE).get("ActiveState") != "active":
            subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed systemctl argv never invokes a shell.
                ["/usr/bin/systemctl", "start", SERVICE],
                check=False,
                env=environment,
                timeout=SYSTEMCTL_TIMEOUT_SECONDS,
                shell=False,
            )


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"[codegraph-fixture-failure-sequence] {error}", file=sys.stderr)
        # Guest state is gone once the container is destroyed, so the CI log
        # is the only place this evidence survives.
        print(diagnostics(), file=sys.stderr)
        raise SystemExit(1) from error
