# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Expose the process credential predicate to role templates.

Roles that already hold a process's status text, such as a task that slurps
``/proc/<pid>/status``, need the same answer a module gets from
:mod:`proc_credentials` without a second process query. The filter wraps that
predicate so one role assertion and the module cannot disagree about what
counts as holding a group.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    proc_credentials,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def process_has_group(status_text: str, group: object) -> bool:
    r"""Report whether a process's credentials include one group.

    Parameters
    ----------
    status_text : str
        The contents of ``/proc/<pid>/status``.
    group : object
        The group identifier to look for; text holding digits is accepted
        because YAML and ``getent`` supply identifiers either way.

    Returns
    -------
    bool
        ``True`` when the filesystem group or a supplementary group is
        *group*; ``False`` when it is not, or when the argument is not an
        identifier at all.

    Examples
    --------
    >>> process_has_group("Gid:\t1000\t1000\t1000\t1000\nGroups:\t990\n", 990)
    True
    >>> process_has_group("Gid:\t1000\t1000\t1000\t1000\n", "990")
    False
    """
    gid = _group_id(group)
    if gid is None:
        return False
    return proc_credentials.parse_status(status_text).has_group(gid)


def _group_id(group: object) -> int | None:
    """Read a group identifier from a number or a string of digits.

    Returns
    -------
    int | None
        The identifier, or ``None`` when *group* is not one.
    """
    match group:
        case bool():
            return None
        case int():
            return group
        case str() if group.strip().isascii() and group.strip().isdigit():
            return int(group.strip())
        case _:
            return None


class FilterModule:
    """Register the process credential filters for role templates."""

    @staticmethod
    def filters() -> dict[str, cabc.Callable[..., object]]:
        """Return the filter names this plugin provides.

        Returns
        -------
        dict[str, cabc.Callable[..., object]]
            The filter table Ansible merges into its environment.
        """
        return {"process_has_group": process_has_group}
