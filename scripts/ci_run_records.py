"""Read what a scenario run actually executed, from its retained records.

A run's log directory holds more than the scenario logs. The lane records the
toolchain it executed and the Podman runtime it ran against, and each of those
describes the run in a way no later process can recover by measuring itself:
the reporting step runs a different interpreter, and possibly a different
toolchain, from the gate it describes.

The retained records are therefore the only source of an executed version. A
fact a run did not record -- a developer running the reporting target by hand,
or a lane that failed before the record step -- is reported as absent rather
than measured here or guessed.

No reader raises for missing evidence, and each reports it in the shape its
caller consumes: :func:`toolchain_facts` returns an empty mapping,
:func:`collection_versions` returns the unavailable value for each collection,
and a single-valued reader returns ``None``. The reporting step runs on
``if: always()``, after a gate that may have failed; a record that was never
written is a fact about the run, and must not become a failure of the report.

Records are named by importing the constants their writers export rather than
by restating the file names, so a renamed record breaks one place instead of
silently leaving a reader that finds nothing. The collection versions a run
installed are read here, because they come from its retained record. What the
run was *asked* to do -- the scenarios it launched, the images they pull, the
collection versions the repository pins -- is a different question, read from
different sources, and lives in :mod:`ci_run_inventory`.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import json
import subprocess  # ruff: ignore[suspicious-subprocess-import] - reads the commit.
import typing as typ

from molecule_collection_record import RECORDED_COLLECTIONS
from molecule_toolchain_record import RECORD_NAME as TOOLCHAIN_RECORD_NAME
from podman_runtime_context import RUNTIME_RECORD_NAME

if typ.TYPE_CHECKING:
    import pathlib

__all__ = [
    "HARNESS_FIELDS",
    "RUNNER_FIELD",
    "TOOLCHAIN_FIELDS",
    "UNAVAILABLE",
    "collection_versions",
    "run_first_line",
    "runner_class",
    "toolchain_facts",
]

# A fact that could not be read. Published as this rather than as an empty
# value, so a comparison can tell "not measured" from "measured and empty".
UNAVAILABLE = "unavailable"

# The toolchain record's fields that state one executed version as text. The
# recorder's other fields are booleans and counts about plugin availability,
# which stay in the record rather than being stringified into a comparison
# fact.
TOOLCHAIN_FIELDS: typ.Final[tuple[str, ...]] = (
    "ansible-core",
    "ansible_core_pin",
    "molecule",
    "molecule-plugins",
    "containers_podman",
    "interpreter",
)
# The executed harness versions, apart from the two that carry a configured pin
# beside them. Each is a version the record measured, not one a manifest pins:
# `containers_podman` here is the installed collection, while the fingerprint's
# `collection_pins` carries the requirement the lane installed from.
HARNESS_FIELDS: typ.Final[tuple[str, ...]] = (
    "molecule",
    "molecule-plugins",
    "containers_podman",
)
# The runtime record's runner field. The recorder exports no constant for it,
# so the name is restated; the unit test writes a record through the
# recorder's own schema, so a renamed field fails there rather than here.
RUNNER_FIELD: typ.Final[str] = "runner"


def run_first_line(command: list[str], timeout: int) -> str:
    r"""Run *command* and return its first line of output.

    Callers receive a measured fact or :data:`UNAVAILABLE`, never an exception,
    because every caller here describes a run whose report must survive a
    missing tool.

    Parameters
    ----------
    command
        The argument vector to execute. It is never passed through a shell.
    timeout
        Seconds to allow before the command is abandoned.

    Returns
    -------
    str
        The command's first output line, or :data:`UNAVAILABLE` when it
        cannot start, exits non-zero, times out, or reports nothing. A failed
        command's output is never taken as a fact, whatever it printed.

    Examples
    --------
    >>> import sys
    >>> run_first_line([sys.executable, "-c", "print('first\\nsecond')"], 30)
    'first'
    """
    try:
        # Every command is a fixed argument vector with no shell and no
        # repository content, so nothing here can execute anything a caller
        # supplied.
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell.
            command, capture_output=True, text=True, check=False, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return UNAVAILABLE
    if completed.returncode != 0:
        return UNAVAILABLE
    first_line = completed.stdout.strip().splitlines()
    return first_line[0].strip() if first_line else UNAVAILABLE


def _document(directory: pathlib.Path | None, name: str) -> dict[str, object] | None:
    """Return one retained record, or ``None`` when it is absent or malformed.

    Returns
    -------
    dict[str, object] | None
        The record's object form, or ``None`` for a missing file, an
        unreadable one, or one whose text is not a JSON object.
    """
    if directory is None:
        return None
    try:
        text = (directory / name).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    try:
        document = json.loads(text)
    except ValueError:
        return None
    return document if isinstance(document, dict) else None


def _text_fields(document: dict[str, object], names: tuple[str, ...]) -> dict[str, str]:
    """Return the named fields that *document* states as text.

    Returns
    -------
    dict[str, str]
        One entry per name the record carries as non-blank text. A field the
        recorder wrote as ``null``, as an empty string, or as a non-string is
        omitted, so a caller reports it as unmeasured rather than as the text
        of a coerced value.
    """
    fields: dict[str, str] = {}
    for name in names:
        value = document.get(name)
        if isinstance(value, str) and value:
            fields[name] = value
    return fields


def toolchain_facts(directory: pathlib.Path | None) -> dict[str, str]:
    """Return the executed toolchain, as the run's record measured it.

    Parameters
    ----------
    directory
        The run's log directory, as the workflow gave it to the gate.

    Returns
    -------
    dict[str, str]
        Recorded field name to value, empty when the record is absent or
        unreadable. The configured Ansible pin travels beside the executed
        version because the recorder wrote both halves of that discrepancy,
        and a comparison needs to see them apart.

    Examples
    --------
    >>> import pathlib, tempfile
    >>> with tempfile.TemporaryDirectory() as directory:
    ...     record = pathlib.Path(directory) / TOOLCHAIN_RECORD_NAME
    ...     _ = record.write_text(json.dumps({
    ...         "ansible-core": "2.21.5",
    ...         "ansible_core_pin": "2.20.5",
    ...         "interpreter": "3.12.15",
    ...         "podman_connection_plugin": True,
    ...     }))
    ...     facts = toolchain_facts(pathlib.Path(directory))
    >>> facts["ansible-core"], facts["interpreter"], facts["ansible_core_pin"]
    ('2.21.5', '3.12.15', '2.20.5')
    >>> "podman_connection_plugin" in facts
    False
    """
    document = _document(directory, TOOLCHAIN_RECORD_NAME)
    return {} if document is None else _text_fields(document, TOOLCHAIN_FIELDS)


def collection_versions(directory: pathlib.Path | None) -> dict[str, str]:
    """Return allowlisted installed collection versions from the run's record.

    Parameters
    ----------
    directory
        The log directory whose retained toolchain describes the executed run.

    Returns
    -------
    dict[str, str]
        One entry per recorded collection: its measured version, or
        :data:`UNAVAILABLE` when no record establishes one. Every collection is
        named either way, so a missing measurement is visible beside the ones
        that were taken, and requirements pins never stand in for execution.
    """
    document = _document(directory, TOOLCHAIN_RECORD_NAME) or {}
    versions = document.get("collection_versions")
    measured = (
        _text_fields(versions, RECORDED_COLLECTIONS)
        if isinstance(versions, dict)
        else {}
    )
    return {name: measured.get(name, UNAVAILABLE) for name in RECORDED_COLLECTIONS}


def runner_class(directory: pathlib.Path | None) -> str | None:
    """Return the runner class the runtime record was taken on.

    Parameters
    ----------
    directory
        The run's log directory.

    Returns
    -------
    str | None
        The runner class the probe recorded, or ``None`` when no record, or no
        text runner field, is there. Both the probe and the lane supply the
        value, so an absent one means the record was not written rather than
        that the runner had no class.
    """
    document = _document(directory, RUNTIME_RECORD_NAME)
    if document is None:
        return None
    runner = document.get(RUNNER_FIELD)
    return runner if isinstance(runner, str) and runner else None
