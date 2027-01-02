"""The plain values a failed run's report is made of, and its layout.

They are kept apart from the parser that fills them, so that the result types
stay free of ansible-runner.
"""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True, slots=True)
class StreamUnreadable:
    """An output stream of the run that could not be read.

    Parameters
    ----------
    stream
        ``"stdout"`` or ``"stderr"``.
    reason
        What the read raised.
    """

    stream: str
    reason: str

    def __str__(self) -> str:
        """Say which stream could not be read, and why.

        Returns
        -------
        str
            One bracketed line.
        """
        return f"({self.stream} could not be read: {self.reason})"


@dataclasses.dataclass(frozen=True, slots=True)
class StreamWindow:
    """The text at the end of a stream, as read at the runner boundary.

    Parameters
    ----------
    text
        The decoded end of the stream.
    cut
        Whether the stream holds more before it, so that the text may open
        inside a line, a character or a terminal code.
    """

    text: str = ""
    cut: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class RunWindows:
    """The end of each output stream of one run.

    Parameters
    ----------
    output
        Ansible's standard output, or why it could not be read.
    errors
        Its standard error, or why it could not be read.
    """

    output: StreamWindow | StreamUnreadable = StreamWindow()
    errors: StreamWindow | StreamUnreadable = StreamWindow()


def format_run(run: RunDiagnostics) -> str:
    """Lay a report out: one heading line, then the two streams.

    Parameters
    ----------
    run
        The report.

    Returns
    -------
    str
        The text an assertion message prints.
    """
    last = "none" if run.last_task is None else repr(run.last_task)
    if run.last_task_at is not None:
        last = f"{last} at {run.last_task_at}"
    return (
        f"\nexit status: {run.exit_status}; state: {run.state}; "
        f"last task started: {last}\n"
        f"--- output (end) ---\n{run.output_tail}\n"
        f"--- standard error (end) ---\n{run.error_tail}"
    )


@dataclasses.dataclass(frozen=True, slots=True, repr=False)
class RunDiagnostics:
    """What a failed run was doing when it stopped.

    Parameters
    ----------
    exit_status
        Exit status of the Ansible process, negative for the signal that
        stopped it, or ``None`` when unknown.
    state
        The runner's word for how the run ended.
    last_task
        Name of the last task started, ``None`` when none started, or a note
        that the name is withheld.
    last_task_at
        The last task's action, file and line, or ``None`` when none started.
    output_tail
        End of Ansible's display output, or why it could not be read.
    error_tail
        End of its standard error, or why it could not be read.

    Examples
    --------
    >>> print(RunDiagnostics(4, "failed", None, None, "no such role", ""))
    <BLANKLINE>
    exit status: 4; state: failed; last task started: none
    --- output (end) ---
    no such role
    --- standard error (end) ---
    <BLANKLINE>
    """

    exit_status: int | None
    state: str
    last_task: str | None
    last_task_at: str | None
    output_tail: str | StreamUnreadable
    error_tail: str | StreamUnreadable

    # The assertion message is the layout.
    __repr__ = format_run
