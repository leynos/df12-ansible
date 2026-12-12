"""Report, and fingerprint, the toolchain that actually runs the Molecule gate.

This is the command-line entry point the Makefile's ``molecule-toolchain``
target invokes, and it offers three verbs with deliberately different
dependencies.

``verify`` judges whether each toolchain project's lock still describes its
manifest. It reads two committed files and imports nothing outside the
standard library, so it needs no network and no virtual environment; the
target runs it *before* uv resolves anything, which is what turns a mis-edited
manifest into a named requirement instead of a resolution error. See
:mod:`molecule_toolchain_project`.

``probe`` reports the versions of the environment it is executed inside. The
Makefile runs it through a locked project, so the interpreter, the resolved
distributions and the paths it reports are the ones the scenarios themselves
launch. See :mod:`molecule_toolchain_probe`.

``summary`` reads the journal those two verbs appended to and renders it as
Markdown, which is how a CI run publishes the resolution it used as job
evidence rather than leaving it in a console log a failure can truncate. The
rendering itself lives in :mod:`molecule_toolchain_summary`.

Both recording verbs append JSON lines to the file named by
``MOLECULE_TOOLCHAIN_REPORT``, so a CI log, an appended journal and a log
aggregator can all be read back by a consumer that knows nothing but JSON
lines. The variable is unset for ordinary local runs, which keeps them quiet,
and set by CI to the directory holding that run's retained logs.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import typing as typ
from pathlib import Path

from molecule_toolchain_observation import probe_record
from molecule_toolchain_probe import ProbeSubject, emit
from molecule_toolchain_project import (
    LockCheck,
    ToolchainReportError,
    load_project,
    lock_check,
)
from molecule_toolchain_summary import read_records, render

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = ["lock_record", "main"]

EXIT_OK: typ.Final = 0
EXIT_MISMATCH: typ.Final = 1
EXIT_UNREADABLE: typ.Final = 2


def lock_record(
    check: LockCheck, started: float, finished: float
) -> dict[str, typ.Any]:
    """Render one lock judgement as a journal record, touching nothing.

    The clock is read by the caller, either side of the check it judged, so
    the same judgement and readings always render the same record.

    Parameters
    ----------
    check
        The lock judgement to record.
    started, finished
        The clock readings either side of the check.

    Returns
    -------
    dict[str, Any]
        The verdict, in the JSON-line shape the CI evidence step reads.
    """
    return {
        "kind": "lock",
        "context": "verify",
        "started": started,
        "finished": finished,
        "project": str(check.project),
        "ok": check.ok,
        "missing": list(check.missing),
        "extra": list(check.extra),
        "locked_version": check.locked_version,
        "manifest_version": check.manifest_version,
    }


def _divergence_lines(directory: str, check: LockCheck) -> list[str]:
    """Return one diagnostic per requirement on which the lock has drifted.

    Returns
    -------
    list[str]
        Messages naming the divergent requirement and the command that
        repairs it, so the operator never has to decode a resolution error to
        learn what to run.
    """
    lines = [
        f"{directory}: uv.lock does not carry {requirement!r}; "
        f"run 'uv lock --project {directory}' and commit the result"
        for requirement in check.missing
    ]
    lines.extend(
        f"{directory}: uv.lock still carries {requirement!r}, which the "
        f"manifest no longer declares; run 'uv lock --project {directory}' "
        f"and commit the result"
        for requirement in check.extra
    )
    return lines


def _check_one(directory: str) -> bool:
    """Check one named project, reporting the drift it has if any.

    Returns
    -------
    bool
        ``True`` when the lock agrees with its manifest. An unreadable project
        propagates :class:`ToolchainReportError`, because a missing lock and a
        stale lock are different failures and must not be conflated.
    """
    started = time.time()
    check = lock_check(load_project(Path(directory)))
    emit(lock_record(check, started, time.time()))
    if check.ok:
        return True
    for line in _divergence_lines(directory, check):
        print(line, file=sys.stderr)
    return False


def _record_verify(arguments: argparse.Namespace) -> int:
    """Check each named project's lock, reporting every divergence found.

    Returns
    -------
    int
        ``0`` when every lock agrees with its manifest, ``1`` when any has
        drifted.
    """
    diverged = 0
    for directory in arguments.project:
        if not _check_one(directory):
            diverged += 1
    return EXIT_MISMATCH if diverged else EXIT_OK


def _record_probe(arguments: argparse.Namespace) -> int:
    """Emit a probe record for the environment this process runs inside.

    Returns
    -------
    int
        The process exit status.

    Raises
    ------
    ToolchainReportError
        The named project is not a directory on this host.
    """
    project = Path(arguments.project) if arguments.project else None
    if project is not None and not project.is_dir():
        message = f"toolchain project {project} not found"
        raise ToolchainReportError(message)
    emit(
        probe_record(
            label=arguments.label,
            project=project,
            extra=arguments.extra,
            subject=ProbeSubject(
                programs=arguments.execute,
                command=arguments.command_argv,
                limit=arguments.limit,
            ),
        )
    )
    return EXIT_OK


def _record_summary(_arguments: argparse.Namespace) -> int:
    """Render the journal as Markdown, printing it and writing a summary file.

    The destination is read from ``MOLECULE_TOOLCHAIN_SUMMARY`` rather than
    taken as an argument, so the Makefile can pass it unconditionally: an
    argument whose expansion is empty would be an argparse error, and a local
    run that names no destination must simply stay quiet.

    The file is written whole rather than appended to, because it renders the
    journal as it stands at the time of the call. The target runs more than
    once per CI job — once for the explicit setup step and again through the
    gate — and an appending render would leave a reader with two copies of the
    same section and no way to tell which was current.

    Returns
    -------
    int
        The process exit status.

    Notes
    -----
    An unreadable journal is raised as ``ToolchainReportError`` by
    ``read_records``, which this reader calls; propagating it is deliberate, so
    a summary is never rendered from a journal that could not be read.
    """
    source = os.environ.get("MOLECULE_TOOLCHAIN_REPORT")
    if not source:
        return EXIT_OK
    rendered = render(read_records(Path(source)))
    print(rendered, end="")
    destination = os.environ.get("MOLECULE_TOOLCHAIN_SUMMARY")
    if destination:
        summary = Path(destination)
        summary.parent.mkdir(parents=True, exist_ok=True)
        summary.write_text(rendered, encoding="utf-8")
    return EXIT_OK


def _build_parser() -> argparse.ArgumentParser:
    """Return the command-line parser for every verb this module offers.

    Returns
    -------
    argparse.ArgumentParser
        The parser, with each verb's handler bound as ``handler``.
    """
    parser = argparse.ArgumentParser(
        prog="molecule_toolchain_report",
        description="Report and fingerprint the gate's resolved toolchain.",
    )
    verbs = parser.add_subparsers(dest="verb", required=True)

    probe = verbs.add_parser("probe", help="report this environment's versions")
    probe.add_argument("--label", required=True, help="command being described")
    probe.add_argument("--project", help="toolchain project to fingerprint")
    probe.add_argument("--extra", help="driver extra the project was selected with")
    probe.add_argument(
        "--execute",
        action="append",
        default=[],
        metavar="PROGRAM",
        help="executable to resolve and run for its version in this environment",
    )
    probe.add_argument(
        "--limit", type=int, default=40, help="most distributions to report"
    )
    probe.add_argument(
        "command_argv",
        nargs="*",
        metavar="ARG",
        help="command to run for its version output, after --",
    )
    probe.set_defaults(handler=_record_probe)

    verify = verbs.add_parser("verify", help="check locks against their manifests")
    verify.add_argument(
        "--project", action="append", required=True, help="toolchain project to check"
    )
    verify.set_defaults(handler=_record_verify)

    summary = verbs.add_parser("summary", help="render the journal as Markdown")
    summary.set_defaults(handler=_record_summary)
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Run one verb of the toolchain reporter.

    Parameters
    ----------
    argv
        Arguments to parse; the process arguments when omitted.

    Returns
    -------
    int
        ``0`` on success, ``1`` when a lock check found a divergence, and ``2``
        when a project could not be read at all.
    """
    arguments = _build_parser().parse_args(argv)
    try:
        return int(arguments.handler(arguments))
    except ToolchainReportError as error:
        print(f"molecule_toolchain_report: {error}", file=sys.stderr)
        return EXIT_UNREADABLE


if __name__ == "__main__":
    raise SystemExit(main())
