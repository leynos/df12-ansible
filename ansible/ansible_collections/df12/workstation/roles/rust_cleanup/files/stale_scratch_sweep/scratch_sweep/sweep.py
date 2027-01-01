"""Sweep candidates: inspect, set aside, check again, delete.

Candidates are handled in batches so that the process scan, the costliest
check, runs three times per batch and not per tree: to judge the batch, once
more before anything is renamed, and again after the renames.
"""

import collections
import collections.abc as cabc
import dataclasses as dc
import itertools
import os
import time

from . import directory
from .activity import Host, Scanner, Snapshot
from .quarantine import Journal, Record, delete, identity_of, rename_exclusive, restore
from .recovery import recover
from .tree import (
    Inventory,
    Kept,
    Reason,
    Rules,
    inspect,
    is_reserved,
    measure,
)

BATCH = 64


@dc.dataclass(frozen=True, slots=True)
class Candidate:
    """A directory that may be removed, and how idle it must be.

    Attributes
    ----------
    path : str
        The directory.
    idle_seconds : float
        How long nothing in it may have been modified.
    empty_seconds : float or None
        The same for a directory with no entries; ``None`` uses
        ``idle_seconds``.
    remove_git : bool
        Whether a tree holding ``.git`` may be removed.

    Examples
    --------
    >>> Candidate("/tmp/a", 60).remove_git
    False
    """

    path: str
    idle_seconds: float
    empty_seconds: float | None = None
    remove_git: bool = False


@dc.dataclass(slots=True)
class Report:
    """What one run did.

    Attributes
    ----------
    removed : list of tuple
        ``(path, bytes)`` removed, or that a dry run would remove.
    kept : list of tuple
        ``(path, reason)`` for every tree that stayed.
    notes : list of str
        Recovery actions.
    git : list of tuple
        ``(path, bytes)`` of every tree kept because it holds a repository.
    hidden_processes : int
        Most processes, of any account, that any scan could not inspect.

    Examples
    --------
    >>> Report().reasons()
    {}
    """

    removed: list[tuple[str, int]] = dc.field(default_factory=list)
    kept: list[tuple[str, str]] = dc.field(default_factory=list)
    notes: list[str] = dc.field(default_factory=list)
    git: list[tuple[str, int]] = dc.field(default_factory=list)
    hidden_processes: int = 0

    def reasons(self) -> dict[str, int]:
        """Return how many trees each reason kept.

        Returns
        -------
        dict
            Counts by reason.
        """
        return dict(sorted(collections.Counter(r for _, r in self.kept).items()))


@dc.dataclass(slots=True)
class _Entry:
    """A candidate judged removable and what its walk found."""

    candidate: Candidate
    inventory: Inventory


@dc.dataclass(slots=True)
class Sweeper:
    """One run over a list of candidates.

    Parameters
    ----------
    journal : Journal
        Where quarantined trees are recorded.
    host : Scanner
        Where process, lock and mount state is read.
    dry_run : bool
        Report without changing anything.
    deadline : float
        Monotonic time after which no further batch is started.

    Examples
    --------
    >>> import tempfile
    >>> from pathlib import Path
    >>> with tempfile.TemporaryDirectory() as state:
    ...     Sweeper(Journal(Path(state))).run([]).removed
    []
    """

    journal: Journal
    host: Scanner = dc.field(default_factory=Host)
    dry_run: bool = False
    deadline: float = float("inf")
    report: Report = dc.field(default_factory=Report)

    def snapshot(self, paths: cabc.Iterable[str]) -> Snapshot:
        """Scan the host, watching the directories that hold ``paths``.

        Returns
        -------
        Snapshot
            What is in use.
        """
        parents = {os.path.dirname(path) for path in paths}  # ruff: ignore[os-path-dirname] - paths stay strings
        found = self.host.snapshot(tuple(sorted(parents)))
        self.report.hidden_processes = max(
            self.report.hidden_processes, found.hidden_processes
        )
        return found

    def run(self, candidates: cabc.Iterable[Candidate]) -> Report:
        """Recover interrupted removals, then remove every idle candidate.

        Returns
        -------
        Report
            What was removed and kept.
        """
        if records := self.journal.records():
            activity = self.snapshot(f"{r.parent}/{r.original}" for r in records)
            self.report.notes = recover(self.journal, activity, dry_run=self.dry_run)
        remaining = iter(candidates)
        while batch := list(itertools.islice(remaining, BATCH)):
            if time.monotonic() > self.deadline:
                self.report.kept.extend((c.path, Reason.DEFERRED) for c in batch)
            else:
                self._sweep_batch(batch)
        return self.report

    def _sweep_batch(self, batch: list[Candidate]) -> None:
        """Judge one batch and remove what stays idle."""
        activity = self.snapshot(c.path for c in batch)
        judged: list[_Entry] = []
        for candidate in batch:
            try:
                judged.append(_Entry(candidate, _judge(candidate, activity)))
            except Kept as verdict:
                self.report.kept.append((candidate.path, verdict.reason))
                if verdict.reason == Reason.GIT:
                    self.report.git.append((candidate.path, _size(candidate.path)))
            except OSError as error:
                self.report.kept.append((candidate.path, _failed(error)))
        if not judged:
            return
        if self.dry_run:
            self.report.removed.extend(
                (e.candidate.path, e.inventory.size) for e in judged
            )
            return
        self._remove(judged)

    def _remove(self, judged: list[_Entry]) -> None:
        # Walking a batch takes time, so scan again before renaming: moving a
        # tree that has come back into use should be rare.
        """Set a batch aside, check it again and delete it."""
        activity = self.snapshot(e.candidate.path for e in judged)
        moved: list[tuple[_Entry, Record]] = []
        try:
            for entry in judged:
                try:
                    moved.append((entry, self._set_aside(entry, activity)))
                except Kept as verdict:
                    self.report.kept.append((entry.candidate.path, verdict.reason))
                except OSError as error:
                    self.report.kept.append((entry.candidate.path, _failed(error)))
            activity = self.snapshot(e.candidate.path for e, _ in moved)
            while moved:
                self._finish(*moved.pop(0), activity)
        finally:
            # Whatever stopped the batch, no tree may stay set aside.
            for _, record in moved:
                self._put_back(record)

    def _set_aside(self, entry: _Entry, activity: Snapshot) -> Record:
        """Rename one tree to its quarantine name.

        Returns
        -------
        Record
            The journal record.

        Raises
        ------
        Kept
            If the tree must stay.
        """
        candidate, inventory = entry.candidate, entry.inventory
        _require_unused(candidate.path, inventory, activity)
        record = Record.new(
            candidate.path,
            inventory.top,
            candidate.idle_seconds,
            remove_git=candidate.remove_git,
        )
        with directory.held(record.parent) as parent:
            self.journal.save(record)
            if not _moved_aside(parent, record):
                self.journal.forget(record)
                raise Kept(Reason.CHANGED)
        return record

    def _finish(self, entry: _Entry, record: Record, activity: Snapshot) -> None:
        """Delete a renamed tree, or give it its name back.

        A failure keeps this tree, under its quarantine name if it cannot be
        given its own back, and leaves the rest of the batch to go on.
        """
        try:
            with directory.held(record.parent) as parent:
                self._delete_or_restore(parent, entry, record, activity)
        except (Kept, OSError) as error:
            why = f"{_why(error)}; left as {record.moved} for the next run"
            self.report.kept.append((entry.candidate.path, why))

    def _delete_or_restore(
        self, parent: int, entry: _Entry, record: Record, activity: Snapshot
    ) -> None:
        """Delete a renamed tree whose parent is open, or restore it."""
        path = entry.candidate.path
        try:
            current = _unchanged(entry, activity, record.moved)
            record.deleting = True
            self.journal.save(record)
            delete(parent, record.moved, current)
        except (Kept, OSError) as error:
            reason = _why(error)
            if not restore(parent, record, self.journal):
                reason = f"{reason}; name taken, kept as {record.moved}"
            self.report.kept.append((path, reason))
            return
        self.journal.forget(record)
        self.report.removed.append((path, entry.inventory.size))

    def _put_back(self, record: Record) -> None:
        """Restore a tree of an abandoned batch, if that can be done now."""
        try:
            with directory.held(record.parent) as parent:
                restore(parent, record, self.journal)
        except (Kept, OSError) as error:
            note = f"{record.parent}/{record.moved}: not restored ({_why(error)})"
            self.report.notes.append(note)


def _why(error: Kept | OSError) -> str:
    """Say why a tree was kept.

    Returns
    -------
    str
        The reason.
    """
    return error.reason if isinstance(error, Kept) else _failed(error)


def _failed(error: OSError) -> str:
    """Describe an error that keeps a tree.

    Returns
    -------
    str
        The reason.
    """
    return f"{Reason.ERROR}: {error.strerror or type(error).__name__}"


def _size(path: str) -> int:
    """Measure a tree that is being kept, or return zero.

    Returns
    -------
    int
        Bytes allocated.
    """
    parent_path, name = os.path.split(path)
    try:
        with directory.held(parent_path) as parent:
            return measure(parent, name)
    except (Kept, OSError):
        return 0


def _require_unused(path: str, inventory: Inventory, activity: Snapshot) -> None:
    """Raise if the tree has come into use.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    if activity.names(path) or activity.mounted(path):
        raise Kept(Reason.REFERENCED)
    if any(activity.holds((inventory.top[0], i)) for i in inventory.entries):
        raise Kept(Reason.IN_USE)


def _moved_aside(parent: int, record: Record) -> bool:
    """Rename the inspected tree, unless something else now has its name.

    Returns
    -------
    bool
        Whether the tree now has its quarantine name.
    """
    if identity_of(parent, record.original) != (record.device, record.inode):
        return False
    try:
        rename_exclusive(parent, record.original, record.moved)
    except OSError:
        return False
    return True


def _unchanged(entry: _Entry, activity: Snapshot, moved: str) -> Inventory:
    """Inspect a renamed tree again and require what was found before.

    Returns
    -------
    Inventory
        What both walks found.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    if activity.names(entry.candidate.path):
        raise Kept(Reason.REFERENCED)
    current = _judge(entry.candidate, activity, moved=moved)
    if current != entry.inventory:
        raise Kept(Reason.CHANGED)
    return current


def _judge(
    candidate: Candidate, activity: Snapshot, *, moved: str | None = None
) -> Inventory:
    """Inspect a candidate where it now is, raising if it must be kept.

    Returns
    -------
    Inventory
        What the walk found.

    Raises
    ------
    Kept
        If the tree must stay.
    """
    parent_path, name = os.path.split(candidate.path)
    if is_reserved(name):
        raise Kept(Reason.RESERVED)
    path = f"{parent_path}/{moved or name}"
    with directory.held(parent_path) as parent:
        idle = candidate.idle_seconds
        if candidate.empty_seconds is not None and _is_empty(parent, moved or name):
            idle = candidate.empty_seconds
        rules = Rules(
            uid=os.getuid(),
            newest_allowed=time.time() - idle,
            remove_git=candidate.remove_git,
            renamed=moved is not None,
        )
        return inspect(parent, path, rules, activity)


def _is_empty(parent: int, name: str) -> bool:
    """Report whether a directory has no entries.

    Returns
    -------
    bool
        ``False`` also when it cannot be opened.
    """
    try:
        descriptor = os.open(
            name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
        )
    except OSError:
        return False
    try:
        return next(os.scandir(descriptor), None) is None
    finally:
        os.close(descriptor)
