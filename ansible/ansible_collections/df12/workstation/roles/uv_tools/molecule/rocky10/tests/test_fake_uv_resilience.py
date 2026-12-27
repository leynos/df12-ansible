"""Failure-injection and concurrency tests for the fake-uv fixture."""

from __future__ import annotations

import fcntl
import json
import logging
import operator
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fake_uv_helpers import (
    HANG_TIMEOUT_SECS,
    FakeUvModule,
    _tool_name_st,
    _tool_text,
    apply_operation,
    assert_tool_files_match_state,
    isolated,
    run_threaded_targets,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

FAKE_UV_PATH = Path(__file__).resolve().parents[1] / "files" / "fake-uv.py"


def _subprocess_env(tmp_path: Path, **overrides: str) -> dict[str, str]:
    """Build a fake uv environment isolated to ``tmp_path``."""
    return {
        **{
            key: value
            for key, value in os.environ.items()
            if not key.startswith("UV_FAKE_")
        },
        "UV_FAKE_LOG": str(tmp_path / "commands.jsonl"),
        "UV_FAKE_STATE": str(tmp_path / "state.json"),
        "UV_FAKE_TOOL_DIR": str(tmp_path / "bin"),
        "UV_FAKE_TOOL_ROOT": str(tmp_path / "tools"),
        **overrides,
    }


def test_fail_cmd_forces_named_subcommand_failure(tmp_path: Path) -> None:
    """Fail only the requested fake uv subcommand."""
    env = {
        **os.environ,
        "UV_FAKE_FAIL_CMD": "list",
        "UV_FAKE_LOG": str(tmp_path / "commands.jsonl"),
        "UV_FAKE_STATE": str(tmp_path / "state.json"),
        "UV_FAKE_TOOL_DIR": str(tmp_path / "bin"),
    }

    result = subprocess.run(
        [sys.executable, str(FAKE_UV_PATH), "tool", "list"],
        check=False,
        env=env,
        text=True,
        capture_output=True,
        timeout=HANG_TIMEOUT_SECS,
    )

    assert result.returncode == 86
    assert "fake uv forced list failure" in result.stderr


def test_corrupt_state_is_moved_aside_on_next_read(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Recover from malformed state by replacing it with a fresh mapping."""
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(fake_uv, "STATE_PATH", state_path)
    state_path.write_text("{not valid json\n", encoding="utf-8")

    fake_uv._locked_state_update(lambda state: state.update({"ruff": "1.0.0"}) or True)

    assert fake_uv._read_installed_tools() == {"ruff": "1.0.0"}
    assert state_path.with_suffix(".corrupt").read_text(encoding="utf-8") == (
        "{not valid json\n"
    )


def test_locked_state_update_times_out_when_lock_is_contended(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Expose lock contention as a timeout instead of waiting indefinitely."""
    state_path = tmp_path / "state.json"
    lock_path = state_path.with_suffix(".lock")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(fake_uv, "STATE_PATH", state_path)
    monkeypatch.setenv("UV_FAKE_LOCK_TIMEOUT_SECS", "0.1")

    fd = os.open(str(lock_path), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fake_uv.fcntl.flock(fd, fake_uv.fcntl.LOCK_EX | fake_uv.fcntl.LOCK_NB)
        with pytest.raises(TimeoutError, match="Could not acquire lock"):
            fake_uv._locked_state_update(
                lambda state: state.update({"ruff": "1"}) or True
            )
    finally:
        fake_uv.fcntl.flock(fd, fake_uv.fcntl.LOCK_UN)
        os.close(fd)


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(["tool", "install"], id="install-without-target"),
        pytest.param(["tool", "uninstall"], id="uninstall-without-target"),
        pytest.param(["tool", "list", "extra"], id="list-with-extra-argument"),
    ],
)
def test_unsupported_invocation_is_rejected(tmp_path: Path, command: list[str]) -> None:
    """Reject malformed invocations without creating state or tool files."""
    state_path = tmp_path / "state.json"
    tool_dir = tmp_path / "bin"

    result = subprocess.run(
        [sys.executable, str(FAKE_UV_PATH), *command],
        check=False,
        env=_subprocess_env(tmp_path),
        text=True,
        capture_output=True,
        timeout=HANG_TIMEOUT_SECS,
    )

    assert result.returncode == 2, (
        f"expected status 2 for {command}, got {result.returncode}; "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "unsupported fake uv invocation" in result.stderr, result.stderr
    assert not state_path.exists(), "unsupported invocations must not create state"
    assert not tool_dir.exists(), "unsupported invocations must not create tools"


@pytest.mark.parametrize(
    ("command", "seed_state"),
    [
        pytest.param(["tool", "list"], False, id="list"),
        pytest.param(["tool", "install", "ruff"], False, id="install"),
        pytest.param(["tool", "uninstall", "ruff"], True, id="uninstall"),
    ],
)
def test_lock_timeout_at_cli_boundary_reports_retryable_failure(
    fake_uv: FakeUvModule,
    tmp_path: Path,
    command: list[str],
    seed_state: bool,
) -> None:
    """Report one ERROR record and status 75 when the state lock is held."""
    state_path = tmp_path / "state.json"
    tool_dir = tmp_path / "bin"
    seeded_state = json.dumps({"ruff": "1.0.0"})
    if seed_state:
        state_path.write_text(seeded_state, encoding="utf-8")

    env = _subprocess_env(tmp_path, UV_FAKE_LOCK_TIMEOUT_SECS="0.1")

    lock_path = state_path.with_suffix(".lock")
    lock_fd = os.open(str(lock_path), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [sys.executable, str(FAKE_UV_PATH), *command],
            check=False,
            env=env,
            text=True,
            capture_output=True,
            timeout=HANG_TIMEOUT_SECS,
        )
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

    subcommand = command[1]
    assert fake_uv.LOCK_TIMEOUT_EXIT_CODE == 75, "the fixture should use EX_TEMPFAIL"
    assert result.returncode == 75, (
        f"expected status 75 for {subcommand}, got {result.returncode}; "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert f"fake uv tool {subcommand} failed:" in result.stderr, result.stderr
    error_records = [line for line in result.stderr.splitlines() if " ERROR " in line]
    assert len(error_records) == 1, f"expected one ERROR record, got {error_records!r}"
    assert "Traceback" not in result.stderr, result.stderr
    assert "ruff" not in result.stderr, "diagnostics should not leak tool arguments"
    if seed_state:
        assert state_path.read_text(encoding="utf-8") == seeded_state, (
            "a failed lock must not modify the seeded state"
        )
    else:
        assert not state_path.exists(), "a failed lock must not create state"
    assert not tool_dir.exists(), "a failed lock must not create tool files"


def test_corrupt_state_hook_timeout_after_install_reports_completed_operation(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Report a corruption-hook timeout that follows a completed install."""
    message = "Could not acquire lock on state file within 0.1s"

    def run(state_path: Path) -> int:
        """Install a tool, then time out in the corruption hook."""
        monkeypatch.setenv("UV_FAKE_LOG", str(state_path.parent / "commands.jsonl"))
        monkeypatch.setattr(fake_uv.sys, "argv", ["fake-uv", "tool", "install", "ruff"])

        def time_out() -> None:
            """Simulate the corruption hook failing to take the lock."""
            raise fake_uv.LockTimeoutError(message)

        monkeypatch.setattr(fake_uv, "_corrupt_state_if_requested", time_out)
        with caplog.at_level(logging.ERROR, logger="fake_uv"):
            exit_code = fake_uv.main()

        state = json.loads(state_path.read_text(encoding="utf-8"))
        assert state == {"ruff": "1.0.0"}, state
        assert (state_path.parent / "tools/ruff/uv-receipt.toml").is_file(), (
            "the completed install should leave a receipt"
        )
        assert (state_path.parent / "bin/ruff").is_file(), (
            "the completed install should leave a shim"
        )
        return exit_code

    exit_code = isolated(fake_uv, run)

    assert exit_code == fake_uv.LOCK_TIMEOUT_EXIT_CODE, exit_code
    error_records = [
        record for record in caplog.records if record.levelno == logging.ERROR
    ]
    assert len(error_records) == 1, f"expected one ERROR record, got {error_records!r}"
    log_message = error_records[0].getMessage()
    expected_phase = (
        "after the main operation completed, while checking state corruption"
    )
    assert "install" in log_message, log_message
    assert expected_phase in log_message, log_message
    assert "Could not acquire lock" in log_message, log_message
    captured = capsys.readouterr()
    assert "fake uv tool install failed:" in captured.err, captured.err
    assert message in captured.err, captured.err


def test_non_lock_timeout_propagates_unchanged(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Let a TimeoutError outside lock acquisition keep its original path."""
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tmp_path / "tools")
    monkeypatch.setattr(fake_uv.sys, "argv", ["fake-uv", "tool", "install", "ruff"])
    monkeypatch.setenv("UV_FAKE_LOG", str(tmp_path / "commands.jsonl"))
    message = "filesystem operation timed out"

    def fail_write(_tools: dict[str, str]) -> None:
        """Simulate a timeout while publishing the state file."""
        raise TimeoutError(message)

    monkeypatch.setattr(fake_uv, "_write_installed_tools", fail_write)

    with pytest.raises(TimeoutError, match=message) as excinfo:
        fake_uv.main()

    assert not isinstance(excinfo.value, fake_uv.LockTimeoutError), (
        "a non-lock timeout must not be reported as a lock timeout"
    )


def test_locked_state_update_honours_configured_lock_delay(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Apply the configured fake lock delay after a state update."""
    sleep_calls: list[float] = []
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setenv("UV_FAKE_LOCK_DELAY_SECS", "0.25")
    monkeypatch.setattr(fake_uv.time, "sleep", sleep_calls.append)

    fake_uv._locked_state_update(lambda state: state.update({"ruff": "1.0.0"}) or True)

    assert fake_uv._read_installed_tools() == {"ruff": "1.0.0"}
    assert sleep_calls == [0.25]


def test_uninstall_propagates_environment_deletion_failure(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep recorded state when removing a tool environment fails."""
    state_path = tmp_path / "state.json"
    tool_root = tmp_path / "tools"
    environment = tool_root / "ruff"
    environment.mkdir(parents=True)
    monkeypatch.setattr(fake_uv, "STATE_PATH", state_path)
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tool_root)
    fake_uv._write_installed_tools({"ruff": "1.0.0"})

    def fail_deletion(path: Path) -> None:
        """Simulate a filesystem error while deleting the environment."""
        assert path == environment
        message = "simulated deletion failure"
        raise OSError(message)

    monkeypatch.setattr(fake_uv.shutil, "rmtree", fail_deletion)

    with pytest.raises(OSError, match="simulated deletion failure"):
        fake_uv._uninstall_tool("ruff")

    assert fake_uv._read_installed_tools() == {"ruff": "1.0.0"}


def test_run_threaded_targets_reraises_fatal_worker_exception() -> None:
    """Propagate fatal worker exceptions instead of converting them to asserts."""

    def interrupt() -> None:
        """Raise a fatal exception from a worker thread."""
        raise KeyboardInterrupt("stop")

    with pytest.raises(KeyboardInterrupt, match="stop"):
        run_threaded_targets([interrupt])


def test_concurrent_install_and_uninstall_keep_state_consistent(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Exercise mixed concurrent mutations without corrupting state."""
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tmp_path / "tools")
    fake_uv._write_installed_tools({"remove-0": "1.0.0", "remove-1": "1.0.0"})

    def install(name: str) -> None:
        """Install the named tool through the fake."""
        fake_uv._install_tool(["tool", "install", name])

    def uninstall(name: str) -> None:
        """Remove the named tool from the recorded state."""
        fake_uv._uninstall_tool(name)

    run_threaded_targets([
        *(
            lambda tool_name=f"install-{index}": install(tool_name)
            for index in range(5)
        ),
        *(
            lambda tool_name=f"remove-{index}": uninstall(tool_name)
            for index in range(2)
        ),
    ])
    assert fake_uv._read_installed_tools() == {
        **{f"install-{index}": "1.0.0" for index in range(5)},
    }, "the recorded state should contain every concurrently installed tool"
    for index in range(5):
        tool_name = f"install-{index}"
        receipt_path = tmp_path / f"tools/{tool_name}/uv-receipt.toml"
        assert receipt_path.is_file(), f"{tool_name} should create {receipt_path}"
    for index in range(2):
        tool_name = f"remove-{index}"
        environment = tmp_path / f"tools/{tool_name}"
        assert not environment.exists(), f"{tool_name} should remove {environment}"


def test_overlapping_install_and_uninstall_keep_receipt_consistent(
    fake_uv: FakeUvModule,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keep one tool's receipt consistent when install and uninstall overlap."""
    monkeypatch.setattr(fake_uv, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fake_uv, "TOOL_DIR", tmp_path / "bin")
    monkeypatch.setattr(fake_uv, "TOOL_ROOT", tmp_path / "tools")
    receipt_started = threading.Event()
    release_receipt = threading.Event()
    original_write_receipt = fake_uv._write_tool_receipt

    def delayed_write_receipt(tool_name: str, target: str) -> None:
        """Hold installation at its receipt write until the test releases it."""
        receipt_started.set()
        release_receipt.wait(timeout=HANG_TIMEOUT_SECS)
        original_write_receipt(tool_name, target)

    monkeypatch.setattr(fake_uv, "_write_tool_receipt", delayed_write_receipt)
    install_thread = threading.Thread(
        target=fake_uv._install_tool,
        args=(["tool", "install", "overlap"],),
    )
    uninstall_thread = threading.Thread(
        target=fake_uv._uninstall_tool,
        args=("overlap",),
    )

    install_thread.start()
    assert receipt_started.wait(timeout=HANG_TIMEOUT_SECS), (
        "install did not reach its receipt write"
    )
    uninstall_thread.start()
    uninstall_thread.join(timeout=0.2)
    assert uninstall_thread.is_alive(), "uninstall did not wait for the install lock"
    release_receipt.set()
    install_thread.join(timeout=HANG_TIMEOUT_SECS)
    uninstall_thread.join(timeout=HANG_TIMEOUT_SECS)

    assert not install_thread.is_alive(), "install did not complete"
    assert not uninstall_thread.is_alive(), "uninstall did not complete"
    assert "overlap" not in fake_uv._read_installed_tools()
    assert not (tmp_path / "tools/overlap/uv-receipt.toml").exists()


@given(
    entries=st.lists(
        st.tuples(_tool_text, _tool_text),
        min_size=2,
        max_size=8,
        unique_by=operator.itemgetter(0),
    )
)
@settings(
    max_examples=25,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_prop_concurrent_locked_updates_lose_no_writes(
    fake_uv: FakeUvModule, entries: list[tuple[str, str]]
) -> None:
    """Confirm no write is lost when concurrent _locked_state_update calls race."""

    def run(_state_path: Path) -> None:
        """Apply concurrent fake uv state updates."""
        run_threaded_targets([
            lambda key=key, value=value: fake_uv._locked_state_update(
                lambda state: state.update({key: value}) or True
            )
            for key, value in entries
        ])

        result = fake_uv._read_installed_tools()
        expected = dict(entries)
        assert result == expected

    isolated(fake_uv, run)


@given(
    operations=st.lists(
        st.tuples(st.sampled_from(("install", "uninstall")), _tool_name_st),
        min_size=5,
        max_size=20,
        unique_by=operator.itemgetter(1),
    )
)
@settings(
    max_examples=25,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_prop_parallel_tool_mutations_match_independent_sequential_outcome(
    fake_uv: FakeUvModule, operations: list[tuple[str, str]]
) -> None:
    """Stress independent install/uninstall operations under concurrent locking."""

    def run(_state_path: Path) -> None:
        """Apply independent operations concurrently and compare with the oracle."""
        # Seed every uninstall target first so the concurrent uninstalls have
        # real state, receipts and shims to remove.
        seed = [
            ("install", name) for action, name in operations if action == "uninstall"
        ]
        for operation in seed:
            apply_operation(fake_uv, operation)
        run_threaded_targets([
            lambda operation=operation: apply_operation(fake_uv, operation)
            for operation in operations
        ])
        assert_tool_files_match_state(fake_uv, [*seed, *operations])

    isolated(fake_uv, run)


@given(
    operations=st.lists(
        st.tuples(st.sampled_from(("install", "uninstall")), _tool_name_st),
        min_size=1,
        max_size=30,
    )
)
@settings(
    max_examples=25,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_prop_repeated_install_uninstall_sequences_leave_consistent_files(
    fake_uv: FakeUvModule, operations: list[tuple[str, str]]
) -> None:
    """Keep state, receipts and shims aligned across repeated tool names."""

    def run(_state_path: Path) -> None:
        """Apply the sequence in order and compare every artefact to the oracle."""
        for operation in operations:
            apply_operation(fake_uv, operation)
        assert_tool_files_match_state(fake_uv, operations)

    isolated(fake_uv, run)
