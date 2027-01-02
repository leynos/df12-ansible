"""One snapshot of what running processes, locks and mounts are holding.

A snapshot is taken from ``/proc`` in a single pass, without starting any
process. Text read from another process's command line or environment is
matched in memory and discarded: only the candidate paths it names are kept,
and nothing from it is ever logged.
"""

import dataclasses as dc
import os
import re
import typing as typ
from pathlib import Path

_OCTAL = re.compile(r"\\([0-7]{3})")
# Characters that may follow a path inside a command line or an environment
# value. Cutting at each of them as well only ever protects more.
_LOCK_ID_COLONS = 2
_MAPS_FIELDS = 6
_PATH_ENDS = re.compile(r"""[\s:,;='"]""")


# What reading another process's entry raises once that process has gone. Any
# other failure means that the part could not be inspected.
_GONE = (FileNotFoundError, ProcessLookupError)


class ProbeError(RuntimeError):
    """The host's state could not be read, so nothing may be removed."""


@dc.dataclass(slots=True)
class Snapshot:
    """What was in use when the snapshot was taken.

    Attributes
    ----------
    identities : set of tuple of int
        ``(device, inode)`` of every open file, working directory, root and
        executable of an inspectable process.
    inodes : set of int
        Inode numbers of mapped files and of held locks and leases. The device
        is ignored: it can differ from ``stat`` on some filesystems, and a
        false match only keeps a tree.
    paths : set of str
        Paths held by processes, or named beneath a watched directory in a
        command line or environment.
    mounts : set of str
        Every mount point.
    hidden_processes : int
        Processes, of any account, of which some part could not be read.
    """

    identities: set[tuple[int, int]] = dc.field(default_factory=set)
    inodes: set[int] = dc.field(default_factory=set)
    paths: set[str] = dc.field(default_factory=set)
    mounts: set[str] = dc.field(default_factory=set)
    hidden_processes: int = 0

    def holds(self, identity: tuple[int, int]) -> bool:
        """Report whether a file is open, mapped, locked or a working directory.

        Returns
        -------
        bool
            Whether it is held.

        Examples
        --------
        >>> Snapshot(inodes={7}).holds((1, 7))
        True
        """
        return identity in self.identities or identity[1] in self.inodes

    def names(self, path: str) -> bool:
        """Report whether a process holds or mentions a path at or below ``path``.

        Returns
        -------
        bool
            Whether it is held or named.

        Examples
        --------
        >>> Snapshot(paths={"/tmp/a/b"}).names("/tmp/a")
        True
        """
        return _at_or_below(self.paths, path)

    def mounted(self, path: str) -> bool:
        """Report whether a mount point lies at or below ``path``.

        Returns
        -------
        bool
            Whether a mount is there.

        Examples
        --------
        >>> Snapshot(mounts={"/tmp/a"}).mounted("/tmp/ab")
        False
        """
        return _at_or_below(self.mounts, path)


def _at_or_below(paths: set[str], top: str) -> bool:
    """Report whether any path is ``top`` or lies beneath it.

    Returns
    -------
    bool
        Whether one does.
    """
    prefix = f"{top}/"
    return top in paths or any(path.startswith(prefix) for path in paths)


class Scanner(typ.Protocol):
    """Anything that can say what the host is using.

    Examples
    --------
    >>> scanner: Scanner = Host()
    """

    def snapshot(self, watched: tuple[str, ...]) -> Snapshot:
        """Return what is in use."""
        ...


@dc.dataclass(frozen=True, slots=True)
class Host:
    """Where the host's state is read from.

    Parameters
    ----------
    proc : pathlib.Path
        The process filesystem.

    Examples
    --------
    >>> Host().proc.as_posix()
    '/proc'
    """

    proc: Path = Path("/proc")

    def snapshot(self, watched: tuple[str, ...]) -> Snapshot:
        """Read processes, locks and mounts once.

        Parameters
        ----------
        watched : tuple of str
            Directories whose children are looked for in command lines and
            environments.

        Returns
        -------
        Snapshot
            What is in use.

        Raises
        ------
        ProbeError
            If the mount table, the lock table or the process list cannot be
            read.

        Examples
        --------
        >>> bool(Host().snapshot(("/nonexistent",)).mounts)
        True
        """
        found = Snapshot()
        try:
            self._read_mounts(found)
            self._read_locks(found)
            pids = [e.name for e in self.proc.iterdir() if e.name.isdigit()]
        except OSError as error:
            msg = f"cannot read {error.filename}: {error.strerror}"
            raise ProbeError(msg) from error
        mention = _mention_pattern(watched)
        # Of its own process only the working directory counts: the sweep's
        # descriptors are on the very trees it is judging.
        found.hidden_processes += _read_link(self.proc / "self" / "cwd", found)
        for pid in pids:
            if int(pid) != os.getpid():
                _read_process(self.proc / pid, mention, found)
        return found

    def _read_mounts(self, found: Snapshot) -> None:
        """Add every mount point."""
        table = (self.proc / "self/mountinfo").read_bytes()
        for line in os.fsdecode(table).splitlines():
            point = line.split()[4]
            found.mounts.add(_OCTAL.sub(lambda m: chr(int(m[1], 8)), point))

    def _read_locks(self, found: Snapshot) -> None:
        """Add the inode of every lock and lease."""
        for line in (self.proc / "locks").read_text().splitlines():
            for field in line.split():
                if field.count(":") == _LOCK_ID_COLONS:
                    found.inodes.add(int(field.rsplit(":", 1)[1]))


def _read_process(
    entry: Path, mention: re.Pattern[str] | None, found: Snapshot
) -> None:
    """Add what one process holds and names.

    Every part is read whatever became of the others, and a process of which
    any part could not be read is counted once as not inspected.
    """
    refused = [
        _read_mentions(entry / name, mention, found) for name in ("cmdline", "environ")
    ]
    links = [entry / "cwd", entry / "root", entry / "exe"]
    try:
        links += list((entry / "fd").iterdir())
    except _GONE:
        return  # The process has exited.
    except OSError:
        refused.append(True)
    refused += [_read_link(link, found) for link in links]
    refused.append(_read_maps(entry / "maps", found))
    found.hidden_processes += any(refused)


def _mention_pattern(watched: tuple[str, ...]) -> re.Pattern[str] | None:
    """Match a child of any watched directory.

    Returns
    -------
    re.Pattern or None
        ``None`` when nothing is watched.
    """
    if not watched:
        return None
    # Deepest first: where one watched directory holds another, the longer one
    # must win, or a candidate of the inner one is read as the inner directory.
    parents = "|".join(re.escape(path) for path in sorted(watched, key=len)[::-1])
    return re.compile(rf"(?=((?:{parents})/+)([^/\0]+))")


def _read_mentions(
    source: Path, mention: re.Pattern[str] | None, found: Snapshot
) -> bool:
    """Add the candidates that a process's text names.

    Returns
    -------
    bool
        Whether the text could not be read.
    """
    if mention is None:
        return False
    try:
        text = os.fsdecode(source.read_bytes())
    except _GONE:
        return False
    except OSError:
        return True
    for match in mention.finditer(text):
        parent, child = match[1].rstrip("/"), match[2]
        found.paths.add(f"{parent}/{child}")
        found.paths.add(f"{parent}/{_PATH_ENDS.split(child)[0]}")
    return False


def _read_link(link: Path, found: Snapshot) -> bool:
    """Add the file behind one process link.

    Returns
    -------
    bool
        Whether it could not be read. A process or descriptor that has gone
        is not a failure.
    """
    try:
        target = os.fspath(link.readlink())
        if target.startswith("/"):
            found.paths.add(target.removesuffix(" (deleted)"))
        status = os.stat(link)  # ruff: ignore[os-stat] - follows the /proc magic link
    except _GONE:
        return False
    except OSError:
        return True
    found.identities.add((status.st_dev, status.st_ino))
    return False


def _read_maps(source: Path, found: Snapshot) -> bool:
    """Add every mapped file.

    Returns
    -------
    bool
        Whether the table could not be read.
    """
    try:
        lines = os.fsdecode(source.read_bytes()).splitlines()
    except _GONE:
        return False
    except OSError:
        return True
    for line in lines:
        fields = line.split(maxsplit=_MAPS_FIELDS - 1)
        if len(fields) == _MAPS_FIELDS and fields[5].startswith("/"):
            found.inodes.add(int(fields[4]))
            found.paths.add(fields[5].removesuffix(" (deleted)"))
    return False
