"""Command line and composition root for the CodeGraph telemetry sampler.

The role renders every option into the service's ``ExecStart``; nothing has a
default here, so a template that rendered an empty value fails loudly instead
of silently taking a value the operator never chose.

Exit statuses
-------------
0
    The textfile was published. It may still report an unavailable section;
    that is data, not a failure.
1
    The state or the textfile could not be written, so nothing was published
    and the previous textfile, if any, is still in place. The one exception
    is a directory-sync failure after the rename: the new textfile is in
    place, and the diagnostic says its durability is not confirmed.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time
import typing as typ

from . import exposition
from .journal_reader import start_journalctl
from .run import Host, Options, run
from .unit_properties import run_command

if typ.TYPE_CHECKING:
    import collections.abc as cabc

FAILURE_STATUS = 1


def parse(argv: cabc.Sequence[str]) -> Options:
    """Parse the command line the role renders into ``ExecStart``.

    Parameters
    ----------
    argv : sequence[str]
        The command line, minus the program name.

    Returns
    -------
    Options
        The validated targets.
    """
    parser = argparse.ArgumentParser(prog="codegraph-telemetry-sampler")
    parser.add_argument("--engine-unit", required=True)
    parser.add_argument("--liveness-unit", required=True)
    parser.add_argument("--state", required=True, type=pathlib.Path)
    parser.add_argument("--textfile", required=True, type=pathlib.Path)
    parser.add_argument("--owner-uid", help="UID whose launcher records are counted")
    parser.add_argument("--engine-user", help="account whose inotify watches to count")
    parser.add_argument("--lody-mount-point", help="path expected to be a mount point")
    namespace = parser.parse_args(argv)
    if namespace.textfile.suffix != ".prom":
        parser.error("--textfile must end in .prom for the collector to read it")
    if namespace.owner_uid is not None and not namespace.owner_uid.isdecimal():
        parser.error("--owner-uid must be a decimal UID")
    mount_point = namespace.lody_mount_point or None
    if mount_point is not None and not mount_point.startswith("/"):
        parser.error("--lody-mount-point must be an absolute path")
    return Options(
        namespace.engine_unit,
        namespace.liveness_unit,
        namespace.state,
        namespace.textfile,
        namespace.owner_uid,
        namespace.engine_user,
        mount_point,
    )


def system_host() -> Host:
    """Wire a run to the host's tools and clocks.

    Returns
    -------
    Host
        The production adapters.
    """
    return Host(run_command, start_journalctl, time.time, time.monotonic)


def main(argv: cabc.Sequence[str]) -> int:
    """Parse the command line and run one sampling pass.

    Returns
    -------
    int
        The exit status documented for this module.
    """
    options = parse(argv)
    try:
        run(options, system_host())
    except exposition.DurabilityUnconfirmedError as error:
        print(
            f"[codegraph-telemetry-unconfirmed] {error.strerror or 'I/O error'}; "
            "the new textfile is in place but its durability is not confirmed.",
            file=sys.stderr,
        )
        return FAILURE_STATUS
    except OSError as error:
        print(
            f"[codegraph-telemetry-unpublished] {error.strerror or 'I/O error'}; "
            "the previous textfile is unchanged.",
            file=sys.stderr,
        )
        return FAILURE_STATUS
    return 0
