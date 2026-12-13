"""Tell whether the owner's Lody directory is a mount point.

Lody's data directory is a bind mount of the shared storage root. The daemon's
``AssertPathIsMountPoint=`` refuses to start without it and ``BindsTo=`` stops
it if the mount unit goes away, so a missing mount is the condition behind a
refused or stopped daemon. This module reads the mount table of PID 1, whose
mount namespace is the host's: the sampler's own namespace hides ``/home``
behind ``ProtectHome=``.

The refusal itself is a unit diagnostic, which no metric is derived from, so
only the mount it depends on is observed.
"""

from __future__ import annotations

import re
import typing as typ

if typ.TYPE_CHECKING:
    import pathlib

_OCTAL_ESCAPE = re.compile(r"\\([0-7]{3})")
_MOUNT_POINT_FIELD = 4


def _unescape(text: str) -> str:
    """Decode the octal escapes the kernel writes for spaces and the like.

    Returns
    -------
    str
        The path as the kernel holds it.
    """
    return _OCTAL_ESCAPE.sub(lambda match: chr(int(match.group(1), 8)), text)


def read(mountinfo: pathlib.Path, mount_point: str) -> bool | None:
    """Report whether ``mount_point`` appears in the mount table.

    Parameters
    ----------
    mountinfo : pathlib.Path
        A ``mountinfo`` file, normally ``/proc/1/mountinfo``.
    mount_point : str
        The absolute path expected to be a mount point.

    Returns
    -------
    bool | None
        Whether it is a mount point, or ``None`` when the table cannot be read
        or is empty, which must never be reported as a lost mount.
    """
    try:
        text = mountinfo.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    points = [
        _unescape(fields[_MOUNT_POINT_FIELD])
        for fields in (line.split(" ") for line in text.splitlines())
        if len(fields) > _MOUNT_POINT_FIELD
    ]
    if not points:
        return None
    return mount_point in points
