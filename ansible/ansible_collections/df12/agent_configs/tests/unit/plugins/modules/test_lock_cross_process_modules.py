"""Run concurrent structured-file module transactions in separate processes.

`test_file_lock_cross_process.py` proves the lock helper serializes processes.
This module proves the same end to end: several real ``json_file`` or
``toml_file`` runs, started together, must all survive each other's atomic
replacement of the shared document.

The publication gate makes that overlap deterministic instead of a timing
guess. Each writer is held immediately before its atomic replacement until
every peer the lock allows has either blocked on the sibling lock (the locked
run) or reached the gate (the unlocked control). A negative control then
removes the lock and asserts the same harness loses a key, so a passing run
cannot be explained by operations that never overlapped.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import json
import multiprocessing
import queue
import time
import tomllib
import typing as typ
import unittest.mock as mock  # ruff: ignore[manual-from-import] - module alias required by .rules/python-typing.md.
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
    config_module_lock,
    file_mode,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    json_file,
    toml_file,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    _ModuleEntryPoint,
    run_module,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from multiprocessing.queues import Queue
    from multiprocessing.synchronize import Barrier, Event

WRITERS = 4
# Bounded, not timing-critical: a lock regression shows up as missing
# contention reports rather than an indefinite hang.
SETUP_TIMEOUT = 60.0
JOIN_TIMEOUT = 60.0


@dataclasses.dataclass(frozen=True, slots=True)
class _Case:
    """One structured-file module and the document shape it manages."""

    module: _ModuleEntryPoint
    filename: str
    document: str
    key_template: str
    reader: cabc.Callable[[str], dict[str, typ.Any]]


@dataclasses.dataclass(frozen=True, slots=True)
class _Transaction:
    """One module transaction to run in a child process."""

    case: _Case
    path: str
    key: str
    barrier: Barrier
    arrived: Queue
    contended: Queue
    results: Queue
    publish_gate: Event
    unlocked: bool


@dataclasses.dataclass(frozen=True, slots=True)
class _Run:
    """What one concurrent run observed."""

    keys: list[str]
    blocked: list[str]
    exitcodes: list[int | None]
    payloads: list[typ.Any]
    published: dict[str, typ.Any]


_JSON_CASE = _Case(
    module=json_file,
    filename="settings.json",
    document=json.dumps({"env": {"seed": "kept"}}),
    key_template="env.w{index}",
    reader=json.loads,
)

_TOML_CASE = _Case(
    module=toml_file,
    filename="config.toml",
    document='[env]\nseed = "kept"\n',
    key_template="env.W{index}",
    reader=tomllib.loads,
)


@contextlib.contextmanager
def _unlocked_transaction(
    _path: str, **_kwargs: object
) -> cabc.Iterator[config_lock.LockReport]:
    """Stand in for the lock when the control run must lose an update."""
    yield config_lock.LockReport(outcome="unlocked", wait_ms=0)


def _run_key_transaction(transaction: _Transaction) -> None:
    """Run one module transaction once every sibling process is ready."""
    real_flock = fcntl.flock
    real_write = file_mode.atomic_write_text

    def gate_publication(target: str, content: str) -> None:
        """Hold the replacement until every peer the lock allows arrives."""
        transaction.arrived.put(transaction.key)
        transaction.publish_gate.wait(timeout=SETUP_TIMEOUT)
        real_write(target, content)

    def report_contention(fd: int, operation: int) -> None:
        """Record the acquisition that had to wait for the current holder."""
        try:
            real_flock(fd, operation)
        except BlockingIOError:
            if operation == fcntl.LOCK_EX | fcntl.LOCK_NB:
                transaction.contended.put(transaction.key)
            raise

    # Every patch belongs to the child; the parent's copies stay untouched.
    with contextlib.ExitStack() as patches:
        patches.enter_context(
            mock.patch.object(file_mode, "atomic_write_text", gate_publication)
        )
        patches.enter_context(
            mock.patch.object(config_lock.fcntl, "flock", report_contention)
        )
        if transaction.unlocked:
            patches.enter_context(
                mock.patch.object(
                    config_module_lock, "file_lock", _unlocked_transaction
                )
            )
        transaction.barrier.wait(timeout=10)
        try:
            payload = run_module(
                transaction.case.module,
                {
                    "path": transaction.path,
                    "key": transaction.key,
                    "value": transaction.key,
                },
            )
        except BaseException as exc:
            transaction.results.put(f"{type(exc).__name__}: {exc}")
            raise
        transaction.results.put(payload)


def _collect(channel: Queue, expected: int) -> list[typ.Any]:
    """Read up to ``expected`` items within one bounded deadline."""
    deadline = time.monotonic() + SETUP_TIMEOUT
    items: list[typ.Any] = []
    while len(items) < expected:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            items.append(channel.get(timeout=remaining))
        except queue.Empty:
            break
    return items


def _stop(process: multiprocessing.Process) -> None:
    """Stop one child and reap it, escalating to a kill when it survives."""
    if not process.is_alive():
        return
    process.terminate()
    process.join(timeout=JOIN_TIMEOUT)
    if process.is_alive():
        process.kill()
        process.join(timeout=JOIN_TIMEOUT)


def _reap(processes: list[multiprocessing.Process]) -> None:
    """Clean up every child started for one concurrent run."""
    for process in processes:
        _stop(process)


def _run_concurrently(case: _Case, tmp_path: Path, *, unlocked: bool = False) -> _Run:
    """Run every writer once and return what the run observed."""
    path = tmp_path / case.filename
    path.write_text(case.document)
    keys = [case.key_template.format(index=index) for index in range(WRITERS)]
    context = multiprocessing.get_context("fork")
    barrier = context.Barrier(WRITERS)
    arrived = context.Queue()
    contended = context.Queue()
    results = context.Queue()
    publish_gate = context.Event()
    processes = [
        context.Process(
            target=_run_key_transaction,
            args=(
                _Transaction(
                    case=case,
                    path=str(path),
                    key=key,
                    barrier=barrier,
                    arrived=arrived,
                    contended=contended,
                    results=results,
                    publish_gate=publish_gate,
                    unlocked=unlocked,
                ),
            ),
        )
        for key in keys
    ]
    # A locked run lets exactly one writer reach publication; each peer then
    # blocks on the lock. The unlocked control lets every writer reach it.
    expected_arrivals = WRITERS if unlocked else 1
    try:
        for process in processes:
            process.start()
        arrivals = _collect(arrived, expected_arrivals)
        blocked = [] if unlocked else _collect(contended, WRITERS - 1)
        assert len(arrivals) == expected_arrivals, (
            "the publication gate should hold every writer the lock allows"
        )
        publish_gate.set()
        for process in processes:
            process.join(timeout=JOIN_TIMEOUT)
        payloads = _collect(results, WRITERS)
        exitcodes = [process.exitcode for process in processes]
    finally:
        publish_gate.set()
        _reap(processes)
        for channel in (arrived, contended, results):
            channel.close()
            channel.join_thread()

    return _Run(
        keys=keys,
        blocked=blocked,
        exitcodes=exitcodes,
        payloads=payloads,
        published=case.reader(path.read_text())["env"],
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(_JSON_CASE, id="json"),
        pytest.param(_TOML_CASE, id="toml"),
    ],
)
def test_concurrent_module_transactions_all_persist(
    tmp_path: Path, case: _Case
) -> None:
    """Every concurrent module transaction keeps its own key."""
    run = _run_concurrently(case, tmp_path)

    assert run.exitcodes == [0] * WRITERS, (
        "each locked module transaction should finish"
    )
    assert len(run.blocked) == WRITERS - 1, (
        "every peer should block on the sibling lock while one transaction "
        "holds it, so the read-modify-write windows overlap"
    )
    assert len(set(run.blocked)) == WRITERS - 1, "each peer should report its own wait"
    assert len(run.payloads) == WRITERS, (
        f"every transaction should report, got {run.payloads!r}"
    )
    assert all(isinstance(payload, dict) for payload in run.payloads), (
        f"each transaction should report a result, got {run.payloads!r}"
    )
    assert set(run.published) == {
        "seed",
        *(key.rsplit(".", 1)[1] for key in run.keys),
    }, "the document should keep the seed and every concurrently written key"


def test_the_harness_detects_a_lost_update_without_the_lock(tmp_path: Path) -> None:
    """Bypassing the lock must lose keys, so the positive test can detect it."""
    run = _run_concurrently(_JSON_CASE, tmp_path, unlocked=True)
    expected = {"seed", *(key.rsplit(".", 1)[1] for key in run.keys)}

    assert not run.blocked, "the control run must not report lock contention"
    assert set(run.published) != expected, (
        "an unlocked concurrent run must lose at least one key; otherwise the "
        "positive test cannot tell a working lock from an absent one"
    )
