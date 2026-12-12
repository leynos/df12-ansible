# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Read a running process's group credentials from its proc status entry.

Adding an account to a group changes nothing for a process that is already
running: the kernel keeps the credentials a process started with. A systemd
user manager is the process that matters here, because every service it starts
inherits its groups. Deciding whether such a manager can open a group-owned
device therefore means reading the manager's own credentials, never the
account database.

The proc filesystem reports four group identifiers per process and, separately,
the supplementary groups. Linux's file access check uses the *filesystem* group
and the supplementary set; it does not consult the effective group, which can
differ after ``setfsgid``. This module holds that predicate in one place so a
role task and a module cannot drift apart.
"""

from __future__ import annotations

import dataclasses as dc

# A process's `Gid:` line carries real, effective, saved-set and filesystem
# group identifiers in that order (proc(5), since Linux 4.2).
_GID_FIELDS = 4


@dc.dataclass(frozen=True, slots=True)
class ProcessCredentials:
    """The group credentials a running process actually holds.

    Attributes
    ----------
    gids : tuple[int, ...]
        The four ``Gid:`` fields, or an empty tuple when the line is missing
        or malformed.
    groups : tuple[int, ...]
        The supplementary ``Groups:`` entries, or an empty tuple when the line
        is missing or malformed.

    Examples
    --------
    >>> credentials = ProcessCredentials((1000, 1000, 1000, 1000), (990,))
    >>> credentials.has_group(990)
    True
    >>> credentials.has_group(991)
    False
    """

    gids: tuple[int, ...]
    groups: tuple[int, ...]

    def has_group(self, gid: int) -> bool:
        """Report whether the process may use *gid* for a file access check.

        Parameters
        ----------
        gid : int
            The group identifier to look for.

        Returns
        -------
        bool
            ``True`` when the filesystem group or a supplementary group is
            *gid*.

        Examples
        --------
        >>> ProcessCredentials((7, 8, 9, 10), (11,)).has_group(10)
        True
        >>> ProcessCredentials((7, 8, 9, 10), (11,)).has_group(8)
        False
        """
        if len(self.gids) != _GID_FIELDS:
            return gid in self.groups
        # Only the filesystem group and the supplementary set take part in a
        # file access check. The real, effective and saved-set identifiers are
        # bookkeeping, and can differ from the filesystem group after setfsgid.
        return gid in {self.gids[3], *self.groups}


def parse_status(status_text: str) -> ProcessCredentials:
    r"""Parse the group credentials out of a proc status document.

    A missing or malformed line yields no credentials from that line, which is
    credential absence rather than an error: the caller reports a process that
    does not hold the group.

    Parameters
    ----------
    status_text : str
        The contents of ``/proc/<pid>/status``.

    Returns
    -------
    ProcessCredentials
        The parsed identifiers.

    Examples
    --------
    >>> parse_status("Gid:\t1000\t1000\t1000\t1000\nGroups:\t990 1000\n")
    ProcessCredentials(gids=(1000, 1000, 1000, 1000), groups=(990, 1000))
    >>> parse_status("Name:\tsystemd\n")
    ProcessCredentials(gids=(), groups=())
    """
    gids: tuple[int, ...] = ()
    groups: tuple[int, ...] = ()
    for line in status_text.splitlines():
        name, separator, value = line.partition(":")
        if not separator:
            continue
        match name:
            case "Gid":
                gids = _gid_fields(value)
            case "Groups":
                groups = _integer_fields(value)
    return ProcessCredentials(gids=gids, groups=groups)


def _gid_fields(value: str) -> tuple[int, ...]:
    """Parse the four `Gid:` fields, or yield none when any is not an integer.

    Returns
    -------
    tuple[int, ...]
        The four identifiers, or an empty tuple.
    """
    fields = _integer_fields(value)
    return fields if len(fields) == _GID_FIELDS else ()


def _integer_fields(value: str) -> tuple[int, ...]:
    """Parse whitespace-separated decimal integers, or yield none.

    `str.isdigit()` accepts characters such as superscripts that `int()` then
    rejects, so only decimal digits are converted.

    Returns
    -------
    tuple[int, ...]
        The identifiers in order, or an empty tuple when any token is invalid.
    """
    tokens = value.split()
    if not all(token.isdecimal() for token in tokens):
        return ()
    return tuple(int(token) for token in tokens)
