"""Deal with trees an interrupted run left under their quarantine names."""

import contextlib
import dataclasses as dc
import os
import time

from . import directory
from .activity import Snapshot
from .quarantine import Journal, Record, delete, identity_of, restore
from .tree import Kept, Reason, Rules, inspect


def recover(
    journal: Journal, activity: Snapshot, *, dry_run: bool = False
) -> list[str]:
    """Restore moved trees, and finish removals that had begun deleting.

    A part-deleted tree is finished only if it is still idle; otherwise what
    remains of it gets its name back.

    Returns
    -------
    list of str
        What was done, or would be.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> with tempfile.TemporaryDirectory() as state:
    ...     recover(Journal(Path(state)), Snapshot())
    []
    """
    recovery = _Recovery(journal, activity, dry_run=dry_run)
    return [
        f"{record.parent}/{record.original}: {outcome}"
        for record in journal.records()
        if (outcome := recovery.one(record))
    ]


@dc.dataclass(slots=True)
class _Recovery:
    """What recovering each record needs."""

    journal: Journal
    activity: Snapshot
    dry_run: bool

    def one(self, record: Record) -> str:
        """Recover one record and say what happened.

        Returns
        -------
        str
            What was done, or an empty string.
        """
        try:
            with directory.held(record.parent) as parent:
                return self._in_parent(parent, record)
        except Kept as verdict:
            # A parent that is gone took the tree with it, as a reboot does to
            # a memory filesystem.
            if not self.dry_run and not os.path.lexists(record.parent):
                self.journal.forget(record)
                return ""
            return f"left ({verdict.reason})"
        except OSError as error:
            # One record's failure must not stop the others.
            return f"left ({error.strerror or type(error).__name__})"

    def _in_parent(self, parent: int, record: Record) -> str:
        """Recover a record whose directory is open.

        Returns
        -------
        str
            What was done, or an empty string.
        """
        found = identity_of(parent, record.moved)
        if found is None:
            if not self.dry_run:
                self.journal.forget(record)
            return ""
        if found != (record.device, record.inode):
            return f"left: {record.moved} is not the tree that was moved"
        if self.dry_run:
            return f"would recover {record.moved}"
        if record.deleting:
            with contextlib.suppress(Kept):
                _finish(parent, record, self.activity)
                self.journal.forget(record)
                return "finished an interrupted removal"
        if restore(parent, record, self.journal):
            return "restored"
        return f"name taken again; both kept, the older as {record.moved}"


def _finish(parent: int, record: Record, activity: Snapshot) -> None:
    """Finish a removal, if the tree is still idle.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    original = f"{record.parent}/{record.original}"
    if activity.names(original):
        raise Kept(Reason.REFERENCED)
    rules = Rules(
        uid=os.getuid(),
        newest_allowed=time.time() - record.idle_seconds,
        remove_git=record.remove_git,
        resuming=True,
    )
    moved = f"{record.parent}/{record.moved}"
    inventory = inspect(parent, moved, rules, activity)
    delete(parent, record.moved, inventory)
