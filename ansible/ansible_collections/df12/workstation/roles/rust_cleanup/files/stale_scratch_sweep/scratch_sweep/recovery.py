"""Give trees an interrupted run left set aside their own names back."""

import os

from . import directory
from .quarantine import Journal, Record, identity_of, restore
from .tree import Kept


def recover(journal: Journal, *, dry_run: bool = False) -> list[str]:
    """Restore every recorded tree, or what is left of it.

    An interrupted removal is never carried on. What remains gets its name
    back, and the directories the removal touched are then recent, so it is
    judged again from scratch once it has been idle for the full age.

    Returns
    -------
    list of str
        What was done, or would be.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> with tempfile.TemporaryDirectory() as state:
    ...     recover(Journal(Path(state)))
    []
    """
    return [
        f"{record.parent}/{record.original}: {outcome}"
        for record in journal.records()
        if (outcome := _one(journal, record, dry_run=dry_run))
    ]


def _one(journal: Journal, record: Record, *, dry_run: bool) -> str:
    """Recover one record and say what happened.

    Returns
    -------
    str
        What was done, or an empty string.
    """
    try:
        with directory.held(record.parent) as parent:
            return _in_parent(journal, parent, record, dry_run=dry_run)
    except Kept as verdict:
        # A parent that is gone took the tree with it, as a reboot does to a
        # memory filesystem.
        if not dry_run and not os.path.lexists(record.parent):
            journal.forget(record)
            return ""
        return f"left ({verdict.reason})"
    except OSError as error:
        # One record's failure must not stop the others.
        return f"left ({error.strerror or type(error).__name__})"


def _in_parent(journal: Journal, parent: int, record: Record, *, dry_run: bool) -> str:
    """Recover a record whose directory is open.

    Returns
    -------
    str
        What was done, or an empty string.
    """
    found = identity_of(parent, record.moved)
    if found is None:
        if not dry_run:
            journal.forget(record)
        return ""
    if found != (record.device, record.inode):
        return f"left: {record.moved} is not the tree that was moved"
    if dry_run:
        return f"would recover {record.moved}"
    if restore(parent, record, journal):
        return "restored"
    return f"name taken again; both kept, the older as {record.moved}"
