"""Cancellation ownership for a Molecule action on a retained instance.

Each action leads its own process group so a timeout can reap the
ansible-playbook and module processes it started, not just the immediate
Molecule child. That isolation also hides the action from the scheduler's
cancellation, which reaches this process's group only. This module makes the
transition from "started" to "owned by a cancellation handler" atomic and
keeps the handler itself non-blocking, so a signal can never leave the action
running, and reaping can never deadlock against an interrupted wait.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess  # ruff: ignore[suspicious-subprocess-import] - runs the operator-supplied Molecule command.
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types
    from pathlib import Path

    type SignalHandler = (
        cabc.Callable[[int, types.FrameType | None], object] | int | None
    )

WATCHED_SIGNALS = (signal.SIGINT, signal.SIGTERM)


class CancellationError(Exception):
    """Carry the signal that interrupted an action out of its handler.

    Parameters
    ----------
    signum:
        The signal the operator sent.
    """

    def __init__(self, signum: int) -> None:
        """Record the interrupting signal."""
        super().__init__(signum)
        self.signum = signum


def stop_process(process: subprocess.Popen[str]) -> None:
    """Kill *process*'s group and reap the process."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.communicate()


def watch_interrupts(
    process: subprocess.Popen[str],
) -> dict[int, SignalHandler]:
    """Stop *process* when this process is cancelled.

    The handler ignores further cancellation and only unwinds the interrupted
    call. Reaping here would deadlock if the signal landed while
    ``communicate`` held its wait lock, because the interrupted frame cannot
    release that lock until the handler returns.

    Returns
    -------
    dict[int, SignalHandler]
        Previously installed handler for each watched signal.
    """

    def handle(signum: int, _frame: types.FrameType | None) -> None:
        """Ignore further cancellation, then unwind the action.

        Raises
        ------
        CancellationError
            Carrying *signum* out of the interrupted call.
        """
        for signum_to_ignore in WATCHED_SIGNALS:
            signal.signal(signum_to_ignore, signal.SIG_IGN)
        raise CancellationError(signum)

    return {signum: signal.signal(signum, handle) for signum in WATCHED_SIGNALS}


def restore_handlers(previous: dict[int, SignalHandler]) -> None:
    """Restore the handlers *previous* recorded."""
    for signum, handler in previous.items():
        signal.signal(signum, handler)


@contextlib.contextmanager
def action_process(
    arguments: list[str],
    *,
    cwd: Path,
    environment: dict[str, str],
) -> cabc.Iterator[subprocess.Popen[str]]:
    """Own *arguments*' process group for the duration of the block.

    Cancellation is blocked across process creation and handler installation,
    then released inside this context manager's own guard. A signal that
    arrived while the process was unowned is therefore delivered at the
    unmask, caught here, and turned into a stopped process and a cancelled
    exit. The same guard covers the hand-off, the action and any exception the
    action raises, and the previous handlers are restored on every path.

    Yields
    ------
    subprocess.Popen[str]
        The started action. It leads its own process group.

    Raises
    ------
    SystemExit
        With the conventional 128-plus-signal status when the action is
        interrupted.
    """
    previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, WATCHED_SIGNALS)
    process: subprocess.Popen[str] | None = None
    previous: dict[int, SignalHandler] | None = None
    try:
        # ruff: ignore[subprocess-without-shell-equals-true] - runs the operator-supplied Molecule command, never a shell string.
        process = subprocess.Popen(  # pylint: disable=consider-using-with
            arguments,
            cwd=cwd,
            env=environment,
            start_new_session=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        previous = watch_interrupts(process)
        signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
        yield process
    except CancellationError as exc:
        raise SystemExit(128 + exc.signum) from None
    finally:
        # Teardown runs with the handler still installed, so block the signals
        # it watches before stopping anything. A signal delivered here would
        # otherwise raise from the finally and skip the group cleanup.
        signal.pthread_sigmask(signal.SIG_BLOCK, WATCHED_SIGNALS)
        if process is not None:
            # The leader may have exited while a child still holds the pipes
            # communicate waits on, so cleanup follows the group rather than
            # the leader's liveness.
            stop_process(process)
        if previous is not None:
            restore_handlers(previous)
        signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
