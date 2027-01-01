"""How many bytes a tree holds, for reporting what a protection keeps."""

import contextlib
import dataclasses as dc
import os
import stat

from .verdicts import DIRECTORY

_MEASURE_DEPTH = 100


def measure(parent: int, name: str, max_entries: int = 1_000_000) -> int:
    """Return the bytes a tree occupies, following no link.

    For reporting what a protection holds back: whatever cannot be read is left
    out, and the walk stops at ``max_entries``.

    Returns
    -------
    int
        Bytes allocated, counting each inode once.

    Examples
    --------
    >>> fd = os.open("/", os.O_RDONLY)
    >>> measure(fd, "no-such-entry")
    0
    >>> os.close(fd)
    """
    sizes: dict[int, int] = {}
    try:
        status = os.stat(name, dir_fd=parent, follow_symlinks=False)
        sizes[status.st_ino] = status.st_blocks * 512
        top = os.open(name, DIRECTORY, dir_fd=parent)
    except OSError:
        return sum(sizes.values())
    try:
        _Measure(status.st_dev, sizes, max_entries).below(top, _MEASURE_DEPTH)
    finally:
        os.close(top)
    return sum(sizes.values())


@dc.dataclass(slots=True)
class _Measure:
    """What :func:`measure` carries down a tree."""

    device: int
    sizes: dict[int, int]
    max_entries: int

    def below(self, descriptor: int, depth: int) -> None:
        """Add what an open directory holds."""
        with contextlib.suppress(OSError), os.scandir(descriptor) as entries:
            for found in entries:
                if len(self.sizes) >= self.max_entries:
                    return
                status = found.stat(follow_symlinks=False)
                if status.st_dev != self.device:
                    continue
                self.sizes[status.st_ino] = status.st_blocks * 512
                # Depth bounds both the recursion and the open descriptors.
                if stat.S_ISDIR(status.st_mode) and depth:
                    with contextlib.suppress(OSError):
                        child = os.open(found.name, DIRECTORY, dir_fd=descriptor)
                        try:
                            self.below(child, depth - 1)
                        finally:
                            os.close(child)
