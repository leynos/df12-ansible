"""Exercise client failure behaviour while the managed engine is down."""

from __future__ import annotations

import pathlib
from concurrent.futures import ThreadPoolExecutor

from codegraph_fixture_clients import run_down_client
from codegraph_fixture_ownership import SIMULATION_SLICE
from codegraph_fixture_processes import assert_no_owner_serve_process
from codegraph_fixture_support import (
    START_EVENT,
    assert_down_startup_left_no_processes,
    event_count,
)
from codegraph_fixture_systemd import (
    SERVICE,
    SOCKET_PATH,
    run_command,
    unit_properties,
    wait_for,
)

# A system-manager drop-in: the engine is no longer a user unit, so the
# fixture can only disable its restart policy as root.
FAILURE_OVERRIDE = pathlib.Path(
    "/etc/systemd/system/codegraph-engine.service.d/zz-codegraph-fixture.conf"
)


def _assert_down_startup_left_no_processes(starts_before: int) -> None:
    """Require failed client starts to leave no engine, socket, or slice PID."""
    assert_down_startup_left_no_processes(starts_before, SOCKET_PATH, SIMULATION_SLICE)
    assert_no_owner_serve_process("after the simulated engine outage")


def _fail_managed_service() -> None:
    """Disable restart, kill the fixture engine, and await the failed unit.

    Raises
    ------
    RuntimeError
        If the fixture cannot disable restart before killing the service.
    """
    FAILURE_OVERRIDE.write_text("[Service]\nRestart=no\n", encoding="ascii")
    run_command(["systemctl", "daemon-reload"])
    restart_policy = unit_properties(SERVICE).get("Restart")
    if restart_policy != "no":
        message = (
            f"failure fixture did not disable automatic restart: "
            f"Restart={restart_policy!r}"
        )
        raise RuntimeError(message)
    run_command(["systemctl", "kill", "--signal=SIGKILL", SERVICE])
    wait_for(
        lambda: unit_properties(SERVICE).get("ActiveState") == "failed",
        f"{SERVICE} to fail without an automatic restart",
    )


def _restore_service_restart_policy() -> None:
    """Remove the fixture-only crash policy and make the service startable.

    ``reset-failed`` also clears the unit's start-rate counter, which the
    managed ``StartLimitBurst`` would otherwise exhaust across repeated runs.
    """
    FAILURE_OVERRIDE.unlink(missing_ok=True)
    run_command(["systemctl", "daemon-reload"])
    run_command(["systemctl", "reset-failed", SERVICE], check=False)


def _run_down_client_attempts(repositories: tuple[pathlib.Path, ...]) -> None:
    """Run concurrent client launches and require each to fail cleanly."""
    with ThreadPoolExecutor(max_workers=len(repositories)) as executor:
        down_clients = [
            executor.submit(run_down_client, index, repository)
            for index, repository in enumerate(repositories)
        ]
        for client in down_clients:
            client.result()


def _verify_down_startup(repositories: tuple[pathlib.Path, ...]) -> None:
    """Prove concurrent starts cannot promote clients after a unit failure."""
    _fail_managed_service()
    starts_before = event_count(START_EVENT)
    _run_down_client_attempts(repositories)
    _assert_down_startup_left_no_processes(starts_before)
