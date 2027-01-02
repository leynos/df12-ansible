"""How many bytes a tree holds, for reporting what a protection keeps."""

import dataclasses as dc
import os
import stat

from .verdicts import DIRECTORY

_MEASURE_DEPTH = 100


def measure(parent: int, name: str, max_entries: int = 1_000_000) -> tuple[int, bool]:
    """Return the bytes a tree occupies, following no link.

    For reporting what a protection holds back: whatever cannot be read is left
    out, and the walk stops at ``max_entries`` or 100 levels. The second value
    says whether nothing was left out.

    Returns
    -------
    tuple
        Bytes allocated, counting each inode once, and whether that is all.

    Examples
    --------
    >>> fd = os.open("/", os.O_RDONLY)
    >>> measure(fd, "no-such-entry")
    (0, False)
    >>> os.close(fd)
    """
    sizes: dict[int, int] = {}
    try:
        status = os.stat(name, dir_fd=parent, follow_symlinks=False)
        sizes[status.st_ino] = status.st_blocks * 512
        top = os.open(name, DIRECTORY, dir_fd=parent)
    except OSError:
        return sum(sizes.values()), False
    walk = _Measure(status.st_dev, sizes, max_entries)
    try:
        walk.below(top, _MEASURE_DEPTH)
    finally:
        os.close(top)
    return sum(sizes.values()), walk.complete


@dc.dataclass(slots=True)
class _Measure:
    """What :func:`measure` carries down a tree."""

    device: int
    sizes: dict[int, int]
    max_entries: int
    complete: bool = True

    def below(self, descriptor: int, depth: int) -> None:
        """Add what an open directory holds."""
        try:
            with os.scandir(descriptor) as entries:
                for found in entries:
                    if len(self.sizes) >= self.max_entries:
                        self.complete = False
                        return
                    self._add(descriptor, found, depth)
        except OSError:
            self.complete = False

    def _add(self, parent: int, found: os.DirEntry[str], depth: int) -> None:
        """Add one entry, and what is below it."""
        status = found.stat(follow_symlinks=False)
        if status.st_dev != self.device:
            return
        self.sizes[status.st_ino] = status.st_blocks * 512
        if not stat.S_ISDIR(status.st_mode):
            return
        # Depth bounds both the recursion and the open descriptors.
        if not depth:
            self.complete = False
            return
        try:
            child = os.open(found.name, DIRECTORY, dir_fd=parent)
        except OSError:
            self.complete = False
            return
        try:
            self.below(child, depth - 1)
        finally:
            os.close(child)
