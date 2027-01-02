"""The report a failed run carries for a person to read.

It is kept apart from the parser that fills it, so that the result types stay
free of ansible-runner.
"""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(frozen=True, slots=True, repr=False)
class RunDiagnostics:
    """What a failed run was doing when it stopped.

    Parameters
    ----------
    exit_status
        Exit status of the Ansible process, or ``None`` when unknown.
    state
        The runner's word for how the run ended.
    last_task
        Name of the last task started, ``None`` when none started, or a note
        that the name is withheld.
    last_task_at
        The last task's action, file and line, or ``None`` when none started.
    output_tail
        End of Ansible's display output.
    error_tail
        End of its standard error.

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
    output_tail: str
    error_tail: str

    def __repr__(self) -> str:
        """Lay the report out for an assertion message.

        Returns
        -------
        str
            One heading line, then the two streams.
        """
        last = "none" if self.last_task is None else repr(self.last_task)
        if self.last_task_at is not None:
            last = f"{last} at {self.last_task_at}"
        return (
            f"\nexit status: {self.exit_status}; state: {self.state}; "
            f"last task started: {last}\n"
            f"--- output (end) ---\n{self.output_tail}\n"
            f"--- standard error (end) ---\n{self.error_tail}"
        )
