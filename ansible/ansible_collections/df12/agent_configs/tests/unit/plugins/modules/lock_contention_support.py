"""Shared contention harness for the lock-wrapped transaction tests.

The harness holds the sibling lock from the test thread, starts the worker,
and waits until the worker reaches the lock-acquisition boundary before it
changes the configuration file. A transaction that reads before acquiring the
lock has therefore already read the pre-change document, so it loses the
concurrent write and fails the calling test.

The worker runs in a forked child process rather than a thread. Neither
``Executor.shutdown(wait=True)`` nor the interpreter's own executor join can
abandon a worker that deadlocks on a recursive lock, so a thread-based harness
would hang the test process instead of failing the test. The bounded waits here
terminate the child and report an assertion failure.
"""

from __future__ import annotations

import fcntl
import multiprocessing
import os
import typing as typ
import unittest.mock as mock  # ruff: ignore[manual-from-import] - module alias required by .rules/python-typing.md.

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from multiprocessing.connection import Connection
    from pathlib import Path

    class _AcquisitionSignal(typ.Protocol):
        """Event-like signal the worker sets at the lock boundary."""

        def wait(self, timeout: float | None = None) -> bool:
            """Block until the signal is set or the timeout elapses."""

        def set(self) -> None:
            """Set the signal the test thread waits on."""

    class _AcquireDescriptor(typ.Protocol):
        """Signature of the acquisition helper the worker wraps."""

        def __call__(
            self,
            fd: int,
            config_path: Path,
            *,
            on_wait: cabc.Callable[[], None] | None = None,
        ) -> bool:
            """Acquire the exclusive lock on *fd* and report whether it blocked."""

    class _WorkerProcess(typ.Protocol):
        """Parent-side view of the forked contention worker."""

        def is_alive(self) -> bool:
            """Report whether the worker is still running."""

        def join(self, timeout: float | None = None) -> None:
            """Wait for the worker to exit."""

        def terminate(self) -> None:
            """Stop the worker."""


# A transaction must finish promptly once the lock is free; the bound turns a
# deadlock into a test failure instead of a hung suite.
_COMPLETION_TIMEOUT_S = 10.0


def _hold_sibling_lock(path: Path) -> int:
    """Open the sibling lock and take it exclusively.

    Returns
    -------
    int
        The descriptor holding the exclusive lock.
    """
    lock_path = path.with_name(f"{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
    except BaseException:
        os.close(lock_fd)
        raise
    return lock_fd


def _release_sibling_lock(lock_fd: int) -> None:
    """Unlock and close the descriptor the test thread holds."""
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def observe_publication_lock(
    lock_path: Path,
    states: list[bool],
    publish: cabc.Callable[[str, str], None],
) -> cabc.Callable[[str, str], None]:
    """Return an atomic-write stand-in that records whether the lock is held.

    The probe opens the lock file through a second descriptor and attempts a
    non-blocking exclusive lock. ``flock`` locks belong to the open file
    description, so the attempt fails with ``BlockingIOError`` exactly while the
    transaction still holds the lock it took; each publication appends one
    observation to ``states``.

    Parameters
    ----------
    lock_path
        Sibling lock the transaction under test acquired.
    states
        Observations to append to: ``True`` when the lock was still held.
    publish
        The real atomic write to perform after the probe.

    Returns
    -------
    callable
        Replacement for ``atomic_write_text`` that probes, records, and
        publishes.
    """

    def publish_observing_lock(target: str, content: str) -> None:
        """Probe the sibling lock, record the result, then publish."""
        fd = os.open(lock_path, os.O_RDONLY)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                states.append(True)
            else:
                states.append(False)
        finally:
            os.close(fd)
        publish(target, content)

    return publish_observing_lock


def _acquire_with_signal(
    acquiring: _AcquisitionSignal, real_acquire: _AcquireDescriptor
) -> _AcquireDescriptor:
    """Return an acquisition wrapper that signals the lock boundary first.

    Returns
    -------
    callable
        Replacement for ``config_lock._acquire_lock_descriptor`` that sets
        ``acquiring`` immediately before the real acquisition runs, so the
        test thread only changes the file once the worker is about to block.
    """

    def signal_acquire(
        fd: int,
        config_path: Path,
        *,
        on_wait: cabc.Callable[[], None] | None = None,
    ) -> bool:
        """Signal the acquisition boundary, then acquire the lock.

        Returns
        -------
        bool
            Whether the acquisition had to block for another holder.
        """
        acquiring.set()
        return real_acquire(fd, config_path, on_wait=on_wait)

    return signal_acquire


def _await_acquisition(acquiring: _AcquisitionSignal, timeout: float) -> None:
    """Wait for the worker to reach the lock-acquisition boundary.

    Raises
    ------
    AssertionError
        If the worker never reached the boundary.
    """
    if not acquiring.wait(timeout=timeout):
        message = "the transaction never reached the lock boundary"
        raise AssertionError(message)


def _assert_still_blocked(process: _WorkerProcess) -> None:
    """Assert the worker is still waiting for the lock the test thread holds.

    Raises
    ------
    AssertionError
        If the worker finished while the lock was still held.
    """
    if not process.is_alive():
        message = "the transaction must stay blocked until the lock is released"
        raise AssertionError(message)


def _stop_worker(process: _WorkerProcess) -> None:
    """Terminate the forked worker and reap it."""
    process.terminate()
    process.join(5)


def _run_worker(update: cabc.Callable[[], object], sender: Connection) -> None:
    """Run ``update`` in the child and send its outcome to the parent.

    A raised exception is reported as a payload instead of escaping, so the
    parent can re-raise it in the test rather than observe a silent exit. The
    write end is always closed, which lets the parent see EOF if this child
    dies before it can report anything.
    """
    payload: tuple[object, ...]
    try:
        payload = ("ok", update())
    except BaseException as exc:  # ruff: ignore[blind-except] - every child failure must reach the parent.
        payload = ("error", type(exc).__name__, str(exc))
    try:
        sender.send(payload)
    finally:
        sender.close()


def _await_completion(
    process: _WorkerProcess, receiver: Connection, timeout: float
) -> tuple[object, ...]:
    """Wait for the worker's payload, terminating a worker that misses it.

    Parameters
    ----------
    process
        Forked worker whose result is awaited.
    receiver
        Read end of the pipe the worker reports on.
    timeout
        How long the worker may take once the sibling lock is released.

    Returns
    -------
    tuple
        The ``("ok", value)`` or ``("error", type_name, message)`` payload.

    Raises
    ------
    AssertionError
        If the worker does not report within ``timeout``, or does not exit.
    """
    if not receiver.poll(timeout):
        _stop_worker(process)
        message = "the transaction did not complete after the lock was released"
        raise AssertionError(message)
    process.join(5)
    if process.is_alive():
        _stop_worker(process)
        message = "the transaction did not exit after reporting its result"
        raise AssertionError(message)
    try:
        payload = receiver.recv()
    except EOFError:
        message = "the worker exited without reporting a result"
        raise AssertionError(message) from None
    return typ.cast("tuple[object, ...]", payload)


def _result_from_payload(payload: tuple[object, ...]) -> object:
    """Return the worker's value, or re-raise the failure it reported.

    Returns
    -------
    object
        Whatever the worker's transaction returned.

    Raises
    ------
    RuntimeError
        If the worker reported that its transaction raised.
    """
    if payload[0] == "ok":
        return payload[1]
    error_type, error_message = payload[1:]
    message = f"{error_type}: {error_message}"
    raise RuntimeError(message)


def contend(
    path: Path,
    update: cabc.Callable[[], object],
    *,
    while_held: cabc.Callable[[], None],
    acquire_timeout: float = 10,
) -> object:
    """Run ``update`` in a forked worker while the test thread holds the lock.

    The worker signals when it reaches the lock-acquisition boundary, which is
    after any pre-lock read the transaction performs. The test thread applies
    ``while_held`` only then, so a transaction that reads before locking has
    already read the pre-change document and loses the concurrent write. The
    worker must still be blocked when the change lands and when the lock is
    released; an ``AssertionError`` reports a transaction that breached either
    condition.

    Completion is bounded: if the worker never reports after the lock is
    released, it is terminated and the test fails instead of hanging.

    Parameters
    ----------
    path
        Configuration file whose sibling lock serializes the transaction.
    update
        Transaction to run in the forked worker.
    while_held
        Change applied to the configuration file while the worker waits.
    acquire_timeout
        How long to wait for the worker to reach the acquisition boundary.

    Returns
    -------
    object
        Whatever ``update`` returned.

    Notes
    -----
    A failure inside ``update`` is re-raised as ``RuntimeError`` carrying the
    exception type and text. The raise lives in :func:`_result_from_payload`,
    which ruff's ``DOC502`` cannot see from here.
    """
    lock_fd = _hold_sibling_lock(path)
    try:
        ctx = multiprocessing.get_context("fork")
        acquiring = ctx.Event()
        receiver, sender = ctx.Pipe(duplex=False)
        # Capture the real helper before patching, so the wrapper delegates to
        # it rather than recursing into itself.
        wrapped_acquire = _acquire_with_signal(
            acquiring, config_lock._acquire_lock_descriptor
        )
        process = ctx.Process(target=_run_worker, args=(update, sender))
        try:
            # Patch before the fork so the child inherits the signal wrapper;
            # the closures over pytest fixtures survive because fork does not
            # pickle the target. The parent restores the real function after
            # the fork.
            with mock.patch.object(
                config_lock, "_acquire_lock_descriptor", wrapped_acquire
            ):
                process.start()
        finally:
            # The parent must not keep the write end, or a child that dies
            # without reporting would look like a silent full-timeout wait
            # rather than EOF.
            sender.close()
        try:
            _await_acquisition(acquiring, acquire_timeout)
            while_held()
            _assert_still_blocked(process)
        except BaseException:
            _stop_worker(process)
            raise
    finally:
        # Unlocking this descriptor releases the shared open file description,
        # so the child's own acquisition can then succeed. The release must
        # happen before the completion wait below.
        _release_sibling_lock(lock_fd)

    try:
        payload = _await_completion(process, receiver, _COMPLETION_TIMEOUT_S)
    finally:
        receiver.close()
    return _result_from_payload(payload)
