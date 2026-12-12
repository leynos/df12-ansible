#!/usr/bin/env python3
"""Record the toolchain a Molecule lane actually executed.

Two runs of the gate are only comparable if they ran the same tools. The gate's
runner reaches those tools through ``uv run --locked --project
tools/molecule``, so the versions are decided by a committed manifest and lock
rather than by whatever the index held that morning. The record's job is to say
which of those versions this run *actually resolved*, which is a different
question from which versions the lock names: a stale environment, a shared
store carrying an older wheel, or a driver extra selected differently would all
leave the lock unchanged and the executed set different.

This module answers that question by asking the distributions rather than by
running the commands and parsing their output. The distributions are read from
the interpreter the step would have run the gate with — this step is launched
through the same locked project — and a version read this way cannot carry an
interpreter path or a console banner into a retained artefact, which the printed
forms can.

Installed collection versions are read from the recipe collection path instead,
because a collection is installed into a directory rather than into a
distribution. The allowlisted profiling collections retain manifest versions,
including an explicit missing value when the effective copy has no readable
manifest. That half lives in :mod:`molecule_collection_record`, which also
asks Ansible's loader which copy of the connection plugin would be used: the
version is only evidence of the plugin that ran if the loader resolves the
plugin back to the copy the version describes. Only the version, the plugin's
presence, and that resolution are retained as facts; no directory involved is,
because they identify the runner's home directory and answer nothing this record
is read for.

The job's own ``ansible-core`` pin is recorded beside the resolved version
rather than instead of it. The job installs that pin for its tooling while the
scenarios run against the lock, so the two are free to differ; recording both
lets a reader see the difference rather than reconstruct it from the workflow.
"""

from __future__ import annotations

import argparse
import importlib.metadata as importlib_metadata
import json
import os
import platform
import sys
import typing as typ
from pathlib import Path

from molecule_collection_record import (
    COLLECTION_NAME,
    COLLECTION_NAMESPACE,
    RECORDED_COLLECTIONS,
    CollectionRecordError,
    collection_roots,
    configure_loader,
    read_collection,
    read_collection_version,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "RECORD_NAME",
    "ToolchainRecordError",
    "main",
    "record",
]

RECORD_NAME: typ.Final = "toolchain.json"
DIRECTORY_ENV: typ.Final = "MOLECULE_LOG_DIRECTORY"
CORE_PIN_ENV: typ.Final = "ANSIBLE_CORE_VERSION"
# The distributions the gate's runner resolves. `molecule-plugins` is the
# driver package the Makefile selects through `MOLECULE_TOOLCHAIN_EXTRA`; its
# absence means the driver came from somewhere else, which is worth seeing.
DISTRIBUTIONS: typ.Final = ("molecule", "ansible-core", "molecule-plugins")
# The committed resolution the gate and this record both read. Named rather than
# inferred so the record can state which project produced the versions even when
# a reader has only the retained artefact.
TOOLCHAIN_PROJECT: typ.Final = "tools/molecule"


class ToolchainRecordError(RuntimeError):
    """The toolchain could not be recorded, so two runs cannot be compared."""


def _distribution(name: str) -> str | None:
    """Read one installed distribution's version, or ``None`` when absent.

    Returns
    -------
    str | None
        The version the environment resolved, or ``None`` when the
        distribution is not installed. An absent distribution is recorded as
        absent rather than as an empty string: the two read differently to a
        comparison, and only one of them means "this run did not have it".
    """
    try:
        return importlib_metadata.version(name)
    except importlib_metadata.PackageNotFoundError:
        return None


def record(environment: cabc.Mapping[str, str]) -> dict[str, object]:
    """Build the toolchain record for this environment.

    Parameters
    ----------
    environment
        The process environment.

    Returns
    -------
    dict[str, object]
        The versions this run resolved, its interpreter, the collection's
        version with its plugin availability and loader-resolved provenance,
        the project those versions came from, and the job's own
        ``ansible-core`` pin.

    Raises
    ------
    ToolchainRecordError
        When the collection cannot be read.
    """
    roots = collection_roots(environment)
    try:
        installed = read_collection(roots, COLLECTION_NAMESPACE, COLLECTION_NAME)
    except CollectionRecordError as failure:
        raise ToolchainRecordError(str(failure)) from failure
    return {
        "interpreter": platform.python_version(),
        **{name: _distribution(name) for name in DISTRIBUTIONS},
        "containers_podman": installed.version,
        "containers_podman_source_index": installed.source_index,
        "collection_versions": {
            name: read_collection_version(roots, name) for name in RECORDED_COLLECTIONS
        },
        # Availability and provenance, side by side and deliberately not
        # conflated: the first says a copy on the path could be used, the second
        # says which copy the loader would take. Only the pair supports the
        # claim that the recorded version is the plugin that ran.
        "podman_connection_plugin": installed.has_connection_plugin,
        "podman_connection_plugin_loaded": (
            installed.loaded_plugin_from_recorded_collection
        ),
        # The resolution these versions came from, and the job's own pin beside
        # it. The pin is what the job installs for its tooling while the
        # scenarios run against the lock, so the two are free to differ; a
        # reader can see whether they agreed without reconstructing either.
        "toolchain_project": TOOLCHAIN_PROJECT,
        "ansible_core_pin": environment.get(CORE_PIN_ENV, "").strip() or None,
    }


def _publish(document: cabc.Mapping[str, object], directory: Path) -> Path:
    """Write the record into the run's log directory.

    Returns
    -------
    Path
        The file written.
    """
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / RECORD_NAME
    target.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return target


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser, defaulting the directory from the job.

    Returns
    -------
    argparse.ArgumentParser
        The parser, whose default reads ``MOLECULE_LOG_DIRECTORY`` so a
        workflow step needs no wiring.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default=os.environ.get(DIRECTORY_ENV) or None)
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Record the executed toolchain into the run's log directory.

    Parameters
    ----------
    argv
        Optional ``--directory``, which falls back to the environment the job
        declares.

    Returns
    -------
    int
        The process exit status. A run without a log directory is reported and
        succeeds, because a developer's local invocation has nowhere to retain
        evidence and is not a failure; an unreadable toolchain is a failure,
        because it is what the comparison rests on.
    """
    arguments = _parser().parse_args(argv)
    if not arguments.directory:
        print("toolchain: no log directory to record into")
        return 0
    # `record` reads the collection without configuring anything, so the
    # toolchain this process asks the loader about has to be set up here, at
    # the process boundary, before the read. Doing it inside the read would
    # make a query configure the process.
    configure_loader(collection_roots(os.environ))
    try:
        document = record(os.environ)
    except ToolchainRecordError as failure:
        print(f"toolchain: {failure}", file=sys.stderr)
        return 1
    target = _publish(document, Path(arguments.directory))
    print(f"toolchain: {json.dumps(document, sort_keys=True)}")
    print(f"toolchain: wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
