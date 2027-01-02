"""The runner boundary: start ansible-runner and read what it wrote.

ansible-runner runs a playbook in its ``pexpect`` mode, which merges standard
error into standard output and reports a process killed by a signal as having
no exit status. ``run_playbook`` runs it in ``subprocess`` mode instead, which
keeps the streams apart and gives such a process the negative signal number.
"""

from __future__ import annotations

import os
import typing as typ

from ansible_runner import interface
from ansible_runner.exceptions import AnsibleRunnerException

from .run_report import RunWindows, StreamUnreadable, StreamWindow

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import io

    from .runner_support import _RunnerLike

# Far more than the tail needs, even when terminal codes fill much of it.
TAIL_WINDOW_BYTES: typ.Final = 65536


class StreamSource(typ.Protocol):
    """The two output streams of a finished run.

    As on ansible-runner's ``Runner``, each access opens a new handle, which
    belongs to the caller.
    """

    @property
    def stdout(self) -> io.TextIOWrapper:
        """A new handle on the run's standard output."""
        ...

    @property
    def stderr(self) -> io.TextIOWrapper:
        """A new handle on the run's standard error."""
        ...


class _ModalRunner(typ.Protocol):
    """The attribute that chooses how a runner starts its process."""

    runner_mode: str


class _ByteStream(typ.Protocol):
    """What reading the end of a stream takes."""

    def seek(self, offset: int, whence: int = 0, /) -> int:
        """Move to a position and return it."""
        ...

    def read(self, size: int = -1, /) -> cabc.Buffer:
        """Read at most *size* bytes."""
        ...


def run_playbook(**arguments: object) -> _RunnerLike:
    """Run a playbook as ``interface.run`` does, in ``subprocess`` mode.

    The runner is prepared first, so that the mode can be set before it
    starts.

    Parameters
    ----------
    **arguments
        The arguments of ``ansible_runner.interface.run``.

    Returns
    -------
    _RunnerLike
        The finished runner.
    """
    runner = interface.init_runner(**arguments)
    _use_subprocess_mode(runner)
    runner.run()
    return typ.cast("_RunnerLike", runner)


def _use_subprocess_mode(runner: _ModalRunner) -> None:
    """Have a prepared runner start its process in ``subprocess`` mode.

    ansible-runner takes no argument for the mode of a playbook run: its
    configuration sets ``pexpect``. ``Runner.runner_mode`` is not documented;
    it was checked against the locked ansible-runner 2.4.3, and a test with a
    real process holds it to its effect. ``config.subprocess_timeout``, which
    only this mode's configuration defines, is left unset: the runner reads it
    only when it exists.

    Raises
    ------
    RuntimeError
        If the runner has no ``runner_mode``, as after an upgrade that renamed
        it, where setting it would do nothing.
    """
    if not hasattr(runner, "runner_mode"):
        msg = (
            "ansible-runner's Runner has no runner_mode attribute, so the harness "
            "cannot select subprocess mode; see role_harness/runner_streams.py"
        )
        raise RuntimeError(msg)
    runner.runner_mode = "subprocess"


def window_of(stream: _ByteStream, window: int = TAIL_WINDOW_BYTES) -> StreamWindow:
    r"""Read the end of a stream, and no more of it than the window.

    Parameters
    ----------
    stream
        Seekable stream of UTF-8 bytes.
    window
        Bytes from the end to read.

    Returns
    -------
    StreamWindow
        The text read, marked when the stream holds more before it.

    Examples
    --------
    >>> import io
    >>> window_of(io.BytesIO(b"one\ntwo\n"), 4)
    StreamWindow(text='two\n', cut=True)
    """
    size = stream.seek(0, os.SEEK_END)
    start = max(0, size - window)
    stream.seek(start)
    text = bytes(stream.read(window)).decode("utf-8", errors="replace")
    return StreamWindow(text=text, cut=start > 0)


def read_windows(runner: StreamSource) -> RunWindows:
    """Read the end of each of the run's output streams.

    Parameters
    ----------
    runner
        The finished run.

    Returns
    -------
    RunWindows
        What was read, or for a stream that could not be, why.
    """
    return RunWindows(output=_read(runner, "stdout"), errors=_read(runner, "stderr"))


def _read(
    runner: StreamSource, name: typ.Literal["stdout", "stderr"]
) -> StreamWindow | StreamUnreadable:
    """Open one stream, read its end and close the handle just opened.

    Returns
    -------
    StreamWindow | StreamUnreadable
        The end of the stream, or why it could not be read.
    """
    try:
        with runner.stdout if name == "stdout" else runner.stderr as stream:
            # A file's buffer seeks; the declared type of ``buffer`` does not say.
            return window_of(typ.cast("_ByteStream", stream.buffer))
    except (AnsibleRunnerException, OSError) as error:
        return StreamUnreadable(name, str(error))
