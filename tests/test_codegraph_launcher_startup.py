"""Startup race tests for the managed CodeGraph client.

Run with::

    uv run pytest tests/test_codegraph_launcher_startup.py
"""

from __future__ import annotations

import json
import pathlib
import subprocess

from agent_tools_fake_systemctl_factory import read_systemctl_calls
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
    FakeSystemctlGate,
    pause_fake_systemctl,
)
from codegraph_launcher_test_utils import (
    ENGINE_ATTACH_EVENT,
    ENGINE_CONNECTION_EVENT,
    ENGINE_START_EVENT,
    LauncherHarness,
    LauncherInvocation,
    create_launcher_harness,
    lody_workspace_path,
    read_engine_events,
    run_launcher,
    wait_until,
)

CATEGORY_CONNECTION_LOST = "[codegraph-mcp-connection-lost]"
LAUNCHER_QUERY_RELEASE_ERROR = "launcher did not exit after systemd query release"


def test_daemon_loss_during_unit_query_is_rejected_before_attach(
    tmp_path: pathlib.Path,
) -> None:
    """An engine lost during systemd verification cannot pass a stale snapshot."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    engine = start_stand_in_engine(harness)
    gate: FakeSystemctlGate | None = None
    try:
        _configure_engine(harness, engine)
        gate = pause_fake_systemctl(harness)
        status, stdout, stderr = _stop_engine_during_unit_query(
            harness,
            repository,
            engine,
            gate,
        )
        _assert_loss_during_verification(harness, status, stdout, stderr)
    finally:
        if gate is not None:
            gate.release.touch()
        stop_stand_in_engine(engine)


def _stop_engine_during_unit_query(
    harness: LauncherHarness,
    repository: pathlib.Path,
    engine: subprocess.Popen[bytes],
    gate: FakeSystemctlGate,
) -> tuple[int, bytes, bytes]:
    """Stop the connected daemon while the fake systemd query is paused."""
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
            _assert_captured_active_unit(harness, gate, engine.pid)
            stop_stand_in_engine(engine)
            gate.release.touch()
            stdout, stderr = process.communicate(timeout=5)
            status = process.returncode
            if status is None:
                raise AssertionError(LAUNCHER_QUERY_RELEASE_ERROR)
            return status, stdout, stderr
        finally:
            gate.release.touch()
            if process.poll() is None:
                process.terminate()
                process.communicate(timeout=5)


def _assert_captured_active_unit(
    harness: LauncherHarness,
    gate: FakeSystemctlGate,
    expected_pid: int,
) -> None:
    """Require the paused query to return the captured active service snapshot."""
    payload = json.loads(gate.snapshot.read_text(encoding="ascii"))
    captured_stdout = bytes.fromhex(payload["stdout"]).decode("ascii")
    captured_properties = dict(
        line.split("=", 1) for line in captured_stdout.splitlines() if "=" in line
    )
    assert payload["returncode"] == 0, "the pre-stop unit query must succeed"
    assert captured_properties.get("ActiveState") == "active", (
        "the paused fake manager must retain its pre-stop active state"
    )
    assert captured_properties.get("MainPID") == str(expected_pid), (
        "the paused query must return the connected engine PID captured before stop"
    )
    assert captured_properties.get("ControlGroup", "/").startswith("/"), (
        "the paused query must retain the connected engine's unit cgroup"
    )
    assert len(read_systemctl_calls(harness.systemctl_log)) == 1, (
        "the paused identity check must capture exactly one systemd response"
    )


def _assert_loss_during_verification(
    harness: LauncherHarness,
    status: int,
    stdout: bytes,
    stderr: bytes,
) -> None:
    """Assert daemon loss fails before attach, retry, fallback, or output."""
    diagnostic = stderr.decode()
    assert status != 0, "a daemon that exits during identity verification must fail"
    assert CATEGORY_CONNECTION_LOST in diagnostic, (
        "daemon loss during verification must report a disconnect diagnostic; "
        f"got {diagnostic!r}"
    )
    assert "codegraph-engine.service" in diagnostic, (
        "the diagnostic must identify the unavailable managed service"
    )
    assert stdout == b"", "failed startup must leave MCP stdout empty"
    _assert_connection_was_not_attached(harness)
    assert len(read_systemctl_calls(harness.systemctl_log)) == 1, (
        "the launcher must not retry systemd verification or reconnect"
    )
    assert not harness.tripwire_log.exists(), (
        "daemon loss must not execute the upstream client or native engine"
    )


def _assert_connection_was_not_attached(harness: LauncherHarness) -> None:
    """Require one original connection and no workspace or replacement start."""
    events = read_engine_events(harness)
    connections = [
        event for event in events if event["event"] == ENGINE_CONNECTION_EVENT
    ]
    assert len(connections) == 1, "the client must make exactly one socket connection"
    attaches = [event for event in events if event["event"] == ENGINE_ATTACH_EVENT]
    assert not attaches, "the disconnected engine must not receive a workspace attach"
    starts = [event for event in events if event["event"] == ENGINE_START_EVENT]
    assert len(starts) == 1, "daemon loss must not start a replacement engine"


def test_helper_import_ignores_a_shadowing_installed_package(
    tmp_path: pathlib.Path,
) -> None:
    """The managed helper package wins over an earlier site-package name."""
    harness = create_launcher_harness(tmp_path / "fixture")
    repository = create_git_repository(lody_workspace_path(harness, "workspace"))
    shadow_directory = harness.root / "shadow-site-packages"
    shadow_package = shadow_directory / "codegraph_mcp"
    shadow_package.mkdir(parents=True)
    shadow_marker = harness.root / "shadow-package-imported"
    (shadow_package / "__init__.py").write_text(
        "from pathlib import Path\n"
        f"Path({str(shadow_marker)!r}).touch()\n"
        "raise RuntimeError('shadowed package was imported')\n",
        encoding="utf-8",
    )
    source = harness.launcher_path.read_text(encoding="utf-8")
    setup_marker = "_MODULE_PARENT = pathlib.Path(__file__).resolve().parent\n"
    assert setup_marker in source, (
        "the launcher setup line moved; update the shadow-injection anchor"
    )
    source = source.replace(
        setup_marker,
        setup_marker + f"sys.path.insert(0, {str(shadow_directory)!r})\n",
        1,
    )
    harness.launcher_path.write_text(source, encoding="utf-8")

    engine = start_stand_in_engine(harness)
    try:
        _configure_engine(harness, engine)
        result = run_launcher(harness, LauncherInvocation(cwd=repository))
        assert result.returncode == 0, result.stderr.decode()
        assert not shadow_marker.exists(), (
            "an installed package with the same name must not shadow managed helpers"
        )
    finally:
        stop_stand_in_engine(engine)
