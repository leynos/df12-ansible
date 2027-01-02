"""Concurrent-writer coverage for the mcp_cli registry transaction."""

import collections.abc as cabc
import contextlib
import fcntl
import json
import os
import select
import subprocess
import sys
import typing as typ
from pathlib import Path
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_lock,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ANSIBLE_IMPORT_ROOT = REPO_ROOT / "ansible"
# A guard against a hang and nothing else: the lock, the first-attempt signal
# and the exit all wait on the scheduler, so on a loaded machine any tight limit
# fails a transaction that is correct.
_HANG_GUARD_SECONDS = 120

_WORKER_SCRIPT = r"""
import json
import os
import sys
import time
from pathlib import Path

collection_parent, registry_path, lock_path, writer_name, signal_fd, patience = (
    sys.argv[1:]
)
sys.path.insert(0, collection_parent)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_lock,
    registry_transaction,
    registry_types,
)
original_attempt = registry_lock._try_acquire_exclusive_lock
has_signalled = False

def signal_after_first_attempt(descriptor):
    global has_signalled
    acquired = original_attempt(descriptor)
    if not has_signalled:
        os.write(int(signal_fd), b"attempted-lock\n")
        has_signalled = True
    return acquired

registry_lock._try_acquire_exclusive_lock = signal_after_first_attempt
transaction = registry_types.RegistryTransaction(
    registry_path=Path(registry_path),
    lock_path=Path(lock_path),
    max_bytes=1048576,
    mode=0o600,
    lock_timeout_seconds=float(patience),
    timing=registry_types.LockTimingDependencies(
        monotonic_clock=time.monotonic,
        sleeper=time.sleep,
    ),
)
print(json.dumps(registry_transaction.update_registry(
    transaction,
    {writer_name: {"command": writer_name}},
), sort_keys=True))
"""


def _writer_command(
    path: Path,
    lock_path: Path,
    writer_name: str,
    signal_fd: int,
) -> list[str]:
    """Return a worker command that hooks its first production lock attempt."""
    return [
        sys.executable,
        "-c",
        _WORKER_SCRIPT,
        str(ANSIBLE_IMPORT_ROOT),
        str(path),
        str(lock_path),
        writer_name,
        str(signal_fd),
        str(_HANG_GUARD_SECONDS),
    ]


def _read_attempt_signal(
    events: typ.BinaryIO,
    writer: subprocess.Popen[str],
    writer_name: str,
) -> None:
    """Require one bounded first-attempt signal from a worker-local hook."""
    ready, _, _ = select.select([events], [], [], _HANG_GUARD_SECONDS)
    if not ready:
        stderr = (
            writer.stderr.read()
            if writer.poll() is not None and writer.stderr is not None
            else "<writer still running>"
        )
        pytest.fail(
            f"{writer_name} did not attempt the production lock within "
            f"{_HANG_GUARD_SECONDS}s; stderr={stderr!r}"
        )
    event = events.readline()
    if event != b"attempted-lock\n":
        stderr = writer.stderr.read() if writer.stderr is not None else "<no stderr>"
        pytest.fail(
            f"{writer_name} must signal its first production lock attempt, "
            f"got {event!r}; stderr={stderr!r}"
        )


@contextlib.contextmanager
def _started_writer(
    path: Path,
    lock_path: Path,
    writer_name: str,
) -> cabc.Iterator[tuple[subprocess.Popen[str], typ.BinaryIO]]:
    """Run one worker with a bounded first-attempt event stream."""
    event_read, event_write = os.pipe()
    try:
        with subprocess.Popen(
            _writer_command(path, lock_path, writer_name, event_write),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            pass_fds=(event_write,),
        ) as writer:
            os.close(event_write)
            event_write = -1
            with os.fdopen(event_read, "rb") as events:
                event_read = -1
                try:
                    yield writer, events
                finally:
                    _terminate_if_running(writer)
    finally:
        if event_read != -1:
            os.close(event_read)
        if event_write != -1:
            os.close(event_write)


def _terminate_if_running(writer: subprocess.Popen[str]) -> None:
    """Bound cleanup for a worker blocked while the parent holds its lock."""
    if writer.poll() is None:
        writer.terminate()
        try:
            writer.communicate(timeout=_HANG_GUARD_SECONDS)
        except subprocess.TimeoutExpired:
            writer.kill()
            writer.communicate()


def _finish_writer(
    writer: subprocess.Popen[str],
    writer_name: str,
    *,
    timeout: float = _HANG_GUARD_SECONDS,
) -> tuple[str, str]:
    """Return the writer's output, failing with its name if it never exits."""
    try:
        return writer.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as error:
        writer.kill()
        _, stderr = writer.communicate()
        msg = f"{writer_name} did not finish within {timeout}s; stderr={stderr!r}"
        raise AssertionError(msg) from error


@contextlib.contextmanager
def _locked_registry_writers(
    registry_helper: ModuleType,
    path: Path,
    lock_path: Path,
) -> cabc.Iterator[
    tuple[
        tuple[subprocess.Popen[str], typ.BinaryIO],
        tuple[subprocess.Popen[str], typ.BinaryIO],
        cabc.Callable[[], None],
    ]
]:
    """Hold the production lock while two workers reach their first attempt."""
    descriptor: int | None = registry_lock._open_private_lock(lock_path)
    assert descriptor is not None, (
        "opening the production lock must return a descriptor"
    )
    fcntl.flock(descriptor, fcntl.LOCK_EX)

    def release_parent_lock() -> None:
        """Release the parent-held lock at most once."""
        nonlocal descriptor
        if descriptor is not None:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)
            descriptor = None

    with contextlib.ExitStack() as writer_contexts:
        try:
            writer_a = writer_contexts.enter_context(
                _started_writer(path, lock_path, "writer-a")
            )
            writer_b = writer_contexts.enter_context(
                _started_writer(path, lock_path, "writer-b")
            )
            yield writer_a, writer_b, release_parent_lock
        finally:
            release_parent_lock()


def test_mcp_cli_transaction_preserves_concurrent_writer_data(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Concurrent writers serialize and retain each other's unowned registry data."""
    path = tmp_path / "servers.json"
    path.write_text(
        json.dumps({
            "serverAuth": {"provider": "bearer"},
            "mcpServers": {"operator": {"url": "https://operator.invalid/mcp"}},
        }),
        encoding="utf-8",
    )
    lock_path = path.with_suffix(path.suffix + ".lock")
    with _locked_registry_writers(registry_helper, path, lock_path) as (
        writer_a,
        writer_b,
        release_parent_lock,
    ):
        for (writer, events), writer_name in zip(
            (writer_a, writer_b),
            ("writer-a", "writer-b"),
            strict=True,
        ):
            _read_attempt_signal(events, writer, writer_name)

        release_parent_lock()
        results = [
            _finish_writer(writer, writer_name)
            for (writer, _), writer_name in zip(
                (writer_a, writer_b), ("writer-a", "writer-b"), strict=True
            )
        ]

        assert [writer.returncode for writer, _ in (writer_a, writer_b)] == [0, 0], (
            f"both locked writers must complete successfully: {results!r}"
        )

    merged = json.loads(path.read_text(encoding="utf-8"))
    assert merged["serverAuth"] == {"provider": "bearer"}, (
        "concurrent transactions must retain unrelated top-level data"
    )
    assert set(merged["mcpServers"]) == {"operator", "writer-a", "writer-b"}, (
        "later transactions must reread and retain the earlier writer's server"
    )


def test_a_writer_that_never_finishes_is_named_with_its_standard_error() -> None:
    """A hang is reported as one, with what the writer had said."""
    script = (
        "import sys, time\n"
        "print('stuck here', file=sys.stderr, flush=True)\n"
        "print('ready', flush=True)\n"
        "time.sleep(3600)\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as writer:
        try:
            assert writer.stdout is not None, "the writer has no output pipe"
            ready, _, _ = select.select([writer.stdout], [], [], _HANG_GUARD_SECONDS)
            assert ready, f"the writer said nothing within {_HANG_GUARD_SECONDS}s"
            assert writer.stdout.readline() == "ready\n", "the writer did not start"
            with pytest.raises(AssertionError, match="stuck here") as failure:
                _finish_writer(writer, "writer-x", timeout=0.1)
            assert writer.returncode is not None, "the writer was left running"
        finally:
            # Leaving the block waits for the writer, however long it runs.
            _terminate_if_running(writer)
    assert "writer-x did not finish" in str(failure.value), failure.value
