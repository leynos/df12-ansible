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
from .judging import (
    Candidate,
    Entry,
    Policy,
    failed,
    judge,
    moved_aside,
    require_unused,
    size_of,
    unchanged,
    why_kept,
)
from .quarantine import Journal, Record, delete, restore
from .recovery import recover
from .verdicts import Kept, Reason

BATCH = 64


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
    unmeasured : set of str
        Those whose size could not be measured whole.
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
    unmeasured: set[str] = dc.field(default_factory=set)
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
    policy : Policy
        The clock and account trees are judged against.
    scanned : bool
        Whether the host has been scanned in this run.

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
    policy: Policy = dc.field(default_factory=Policy)
    scanned: bool = False

    def scan_host(self, paths: cabc.Iterable[str]) -> Snapshot:
        """Scan the host, watching the directories that hold ``paths``.

        The report's count of processes not inspected is brought up to date.

        Returns
        -------
        Snapshot
            What is in use.
        """
        parents = {os.path.dirname(path) for path in paths}  # ruff: ignore[os-path-dirname] - paths stay strings
        found = self.host.snapshot(tuple(sorted(parents)))
        self.scanned = True
        self.report.hidden_processes = max(
            self.report.hidden_processes, found.hidden_processes
        )
        return found

    def run(self, candidates: cabc.Iterable[Candidate]) -> Report:
        """Restore what was left set aside, then remove every idle candidate.

        Returns
        -------
        Report
            What was removed and kept.
        """
        self.report.notes = recover(self.journal, dry_run=self.dry_run)
        remaining = iter(candidates)
        while batch := list(itertools.islice(remaining, BATCH)):
            if time.monotonic() > self.deadline:
                self.report.kept.extend((c.path, Reason.DEFERRED) for c in batch)
            else:
                self._sweep_batch(batch)
        if not self.scanned:
            # The report's count of processes no scan could inspect.
            self.scan_host(())
        return self.report

    def _sweep_batch(self, batch: list[Candidate]) -> None:
        """Judge one batch and remove what stays idle."""
        activity = self.scan_host(c.path for c in batch)
        judged: list[Entry] = []
        for candidate in batch:
            try:
                judged.append(Entry(candidate, judge(candidate, activity, self.policy)))
            except Kept as verdict:
                self.report.kept.append((candidate.path, verdict.reason))
                if verdict.reason == Reason.GIT:
                    self._measure_kept(candidate.path)
            except OSError as error:
                self.report.kept.append((candidate.path, failed(error)))
        if not judged:
            return
        if self.dry_run:
            self.report.removed.extend(
                (e.candidate.path, e.inventory.size) for e in judged
            )
            return
        self._remove(judged)

    def _measure_kept(self, path: str) -> None:
        """Report how much a kept repository holds."""
        size, complete = size_of(path)
        self.report.git.append((path, size))
        if not complete:
            self.report.unmeasured.add(path)

    def _remove(self, judged: list[Entry]) -> None:
        # Walking a batch takes time, so scan again before renaming: moving a
        # tree that has come back into use should be rare.
        """Set a batch aside, check it again and delete it."""
        activity = self.scan_host(e.candidate.path for e in judged)
        moved: list[tuple[Entry, Record]] = []
        try:
            for entry in judged:
                try:
                    moved.append((entry, self._set_aside(entry, activity)))
                except Kept as verdict:
                    self.report.kept.append((entry.candidate.path, verdict.reason))
                except OSError as error:
                    self.report.kept.append((entry.candidate.path, failed(error)))
            activity = self.scan_host(e.candidate.path for e, _ in moved)
            while moved:
                self._finish(*moved.pop(0), activity)
        finally:
            # Whatever stopped the batch, no tree may stay set aside.
            for _, record in moved:
                self._put_back(record)

    def _set_aside(self, entry: Entry, activity: Snapshot) -> Record:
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
        require_unused(candidate.path, inventory, activity)
        record = Record.new(candidate.path, inventory.top)
        with directory.held(record.parent) as parent:
            self.journal.save(record)
            if not moved_aside(parent, record, inventory.top_changed):
                self.journal.forget(record)
                raise Kept(Reason.CHANGED)
        return record

    def _finish(self, entry: Entry, record: Record, activity: Snapshot) -> None:
        """Delete a renamed tree, or give it its name back.

        A failure keeps this tree, under its quarantine name if it cannot be
        given its own back, and leaves the rest of the batch to go on.
        """
        try:
            with directory.held(record.parent) as parent:
                self._delete_or_restore(parent, entry, record, activity)
        except (Kept, OSError) as error:
            why = f"{why_kept(error)}; left as {record.moved} for the next run"
            self.report.kept.append((entry.candidate.path, why))

    def _delete_or_restore(
        self, parent: int, entry: Entry, record: Record, activity: Snapshot
    ) -> None:
        """Delete a renamed tree whose parent is open, or restore it."""
        path = entry.candidate.path
        try:
            current = unchanged(entry, activity, record.moved, self.policy)
            delete(parent, record.moved, current)
        except (Kept, OSError) as error:
            reason = why_kept(error)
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
            note = f"{record.parent}/{record.moved}: not restored ({why_kept(error)})"
            self.report.notes.append(note)
