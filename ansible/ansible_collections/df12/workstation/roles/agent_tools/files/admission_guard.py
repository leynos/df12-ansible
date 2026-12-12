"""Decide whether compile admission is quiet enough to stop in one process.

The Lody storage migration restarts the owner's ``user@<uid>.service``, which
stops every user service, including the build-limits supervisor and the
managed cache. [ADR 011] requires that stop to be guarded twice: once when the
transaction opens, and again *immediately before* it is issued, because a
request already waiting can be granted a token while the earlier check is
travelling. Ansible cannot express "immediately": its probes, ``set_fact``
evaluation and task dispatch each take seconds, and a compiler group admitted
in that gap is killed by the restart.

This file is installed on the host and run *as a script* by the one ``bash -c``
invocation that performs the guarded restart, so the second check and the
``systemctl`` call are adjacent statements with no interpreter start between
them. It is invoked as ``python3 -I <path>``: ``-I`` drops the caller's
``PYTHONPATH``, the script's own directory and site packages from the import
path, so nothing on the host can stand in for the predicate, and this file
imports nothing outside the standard library.

Keeping it a file rather than a heredoc matters. A heredoc inside a YAML block
scalar is delivered with the scalar's indentation, which is an
``IndentationError`` to ``python3 -c``; the guard would then refuse every
migration instead of protecting it.

The predicate reads counts, never readiness. ``build_limits.status.describe``
reports ``healthy`` from the admission's own health flag, which stays true
while groups hold tokens, so a predicate built on it would restart the manager
mid-build. The counts it does report are top-level ``held``, the list of
``queued`` requests, and ``groups``, whose every member holds a token in one of
the running, draining or server-drain states. A document that omits a count is
refused, which makes an older supervisor fail closed rather than read as quiet.
Empty output is what a failed probe leaves, and it parses as an empty document
that is likewise not quiet.

[ADR 011]: docs/adrs/adr-0011-sccache-under-compile-admission.md
"""

from __future__ import annotations

import json
import sys

QUIET = 0
BUSY = 3


def is_quiet(document: str) -> bool:
    """Return whether a ``build-limits-status --json`` document reports a quiet pool.

    Parameters
    ----------
    document : str
        Standard output of ``build-limits-status --json``. Empty output is what
        a probe that never reached the owner-only socket leaves behind.

    Returns
    -------
    bool
        ``True`` only when no token is held, no request waits, and no group is
        alive. A missing count, a non-integer count, malformed JSON, and an
        empty document all return ``False``.

    Examples
    --------
    >>> is_quiet('{"held": 0, "queued": [], "groups": []}')
    True
    >>> is_quiet('{"held": 4, "queued": [{"request": 1}], "groups": []}')
    False
    >>> is_quiet("")
    False
    """
    try:
        status = json.loads(document)
    except (TypeError, ValueError):
        return False
    # The mapping pattern states the whole required shape in one place: the
    # top-level `held` count and a list at top-level `queued` and `groups`. A
    # list, a number, `null`, a missing key, a string count and a mapping where
    # the waiting requests belong all fail the pattern and are refused.
    # `healthy` is deliberately absent from it, because the admission reports
    # it true while groups hold tokens.
    match status:
        case {
            "held": held,
            "queued": list() as queued,
            "groups": list() as groups,
        }:
            counts = (held, len(queued), len(groups))
        case _:
            return False
    # `type(count) is int` refuses `bool`, an `int` subclass this supervisor
    # never emits; an `int()` class pattern would accept it. `held` and the
    # group list are independent: every group holds a token, so a live group
    # makes the pool busy even if `held` were ever reported as zero.
    return all(type(count) is int and count == 0 for count in counts)


def exit_code(document: str) -> int:
    """Return the shell status for one probe result.

    Parameters
    ----------
    document : str
        Standard output of ``build-limits-status --json``.

    Returns
    -------
    int
        :data:`QUIET` when the pool is quiet and :data:`BUSY` otherwise, so a
        shell can map ``3`` to the role's refusal category.

    Examples
    --------
    >>> exit_code('{"held": 1, "queued": [], "groups": []}')
    3
    >>> exit_code('{"held": 0, "queued": [], "groups": []}')
    0
    """
    return QUIET if is_quiet(document) else BUSY


if __name__ == "__main__":
    # The caller pipes the probe's standard output in and reads the verdict
    # from this exit status, so the restart needs no other channel between the
    # check and the stop. No argument is read, and an unexpected one is not an
    # error: the shell must always get the same two statuses.
    sys.exit(exit_code(sys.stdin.read()))
