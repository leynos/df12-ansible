#!/usr/bin/python3
"""Prove the dedicated CodeGraph UID's inotify quota is isolated from the owner's.

Linux charges inotify watches per user identifier. The ``isolate`` subcommand
lowers the watch ceiling, makes the ``codegraph`` UID exhaust its own budget,
and, while those watches are held, requires the owner's user manager to keep
working: it must answer, the owner must still be able to add a watch, and a
transient scope must be created and collected. Run it as root.

The owner's half is :mod:`codegraph_fixture_owner`'s; this module is the proof
that composes the two. ``hold`` spends the calling UID's budget and
``engine-watches`` only reports one process's descriptors, and the read-only
subcommands can be run alone to reproduce a single line of the evidence. The
``create-`` subcommands :mod:`codegraph_fixture_owner` dispatches say which
watches or units they add. Each prints a JSON document, and a check that could
not run says so there rather than raising out of a deep helper, so the playbook
asserts against evidence.
"""

from __future__ import annotations

import argparse
import errno
import json
import pathlib
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import sys

from codegraph_fixture_owner import COMMANDS, create_owner_evidence
from codegraph_fixture_systemd import SERVICE, unit_properties
from codegraph_fixture_watches import (
    READY_FILE,
    engine_watches,
    exhausting_holder,
    hold,
    probe,
)

type Check = tuple[dict[str, object], bool]


def _quota_verdict(report: dict[str, object], limit: int) -> dict[str, object]:
    """Judge whether the holder exhausted only the ``codegraph`` UID's quota.

    Parameters
    ----------
    report : dict[str, object]
        The holder's own exhaustion report.
    limit : int
        The ceiling the proof lowered the namespace to.

    Returns
    -------
    dict[str, object]
        ``ok`` when the holder stopped at ``ENOSPC`` inside the ceiling;
        otherwise ``detail`` explains what it did instead.
    """
    watches = report.get("watches")
    held = watches if isinstance(watches, int) else 0
    if report.get("errno") == errno.ENOSPC and 0 < held <= limit:
        return {"ok": True}
    detail = f"codegraph did not exhaust its own quota of {limit}: {report}"
    if report.get("errno") == errno.ENOSPC and not held:
        detail += "; the host account running Podman has no inotify watches left"
    return {"ok": False, "detail": detail}


def _isolate(knob: pathlib.Path, limit: int) -> dict[str, object]:
    """Lower the ceiling, exhaust ``codegraph`` and check the owner is unharmed.

    The ceiling is restored whatever happens, so a failed proof cannot leave the
    host's namespace bounded by the figure the proof chose.

    Parameters
    ----------
    knob : pathlib.Path
        Writable sysctl file that bounds per-UID watches for this namespace.
    limit : int
        Ceiling to apply while the holder runs.

    Returns
    -------
    dict[str, object]
        Evidence gathered while the quota was exhausted, including whether the
        holder was still holding the watches when the owner's half finished.
    """
    original = knob.read_text(encoding="ascii").strip()
    try:
        knob.write_text(f"{limit}\n", encoding="ascii")
        with exhausting_holder(pathlib.Path(__file__).resolve()) as held:
            evidence = create_owner_evidence()
            engine_state = unit_properties(SERVICE).get("ActiveState")
            # Asked before the block exits, because that is the moment the
            # holder is released: a false here means it gave up on its own
            # bound first, and the owner was then checked against a budget
            # nobody was exhausting.
            is_holder_alive = held.alive()
        return {
            "knob": str(knob),
            "limit": limit,
            "codegraph_holder": held.report,
            "quota": _quota_verdict(held.report, limit),
            "owner": evidence,
            "engine_state": engine_state,
            "holder_alive_after_evidence": is_holder_alive,
        }
    finally:
        knob.write_text(f"{original}\n", encoding="ascii")


def _run_isolate(knob: pathlib.Path, limit: int) -> int:
    """Run the isolation proof and report it, or its failure, on stdio.

    A proof that ran leaves its whole evidence document on stdout, including
    the checks that failed, and exits zero so the playbook's assertions report
    which field was wrong. Only a proof that could not start at all -- an
    unwritable ceiling, a holder that never reported -- exits non-zero.

    Parameters
    ----------
    knob : pathlib.Path
        Writable sysctl file that bounds per-UID watches for this namespace.
    limit : int
        Ceiling to apply while the holder runs.

    Returns
    -------
    int
        Zero when the proof produced a document, one when it could not run.
    """
    try:
        print(json.dumps(_isolate(knob, limit)))
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"[codegraph-fixture-inotify] {error}", file=sys.stderr)
        return 1
    return 0


def _report(document: dict[str, object], *, is_ok: bool) -> int:
    """Print one result document and return zero only when its check passed.

    Returns
    -------
    int
        Zero when the check passed, one otherwise.
    """
    print(json.dumps(document))
    return 0 if is_ok else 1


def _parser() -> argparse.ArgumentParser:
    """Build the required-subcommand parser.

    Returns
    -------
    argparse.ArgumentParser
        The parser for this module's subcommands.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for query in ("hold", "probe", "isolate", "engine-watches", *COMMANDS):
        command = commands.add_parser(query)
        if query == "engine-watches":
            command.add_argument("--pid", type=int, required=True)
        if query == "isolate":
            command.add_argument("--knob", type=pathlib.Path, required=True)
            command.add_argument("--limit", type=int, required=True)
    return parser


def _engine_query(arguments: argparse.Namespace) -> Check:
    """Report the watches one process holds and whether ``/proc`` was readable.

    Parameters
    ----------
    arguments : argparse.Namespace
        Parsed arguments carrying the process identifier to inspect.

    Returns
    -------
    Check
        The process's watch count, and whether its UID could be read.
    """
    document = engine_watches(arguments.pid)
    return document, document.get("uid") is not None


def main() -> int:
    """Dispatch one subcommand.

    Returns
    -------
    int
        Process exit status.
    """
    arguments = _parser().parse_args()
    if arguments.command == "hold":
        return hold(READY_FILE)
    if arguments.command == "probe":
        return probe()
    if arguments.command == "isolate":
        return _run_isolate(arguments.knob, arguments.limit)
    check = (
        _engine_query(arguments)
        if arguments.command == "engine-watches"
        else COMMANDS[arguments.command]()
    )
    document, is_ok = check
    return _report(document, is_ok=is_ok)


if __name__ == "__main__":
    raise SystemExit(main())
