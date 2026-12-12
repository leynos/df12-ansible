"""Socket ownership and process-lifecycle tests for CodeGraph clients.

Run with::

    uv run pytest tests/test_codegraph_launcher_connection.py
"""

from __future__ import annotations

import pathlib
import signal
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest
from agent_tools_fake_systemctl_factory import read_systemctl_calls
from codegraph_launcher_engine_utils import (
    LauncherRunOverrides as _RunOverrides,
)
from codegraph_launcher_engine_utils import (
    configure_engine as _configure_engine,
)
from codegraph_launcher_engine_utils import (
    create_git_repository,
    start_stand_in_engine,
    stop_stand_in_engine,
)
from codegraph_launcher_test_installation import (
    SYSTEMCTL_GATE_DELEGATE_ENV,
    SYSTEMCTL_GATE_RELEASE_ENV,
    SYSTEMCTL_GATE_SNAPSHOT_ENV,
    SYSTEMCTL_GATE_STARTED_ENV,
    pause_fake_systemctl,
)
from codegraph_launcher_test_utils import (
    ENGINE_ATTACH_EVENT,
    ENGINE_START_EVENT,
    JSON_RPC_INPUT,
    LauncherInvocation,
    create_launcher_harness,
    lody_workspace_path,
    read_engine_events,
    run_launcher,
    wait_until,
)

CATEGORY_DAEMON_UNAVAILABLE = "[codegraph-mcp-daemon-unavailable]"
CATEGORY_SOCKET_UNVERIFIED = "[codegraph-mcp-socket-unverified]"
CATEGORY_CONNECTION_LOST = "[codegraph-mcp-connection-lost]"


@pytest.mark.parametrize(
    ("load_state", "active_state"),
    [
        pytest.param("loaded", "inactive", id="inactive"),
        pytest.param("loaded", "failed", id="failed"),
        pytest.param("not-found", "inactive", id="absent"),
    ],
)
def test_unavailable_unit_never_attaches_or_starts_an_engine(
    tmp_path: pathlib.Path,
    load_state: str,
    active_state: str,
) -> None:
    """Inactive, failed and absent units reject a live but unmanaged socket."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(
            harness,
            engine,
            _RunOverrides(load_state=load_state, active_state=active_state),
        )
        before_starts = sum(
            event["event"] == ENGINE_START_EVENT
            for event in read_engine_events(harness)
        )
        result = run_launcher(harness, LauncherInvocation(cwd=repository))
        assert result.returncode != 0, "A client must reject a non-active unit."
        assert CATEGORY_DAEMON_UNAVAILABLE in result.stderr.decode(), (
            "Inactive, failed, and absent units need the stable unavailable category."
        )
        assert "codegraph-engine.service" in result.stderr.decode(), (
            "The failure diagnostic must name the managed service."
        )
        assert not [
            event
            for event in read_engine_events(harness)
            if event["event"] == ENGINE_ATTACH_EVENT
        ], "A client must not attach when the unit is unavailable."
        after_starts = sum(
            event["event"] == ENGINE_START_EVENT
            for event in read_engine_events(harness)
        )
        assert after_starts == before_starts == 1, (
            "Connection attempts must not start a replacement engine."
        )
        assert not harness.tripwire_log.exists(), (
            "Rejected clients must not execute an upstream launcher."
        )
    finally:
        stop_stand_in_engine(engine)


def test_missing_and_stale_sockets_fail_without_retries(tmp_path: pathlib.Path) -> None:
    """A missing socket or stale socket path produces one bounded failure."""
    missing = create_launcher_harness(tmp_path / "missing")
    missing_repository = create_git_repository(
        lody_workspace_path(missing, "workspace")
    )
    result = run_launcher(missing, LauncherInvocation(cwd=missing_repository))
    assert result.returncode != 0, "A missing socket must fail client startup."
    assert CATEGORY_DAEMON_UNAVAILABLE in result.stderr.decode(), (
        "A missing socket must use the stable unavailable category."
    )
    assert "socket" in result.stderr.decode(), (
        "The diagnostic must identify the socket."
    )
    assert read_systemctl_calls(missing.systemctl_log) == [], (
        "A missing socket must fail before service verification."
    )
    assert not missing.tripwire_log.exists(), (
        "A missing socket must not start a client."
    )

    stale = create_launcher_harness(tmp_path / "stale")
    stale_repository = create_git_repository(lody_workspace_path(stale, "workspace"))
    stale_socket = socket.socket(socket.AF_UNIX)
    stale_socket.bind(str(stale.socket))
    stale_socket.close()
    result = run_launcher(stale, LauncherInvocation(cwd=stale_repository))
    assert result.returncode != 0, "A stale socket must fail client startup."
    assert CATEGORY_DAEMON_UNAVAILABLE in result.stderr.decode(), (
        "A stale socket must use the stable unavailable category."
    )
    assert not stale.tripwire_log.exists(), "A stale socket must not start a client."


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param(_RunOverrides(main_pid="99999999"), id="main-pid-mismatch"),
        pytest.param(
            _RunOverrides(control_group="/unmanaged.slice/service"),
            id="cgroup-mismatch",
        ),
    ],
)
def test_unmanaged_peer_identity_is_rejected_before_attach(
    tmp_path: pathlib.Path,
    overrides: _RunOverrides,
) -> None:
    """A matching socket uid alone cannot prove systemd unit ownership."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(harness, engine, overrides)
        result = run_launcher(harness, LauncherInvocation(cwd=repository))
        assert result.returncode != 0, "An unmanaged socket peer must be rejected."
        assert CATEGORY_SOCKET_UNVERIFIED in result.stderr.decode(), (
            "Identity mismatches need the stable socket-unverified category."
        )
        assert str(engine.pid) in result.stderr.decode(), (
            "The socket diagnostic must identify the peer PID."
        )
        assert not [
            event
            for event in read_engine_events(harness)
            if event["event"] == ENGINE_ATTACH_EVENT
        ], "An unverified peer must not receive a workspace attach."
        assert not harness.tripwire_log.exists(), (
            "Peer verification must not execute an upstream launcher."
        )
    finally:
        stop_stand_in_engine(engine)


def test_disconnect_before_unit_verification_is_reported(
    tmp_path: pathlib.Path,
) -> None:
    """A peer that closes immediately is rejected before attach or retry."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness, close_on_connect=True)
    try:
        _configure_engine(harness, engine)
        result = run_launcher(harness, LauncherInvocation(cwd=repository))
        assert result.returncode != 0, "A disconnected peer must fail startup."
        assert CATEGORY_CONNECTION_LOST in result.stderr.decode(), (
            "An early disconnect needs the stable connection-lost category."
        )
        assert len(read_systemctl_calls(harness.systemctl_log)) <= 1, (
            "An early disconnect may race the non-blocking poll, but must not "
            "cause a service-query retry."
        )
        assert not [
            event
            for event in read_engine_events(harness)
            if event["event"] == ENGINE_ATTACH_EVENT
        ], "A peer that disconnects early must not receive an attach frame."
        assert not harness.tripwire_log.exists(), (
            "An early disconnect must not start an upstream client."
        )
    finally:
        stop_stand_in_engine(engine)


def test_signal_during_unit_query_exits_without_attaching(
    tmp_path: pathlib.Path,
) -> None:
    """A pre-attach termination signal prevents workspace registration."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(harness, engine)
        gate = pause_fake_systemctl(harness)
        environment = dict(harness.environment)
        environment.update({
            SYSTEMCTL_GATE_STARTED_ENV: str(gate.entered),
            SYSTEMCTL_GATE_RELEASE_ENV: str(gate.release),
            SYSTEMCTL_GATE_DELEGATE_ENV: str(gate.delegate),
            SYSTEMCTL_GATE_SNAPSHOT_ENV: str(gate.snapshot),
        })
        with subprocess.Popen(
            [str(harness.launcher_path)],
            cwd=repository,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as process:
            try:
                assert wait_until(gate.entered.exists), (
                    "launcher did not reach the managed unit query"
                )
                process.send_signal(signal.SIGTERM)
                gate.release.touch()
                stdout, stderr = process.communicate(timeout=5)
                assert process.returncode == 128 + signal.SIGTERM, (
                    f"signal exit was {process.returncode}: {stderr.decode()}"
                )
                assert stdout == b"", "signal shutdown must leave MCP stdout empty"
                assert not [
                    event
                    for event in read_engine_events(harness)
                    if event["event"] == ENGINE_ATTACH_EVENT
                ], "a client asked to stop must not register its workspace"
            finally:
                gate.release.touch()
                if process.poll() is None:
                    process.terminate()
                    process.communicate(timeout=5)
    finally:
        stop_stand_in_engine(engine)


def test_session_disconnect_never_falls_back_or_reconnects(
    tmp_path: pathlib.Path,
) -> None:
    """A lost established socket ends the client with a stable error category."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness, close_after_attach=True)
    try:
        _configure_engine(harness, engine)
        with subprocess.Popen(
            [str(harness.launcher_path)],
            cwd=repository,
            env=harness.environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as process:
            try:
                assert process.stdin is not None, (
                    "The test client needs a writable stdin."
                )
                process.stdin.write(JSON_RPC_INPUT[: JSON_RPC_INPUT.index(b"\n") + 1])
                process.stdin.flush()
                assert wait_until(lambda: process.poll() is not None), (
                    "launcher did not notice disconnect"
                )
                process.stdin.close()
                process.stdin = None
                stdout, stderr = process.communicate(timeout=5)
                assert process.returncode != 0, (
                    "A lost session must end unsuccessfully."
                )
                assert stdout == b"", (
                    "Disconnect diagnostics must not pollute MCP stdout."
                )
                assert CATEGORY_CONNECTION_LOST in stderr.decode(), (
                    "A lost session needs the stable connection-lost category."
                )
                assert not harness.tripwire_log.exists(), (
                    "A lost session must not trigger fallback startup."
                )
            finally:
                if process.poll() is None:
                    process.terminate()
    finally:
        stop_stand_in_engine(engine)


def test_concurrent_launches_while_down_create_no_engine_processes(
    tmp_path: pathlib.Path,
) -> None:
    """Many down-state startups fail locally without any process promotion."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repositories = [
        create_git_repository(lody_workspace_path(harness, f"workspace {index}"))
        for index in range(4)
    ]
    with ThreadPoolExecutor(max_workers=len(repositories)) as executor:
        results = list(
            executor.map(
                lambda repository: run_launcher(
                    harness, LauncherInvocation(cwd=repository)
                ),
                repositories,
            )
        )
    assert all(result.returncode != 0 for result in results), (
        "Every client must fail while the managed daemon is down."
    )
    assert all(
        CATEGORY_DAEMON_UNAVAILABLE in result.stderr.decode() for result in results
    ), "Every down-state client must report daemon unavailability."
    assert not harness.event_log.exists(), (
        "Down-state clients must not start an engine."
    )
    assert read_systemctl_calls(harness.systemctl_log) == [], (
        "Down-state clients must not start or inspect the service."
    )
    assert not harness.tripwire_log.exists(), (
        "Down-state clients must not run a delegate."
    )


def test_concurrent_clients_share_one_engine_and_keep_worktree_scopes(
    tmp_path: pathlib.Path,
) -> None:
    """Concurrent worktrees attach to one PID without widening their roots."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repositories = [
        create_git_repository(lody_workspace_path(harness, f"workspace {index}"))
        for index in range(4)
    ]
    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(harness, engine)
        with ThreadPoolExecutor(max_workers=len(repositories)) as executor:
            results = list(
                executor.map(
                    lambda repository: run_launcher(
                        harness, LauncherInvocation(cwd=repository)
                    ),
                    repositories,
                )
            )
        assert all(result.returncode == 0 for result in results), (
            "Clients must connect while the managed daemon is active."
        )
        events = read_engine_events(harness)
        starts = [event for event in events if event["event"] == ENGINE_START_EVENT]
        attaches = [event for event in events if event["event"] == ENGINE_ATTACH_EVENT]
        assert len(starts) == 1, "Concurrent clients must share one engine process."
        assert starts[0]["pid"] == engine.pid, (
            "The configured service PID must own the engine."
        )
        assert {event["pid"] for event in attaches} == {engine.pid}, (
            "Every workspace attach must use the shared managed engine."
        )
        assert {event["workspace"] for event in attaches} == {
            str(repository) for repository in repositories
        }, "Each client must attach only its own worktree root."
        assert not harness.tripwire_log.exists(), (
            "Managed connections must not use a delegate."
        )
    finally:
        stop_stand_in_engine(engine)
