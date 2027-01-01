"""Move a tree aside, delete it, and remember where it was.

A tree is renamed within its parent before it is deleted. A journal record,
written before the rename, holds the original name, so that a run after an
interrupted one can give the tree, or what is left of it, its name back.
"""

import ctypes
import dataclasses as dc
import errno
import json
import os
import stat
import uuid
from pathlib import Path

from .tree import Inventory, Kept, Reason, mount_id, open_directory

_NOREPLACE = 1
_LIBC = ctypes.CDLL(None, use_errno=True)


def rename_exclusive(parent: int, source: str, target: str) -> None:
    """Rename within a directory, failing rather than replacing ``target``.

    A plain rename silently replaces an empty directory.

    Raises
    ------
    OSError
        With ``errno.EEXIST`` if ``target`` exists.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as root:
    ...     os.mkdir(f"{root}/a")
    ...     fd = os.open(root, os.O_RDONLY)
    ...     rename_exclusive(fd, "a", "b")
    ...     os.listdir(fd)
    ...     os.close(fd)
    ['b']
    """
    result = _LIBC.renameat2(
        parent, os.fsencode(source), parent, os.fsencode(target), _NOREPLACE
    )
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), target)


@dc.dataclass(slots=True)
class Record:
    """One quarantined tree.

    Attributes
    ----------
    parent, original, moved : str
        The directory, the name the tree had, and the name it has now.
    device, inode : int
        The tree's identity.

    Examples
    --------
    >>> Record.new("/tmp/a", (1, 2)).original
    'a'
    """

    parent: str
    original: str
    moved: str
    device: int
    inode: int

    @classmethod
    def new(cls, path: str, identity: tuple[int, int]) -> "Record":
        """Choose a quarantine name for a tree.

        Returns
        -------
        Record
            The record.

        Examples
        --------
        >>> Record.new("/tmp/a", (1, 2)).moved.startswith(".sweeping-")
        True
        """
        parent, original = os.path.split(path)
        moved = f".sweeping-{uuid.uuid4().hex}"
        return cls(parent, original, moved, *identity)


@dc.dataclass(frozen=True, slots=True)
class Journal:
    """Records of quarantined trees, one file each.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as state:
    ...     journal = Journal(Path(state))
    ...     journal.save(Record.new("/tmp/a", (1, 2)))
    ...     [record.original for record in journal.records()]
    ['a']
    """

    directory: Path

    def save(self, record: Record) -> None:
        """Write a record durably, replacing any earlier one for the tree."""
        self.directory.mkdir(parents=True, exist_ok=True)
        draft = self.directory / f"{record.moved}.new"
        with draft.open("w", encoding="utf-8") as handle:
            json.dump(dc.asdict(record), handle)
            handle.flush()
            os.fsync(handle.fileno())
        draft.replace(self.directory / f"{record.moved}.json")
        descriptor = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def forget(self, record: Record) -> None:
        """Drop a tree's record."""
        (self.directory / f"{record.moved}.json").unlink(missing_ok=True)

    def records(self) -> list[Record]:
        """Return every record.

        Returns
        -------
        list of Record
            The records.
        """
        names = [field.name for field in dc.fields(Record)]
        found = []
        for path in sorted(self.directory.glob("*.json")):
            # An earlier version wrote more fields than are read now.
            written = json.loads(path.read_text(encoding="utf-8"))
            found.append(Record(**{name: written[name] for name in names}))
        return found


def identity_of(parent: int, name: str) -> tuple[int, int] | None:
    """Return ``(device, inode)`` of an entry, or ``None`` if it is absent.

    Returns
    -------
    tuple of int or None
        The identity, if the entry exists.

    Examples
    --------
    >>> fd = os.open("/", os.O_RDONLY)
    >>> identity_of(fd, "no-such-entry") is None
    True
    >>> os.close(fd)
    """
    try:
        status = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return status.st_dev, status.st_ino


def restore(parent: int, record: Record, journal: Journal) -> bool:
    """Give a quarantined tree its name back, never over anything.

    Returns
    -------
    bool
        ``False`` if the name has been taken again; both trees are then kept
        and the record stays.

    Raises
    ------
    OSError
        If the rename fails for any reason but a taken name.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as root:
    ...     fd = os.open(root, os.O_RDONLY)
    ...     record = Record.new(f"{root}/a", (1, 2))
    ...     os.mkdir(record.moved, dir_fd=fd)
    ...     restore(fd, record, Journal(Path(root, "journal")))
    ...     os.close(fd)
    True
    """
    try:
        rename_exclusive(parent, record.moved, record.original)
    except OSError as error:
        if error.errno != errno.EEXIST:
            raise
        return False
    journal.forget(record)
    return True


def delete(parent: int, name: str, inventory: Inventory) -> None:
    """Delete an inspected tree, stopping at anything the inspection missed.

    Parameters
    ----------
    parent : int
        Descriptor of the directory holding the tree.
    name : str
        The tree's name in it.
    inventory : Inventory
        What the inspection found.

    Raises
    ------
    Kept
        If an entry is new or modified, or cannot be removed.

    Examples
    --------
    >>> import tempfile
    >>> with tempfile.TemporaryDirectory() as root:
    ...     os.mkdir(f"{root}/a")
    ...     fd = os.open(root, os.O_RDONLY)
    ...     top = identity_of(fd, "a")
    ...     found = Inventory(top, {top[1]: None}, mount=mount_id(fd))
    ...     delete(fd, "a", found)
    ...     os.listdir(fd)
    ...     os.close(fd)
    []
    """
    descriptor = open_directory(name, parent)
    try:
        _empty(descriptor, inventory)
    finally:
        os.close(descriptor)
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError as error:
        raise Kept(Reason.CHANGED_DURING_REMOVAL) from error


def _empty(descriptor: int, inventory: Inventory) -> None:
    """Remove everything in an inspected directory.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    status = os.fstat(descriptor)
    # A mount that appeared since the inspection must not be emptied.
    is_known = status.st_ino in inventory.entries
    if not (is_known and mount_id(descriptor) == inventory.mount):
        raise Kept(Reason.CHANGED_DURING_REMOVAL)
    try:
        # A directory is checked whole before anything in it is removed.
        entries = [
            _expected(descriptor, name, inventory)
            for name in [e.name for e in os.scandir(descriptor)]
        ]
        # Only a directory already proven part of an idle tree of ours is
        # changed, so that a read-only source snapshot can be removed.
        if status.st_mode & stat.S_IRWXU != stat.S_IRWXU:
            os.fchmod(descriptor, stat.S_IMODE(status.st_mode) | stat.S_IRWXU)
        for name, is_directory in entries:
            if is_directory:
                delete(descriptor, name, inventory)
            else:
                _unlink(descriptor, name, inventory)
    except OSError as error:
        raise Kept(Reason.CHANGED_DURING_REMOVAL) from error


def _unlink(parent: int, name: str, inventory: Inventory) -> None:
    """Check one file again, remove it, and note what that did to its links."""
    # The handle outlives the name, so the change time that removing it leaves
    # on a file with further names can be read from the file itself.
    handle = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=parent)
    try:
        _expected(parent, name, inventory)
        os.unlink(name, dir_fd=parent)
        after = os.fstat(handle)
        if after.st_nlink:
            inventory.changed[after.st_ino] = after.st_ctime_ns
    finally:
        os.close(handle)


def _expected(parent: int, name: str, inventory: Inventory) -> tuple[str, bool]:
    """Return whether an inspected entry is a directory, refusing any other.

    Returns
    -------
    tuple
        The name and whether it is a directory.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    status = os.stat(name, dir_fd=parent, follow_symlinks=False)
    is_directory = stat.S_ISDIR(status.st_mode)
    mtime = None if is_directory else status.st_mtime_ns
    is_inspected = (
        status.st_dev == inventory.top[0] and status.st_ino in inventory.entries
    )
    # The change time also betrays a rewrite that put the old date back.
    ctime = inventory.changed.get(status.st_ino, status.st_ctime_ns)
    if not is_inspected or (inventory.entries[status.st_ino], ctime) != (
        mtime,
        status.st_ctime_ns,
    ):
        raise Kept(Reason.CHANGED_DURING_REMOVAL)
    return name, is_directory
