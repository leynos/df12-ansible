"""Provide advisory locks for shared configuration-file transactions.

Each transaction locks a sibling ``<name>.lock`` file rather than the
configuration file itself: every write is an atomic replacement, so a
descriptor lock would guard the replaced inode, not the path a later writer
opens.

:func:`file_lock` yields a :class:`LockReport` with the outcome and the
whole-millisecond ``wait_ms`` and ``total_ms`` durations; :class:`FileLockError`
carries a ``stage`` of ``open``, ``acquire`` or ``release``. Check mode opens an
existing lock read-only, proceeds unlocked when none exists, and creates no
filesystem state. Lock files open non-blocking and must be regular files; any
other type raises :class:`FileLockError`. :mod:`config_module_lock` wraps
:func:`file_lock` as ``module_file_lock``, and ``expand_path`` comes from
:mod:`config_paths`. Scope is cooperative same-host processes only: NFS-shared
files and non-cooperating writers are not covered. See ADR 005 and the 0.2.0
migration note for the full contract.
"""

from __future__ import annotations

import fcntl
import functools
import os
import stat
import time
import typing as typ
from contextlib import contextmanager, suppress
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

from .config_lock_report import LockReport as LockReport
from .config_paths import expand_path


class FileLockError(OSError):
    """Raised when an advisory configuration lock cannot be used.

    Parameters
    ----------
    message : str
        Human-readable failure description.
    stage : str
        Failing stage: ``"open"``, ``"acquire"``, or ``"release"``.
    """

    def __init__(self, message: str, *, stage: str) -> None:
        """Record the failure message and the stage that produced it."""
        super().__init__(message)
        self.stage = stage


def _elapsed_ms(start: float, monotonic: cabc.Callable[[], float]) -> int:
    """Return whole milliseconds elapsed since a ``monotonic`` reading.

    Returns
    -------
    int
        Whole milliseconds elapsed since ``start``.
    """
    return int((monotonic() - start) * 1000)


def _open_lock_file(config_path: Path, *, check_mode: bool) -> int | None:
    """Open a sibling lock file, preserving check-mode filesystem state.

    Returns
    -------
    int or None
        The open lock descriptor, or ``None`` when check mode has no lock file.
    """
    lock_path = config_path.with_name(f"{config_path.name}.lock")
    if check_mode:
        return _open_existing_lock(lock_path, config_path)
    return _create_lock_file(lock_path, config_path)


def _open_regular_lock(lock_path: Path, flags: int, mode: int = 0o600) -> int:
    """Open the lock without blocking and require a regular file.

    A FIFO left at the lock path would otherwise block ``os.open`` until a peer
    appeared, before the transaction reaches ``flock``; opening non-blocking
    plus an ``fstat`` check keeps a substituted path a reported failure.

    Returns
    -------
    int
        The open descriptor for a regular lock file.

    Raises
    ------
    FileLockError
        If the opened path is not a regular file. ``os.open`` failures raise
        the underlying ``OSError`` so each caller can word its own message.
    """
    fd = os.open(lock_path, flags | os.O_NONBLOCK, mode)
    try:
        is_regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except BaseException:
        _close_quietly(fd)
        raise
    if not is_regular:
        _close_quietly(fd)
        message = f"Advisory lock path is not a regular file: {lock_path}"
        raise FileLockError(message, stage="open")
    return fd


def _close_quietly(fd: int) -> None:
    """Close a descriptor, ignoring a close failure on an error path."""
    with suppress(OSError):
        os.close(fd)


def _open_existing_lock(lock_path: Path, config_path: Path) -> int | None:
    """Open an existing lock read-only, leaving a missing one absent.

    Returns
    -------
    int or None
        The open descriptor, or ``None`` when no lock file exists.

    Raises
    ------
    FileLockError
        If an existing lock cannot be opened or is not a regular file.
    """
    try:
        return _open_regular_lock(lock_path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    except FileLockError:
        raise
    except OSError as exc:
        message = f"Failed to open advisory lock for {config_path}: {exc}"
        raise FileLockError(message, stage="open") from exc


def _create_lock_file(lock_path: Path, config_path: Path) -> int:
    """Create the lock's parent and open the lock for writing.

    Returns
    -------
    int
        The open lock descriptor.

    Raises
    ------
    FileLockError
        If the parent cannot be created, the lock file cannot be opened, or the
        lock path is not a regular file.
    """
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        return _open_regular_lock(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    except FileLockError:
        raise
    except OSError as exc:
        message = f"Failed to create advisory lock for {config_path}: {exc}"
        raise FileLockError(message, stage="open") from exc


def _raise_acquire_error(fd: int, config_path: Path, cause: OSError) -> typ.NoReturn:
    """Close the descriptor and raise the acquisition failure.

    Raises
    ------
    FileLockError
        Always, chaining ``cause``; a close failure is appended to the message.
    """
    message = f"Failed to acquire advisory lock for {config_path}: {cause}"
    try:
        os.close(fd)
    except OSError as close_error:
        message += f"; failed to close lock descriptor: {close_error}"
    raise FileLockError(message, stage="acquire") from cause


def _block_for_lock(fd: int, config_path: Path) -> None:
    """Block until the current holder releases the exclusive lock."""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
    except OSError as exc:
        _raise_acquire_error(fd, config_path, exc)
    except BaseException:
        _close_quietly(fd)
        raise


def _acquire_lock_descriptor(
    fd: int,
    config_path: Path,
    *,
    on_wait: cabc.Callable[[], None] | None = None,
) -> bool:
    """Acquire the exclusive lock, reporting whether it had to wait.

    A non-blocking attempt decides contention deterministically; timing the
    blocking call would report a free lock as contended whenever scheduler or
    filesystem noise pushed acquisition past a millisecond threshold. Failures
    propagate as :class:`FileLockError` from :func:`_raise_acquire_error`, which
    also closes the descriptor. ``on_wait`` observes the moment the acquisition
    starts blocking, so a caller can record a wait before it completes; an
    observer that raises is treated like any other acquisition failure and
    must not leak the open descriptor.

    Returns
    -------
    bool
        ``True`` when another holder forced the acquisition to block.
    """
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        if on_wait is not None:
            try:
                on_wait()
            except BaseException:
                # The observer runs between the contended attempt and the
                # blocking one; the exclusive lock was never taken, so only the
                # descriptor needs closing before the fault propagates.
                _close_quietly(fd)
                raise
        _block_for_lock(fd, config_path)
        return True
    except OSError as exc:
        _raise_acquire_error(fd, config_path, exc)
    except BaseException:
        _close_quietly(fd)
        raise
    return False


def _release_lock_descriptor(fd: int) -> None:
    """Unlock and close the descriptor, even when unlocking fails."""
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _release_lock_after_body_error(fd: int) -> None:
    """Preserve a transaction error when releasing its lock also fails."""
    with suppress(OSError):
        _release_lock_descriptor(fd)


def _release_lock_or_raise(fd: int, config_path: Path) -> None:
    """Release the lock, translating a release failure into FileLockError.

    Raises
    ------
    FileLockError
        If unlocking or closing the descriptor fails.
    """
    try:
        _release_lock_descriptor(fd)
    except OSError as exc:
        message = f"Failed to release advisory lock for {config_path}: {exc}"
        raise FileLockError(message, stage="release") from exc


@contextmanager
def _unlocked_report(elapsed_ms: cabc.Callable[[], int]) -> cabc.Iterator[LockReport]:
    """Yield an unlocked report and fill in its total duration afterwards.

    Yields
    ------
    LockReport
        The report for a transaction that ran without a lock file.
    """
    unlocked = LockReport(outcome="unlocked", wait_ms=0)
    try:
        yield unlocked
    finally:
        # Measure after the body, like the locked path, so ``total_ms`` covers
        # the whole transaction; a failing clock must not replace its outcome.
        with suppress(Exception):
            unlocked.total_ms = elapsed_ms()


@contextmanager
def _locked_report(
    fd: int,
    config_path: Path,
    elapsed_ms: cabc.Callable[[], int],
    on_wait: cabc.Callable[[], None] | None,
) -> cabc.Iterator[LockReport]:
    """Acquire the exclusive lock, yield its report, and release it.

    Yields
    ------
    LockReport
        The report for a transaction that holds the sibling lock.
    """
    try:
        wait_started_ms = elapsed_ms()
    except BaseException:
        # The descriptor is open but not yet locked; a failing clock must not leak it.
        _close_quietly(fd)
        raise
    contended = _acquire_lock_descriptor(fd, config_path, on_wait=on_wait)
    try:
        wait_ms = elapsed_ms() - wait_started_ms
    except BaseException:
        _release_lock_after_body_error(fd)
        raise
    report = LockReport(
        outcome="contended" if contended else "acquired",
        wait_ms=wait_ms,
    )
    try:
        try:
            yield report
        except BaseException:
            _release_lock_after_body_error(fd)
            raise
        _release_lock_or_raise(fd, config_path)
    finally:
        # Keep the transaction's own outcome if the final clock read fails.
        with suppress(Exception):
            report.total_ms = elapsed_ms()


@contextmanager
def file_lock(
    path: str,
    *,
    check_mode: bool = False,
    monotonic: cabc.Callable[[], float] = time.monotonic,
    on_wait: cabc.Callable[[], None] | None = None,
) -> cabc.Iterator[LockReport]:
    """Hold an exclusive sibling advisory lock for a configuration transaction.

    The lock coordinates cooperative local processes across atomic replacement
    writes. Check mode never creates a directory or lock file; it proceeds
    unlocked when no sibling lock already exists.

    Callers must not enter the lock for a transaction that cannot write. In
    particular, an absent-state transaction whose parent directory is missing
    has nothing to change, so it must return before this lock is taken;
    :func:`config_module_lock.absent_state_skips_transaction` decides that.
    Otherwise a cooperative writer could create the parent between that check
    and the read, leaving this transaction to write without the lock. Opening,
    acquiring, releasing, or closing the lock file can fail; those failures
    surface as :class:`FileLockError` from the helpers this function delegates
    to, and its ``stage`` names the failing stage. That exception is documented
    here rather than in ``Raises`` because ruff's ``DOC502`` only recognises
    exceptions raised directly in the body.

    Parameters
    ----------
    path : str
        Configuration-file path whose sibling lock file serializes updates.
    check_mode : bool, default=False
        Avoid creating lock-file state. An existing sibling lock is still held.
    monotonic : callable, default=time.monotonic
        Clock used for the reported durations. Tests inject a deterministic
        clock; production callers keep the default.
    on_wait : callable, optional
        Observer invoked once when the acquisition has to block, before it
        waits. The module boundary uses it to record that a wait started.

    Yields
    ------
    LockReport
        How the transaction used its sibling lock. ``total_ms`` is filled in
        when the transaction ends, so read it after the ``with`` block.

    Examples
    --------
    Serialize an update while preserving atomic replacement semantics::

        with file_lock("~/.codex/config.toml"):
            write_toml_if_changed(module, "~/.codex/config.toml", document)
    """
    started = monotonic()
    config_path = Path(expand_path(path))
    elapsed_ms = functools.partial(_elapsed_ms, started, monotonic)
    fd = _open_lock_file(config_path, check_mode=check_mode)
    if fd is None:
        with _unlocked_report(elapsed_ms) as unlocked:
            yield unlocked
        return
    with _locked_report(fd, config_path, elapsed_ms, on_wait) as report:
        yield report
