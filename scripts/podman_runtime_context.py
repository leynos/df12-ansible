#!/usr/bin/env python3
"""Record the Podman runtime, and report the mount-detection decision.

Whether the `containers.podman` connection plugin's filesystem-mount fast path
can work on the Molecule lane is a question about the runner, not about
Ansible, so the answer is recorded from the runtime itself. This module reads
`podman info` once, writes a redacted record of what the connection plugin
would find, and asks :mod:`podman_mount_detection` what to do about it.

The record is not a decision: it is the evidence a reviewer reads afterwards,
including the reason code for whatever the policy chose. Publishing the value
is a separate, opt-in step, so the same probe can be run for measurement alone.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os

# ruff: ignore[suspicious-subprocess-import] - Podman is the subject of this
# measurement, not a way to reach something else.
import subprocess
import sys
import typing as typ
from pathlib import Path

from podman_mount_detection import (
    MOUNT_DETECTION_VARIABLE,
    UNSTATED_RUNNER,
    Decision,
    decide,
)

# `unshared` is re-exported so a caller reads the process's namespace state
# from the module that also records it, rather than from the probe alone.
from podman_namespace_state import NamespaceState, namespace_state, unshared

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "RUNTIME_RECORD_NAME",
    "PodmanRuntimeError",
    "RuntimeRecord",
    "main",
    "namespace_state",
    "record",
    "unshared",
]

RUNTIME_RECORD_NAME: typ.Final = "podman-runtime.json"
PODMAN: typ.Final = "podman"
DIRECTORY_ENV: typ.Final = "MOLECULE_LOG_DIRECTORY"
DRIVER_ENV: typ.Final = "MOLECULE_DRIVER"
RUNNER_ENV: typ.Final = "CI_RUNNER_CLASS"
ENVIRONMENT_FILE_ENV: typ.Final = "GITHUB_ENV"
# Unlike the namespace probe next door, an unanswered `podman info` cannot be
# recorded as an unstated fact: the whole record is read from this one call, so
# the probe fails rather than writing a record that says nothing. It is still
# bounded, because the alternative on a hung runtime is the job's own ceiling.
PODMAN_INFO_TIMEOUT_SECONDS: typ.Final = 60
# The `podman info` field names this record reads, spelled as the JSON spells
# them: `host` and `store` are lower case, the version block capitalizes its
# first field, and the two booleans are camel case.
_VERSION_SECTION: typ.Final = "version"
_HOST_SECTION: typ.Final = "host"
_STORE_SECTION: typ.Final = "store"
_VERSION_FIELD: typ.Final = "Version"
_SECURITY_SECTION: typ.Final = "security"
_ROOTLESS_FIELD: typ.Final = "rootless"
_SERVICE_IS_REMOTE_FIELD: typ.Final = "serviceIsRemote"
_GRAPH_DRIVER_FIELD: typ.Final = "graphDriverName"


class PodmanRuntimeError(RuntimeError):
    """The Podman runtime could not be read, so no decision can be taken."""


@dataclasses.dataclass(frozen=True, slots=True)
class RuntimeRecord:
    """What the connection plugin would find on this runner.

    Only the values the plugin's own option handling reads are kept. Paths,
    user-namespace identifiers, `uid_map` lines and environment values are
    deliberately absent: they would identify the host or its processes without
    informing any decision taken here.

    Attributes
    ----------
    version
        The client's reported version, or the empty string when the field is
        absent. An absent version is recorded as absent rather than guessed.
    rootless
        Whether the store is rootless, or ``None`` when the runtime did not
        say. ``None`` and ``False`` are different findings: one is a silent
        runtime, the other a rootful one.
    graph_driver
        The storage driver's name, or ``None`` when the runtime did not name
        one. An unknown driver must not read as a known non-VFS driver.
    service_is_remote
        Whether the client talks to a separate service process, or ``None``
        when unstated.
    user_namespace_entered
        Whether this process has already entered a container user namespace, as
        `podman unshare` arranges. Inside one, `podman mount` is permitted and
        the fast path may work, so the plugin's default must be left alone.
        ``None`` when the namespace could not be inspected, which is not
        evidence that the fast path is unavailable.
    unshare_differs
        Whether the namespace `podman unshare` produces differs from the one
        this process is already in. ``None`` when that could not be observed.
    configured_driver
        The `MOLECULE_DRIVER` this run was asked for, or ``None`` when unset.
    runner
        The runner class this record was taken on.
    """

    version: str
    rootless: bool | None
    graph_driver: str | None
    service_is_remote: bool | None
    user_namespace_entered: bool | None
    unshare_differs: bool | None
    configured_driver: str | None
    runner: str

    def as_json(self) -> str:
        """Render the record as one pretty-printed JSON object.

        Returns
        -------
        str
            The record, with keys sorted so two runs are comparable by text.
        """
        return json.dumps(dataclasses.asdict(self), indent=2, sort_keys=True) + "\n"


def _section(
    document: cabc.Mapping[str, object], key: str
) -> cabc.Mapping[str, object]:
    """Return one section of a `podman info` document, or an empty mapping.

    Returns
    -------
    collections.abc.Mapping[str, object]
        The section when the runtime stated it as an object, and an empty
        mapping otherwise, so a caller reads a missing field as unstated
        rather than as a malformed document.
    """
    value = document.get(key)
    return (
        typ.cast("cabc.Mapping[str, object]", value) if isinstance(value, dict) else {}
    )


def _optional_bool(
    section: cabc.Mapping[str, object], key: str, *, default: bool | None
) -> bool | None:
    """Read one boolean field, distinguishing "unstated" from ``False``.

    Returns
    -------
    bool | None
        The field's value when the runtime stated it as a boolean, and
        *default* otherwise. The caller supplies ``None`` so that a field the
        runtime omitted is recorded as unstated rather than as ``False``.
    """
    value = section.get(key)
    return value if isinstance(value, bool) else default


def _driver_name(section: cabc.Mapping[str, object], key: str) -> str | None:
    """Read the storage driver, treating a blank or non-text value as unstated.

    A driver name is only evidence when the runtime actually named one. An
    empty string, a run of spaces, or a number would each be carried through as
    a value the policy then compares against ``vfs`` and rejects — reading as
    "known to be some other driver", which is exactly the claim the policy must
    not make on the strength of a malformed field. Collapsing them to ``None``
    puts them with the driver that was never reported at all: unstated, so the
    policy keeps the plugin's default.

    Returns
    -------
    str | None
        The driver's name when the runtime stated it as non-blank text, and
        ``None`` otherwise.
    """
    value = section.get(key)
    if not isinstance(value, str):
        return None
    return value.strip() or None


def _podman_info() -> cabc.Mapping[str, object]:
    """Read ``podman info`` once.

    Returns
    -------
    collections.abc.Mapping[str, object]
        The parsed document.

    Raises
    ------
    PodmanRuntimeError
        When Podman cannot be run or does not answer with a JSON object.
    """
    try:
        # ruff: ignore[subprocess-without-shell-equals-true] - a fixed argv
        # runs the container runtime and never a caller's string.
        completed = subprocess.run(
            [PODMAN, "info", "--format", "json"],
            capture_output=True,
            text=True,
            check=True,
            timeout=PODMAN_INFO_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as failure:
        message = f"could not read podman info: {type(failure).__name__}"
        raise PodmanRuntimeError(message) from failure
    try:
        document = json.loads(completed.stdout)
    except ValueError as failure:
        message = "podman info did not answer with JSON"
        raise PodmanRuntimeError(message) from failure
    if not isinstance(document, dict):
        message = "podman info answered with a non-object document"
        raise PodmanRuntimeError(message)
    return typ.cast("cabc.Mapping[str, object]", document)


def _environment_value(name: str) -> str | None:
    """Read one environment variable, treating a blank value as unset.

    Returns
    -------
    str | None
        The value, or ``None`` when it is unset or blank. Returning ``None``
        rather than ``""`` matters twice over: the policy reads absence as
        "keep the plugin's default", and the publish step writes the value
        verbatim, so an empty one would replace a working default with an
        unparseable setting.
    """
    return os.environ.get(name, "").strip() or None


def record(
    document: cabc.Mapping[str, object] | None = None,
    *,
    runner: str = UNSTATED_RUNNER,
    namespaces: NamespaceState | None = None,
) -> RuntimeRecord:
    """Build the redacted runtime record.

    Parameters
    ----------
    document
        A parsed `podman info` document. ``None`` runs Podman once.
    runner
        The runner class this record is taken on.
    namespaces
        The user-namespace facts, or ``None`` to probe the real ones.

    Returns
    -------
    RuntimeRecord
        The record.

    Raises
    ------
    PodmanRuntimeError
        When the document has to be read from a runtime that will not answer.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by _podman_info.
    if document is None:
        document = _podman_info()
    if namespaces is None:
        namespaces = namespace_state()
    version = _section(document, _VERSION_SECTION)
    host = _section(document, _HOST_SECTION)
    store = _section(document, _STORE_SECTION)
    security = _section(host, _SECURITY_SECTION)
    return RuntimeRecord(
        version=str(version.get(_VERSION_FIELD, "")),
        rootless=_optional_bool(security, _ROOTLESS_FIELD, default=None),
        graph_driver=_driver_name(store, _GRAPH_DRIVER_FIELD),
        service_is_remote=_optional_bool(host, _SERVICE_IS_REMOTE_FIELD, default=None),
        user_namespace_entered=namespaces.user_namespace_entered,
        unshare_differs=namespaces.unshare_differs,
        configured_driver=_environment_value(DRIVER_ENV),
        runner=runner,
    )


def _record_document(record_: RuntimeRecord, decision: Decision) -> str:
    """Render the record with its decision, as the file the run retains.

    Returns
    -------
    str
        The record's JSON with a ``decision`` block naming the value the policy
        chose and the reason for it, so a reader can tell a disabled fast path
        from one that was never considered.
    """
    document: dict[str, object] = json.loads(record_.as_json())
    document["decision"] = {"reason": decision.reason, "value": decision.value}
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def _publish(target: str, decision: Decision) -> None:
    """Write the decision where a later step may read it, when a target is named.

    The file is deliberately not created: a run outside a workflow has no
    environment to publish to, and creating one for a decision nobody reads
    would leave an empty file behind. Its absence is reported instead.

    Emptiness is tested on the target string rather than on the path: an unset
    environment file arrives here as the empty string, and `Path("")` resolves
    to the working directory, which exists. A path built from it would pass an
    existence check and then open a directory for append, aborting the step.
    """
    if not target:
        print("podman runtime: no environment file was named", file=sys.stderr)
        return
    path = Path(target)
    if not path.exists():
        print(f"podman runtime: no environment file at {path}", file=sys.stderr)
        return
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{MOUNT_DETECTION_VARIABLE}={decision.value}\n")


def _parser() -> argparse.ArgumentParser:
    """Build the argument parser, defaulting each value from the job's environment.

    Returns
    -------
    argparse.ArgumentParser
        The parser, whose defaults read ``MOLECULE_LOG_DIRECTORY`` and
        ``CI_RUNNER_CLASS`` so a workflow step needs no wiring.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default=os.environ.get(DIRECTORY_ENV) or None)
    runner_default = os.environ.get(RUNNER_ENV) or UNSTATED_RUNNER
    parser.add_argument("--runner", default=runner_default)
    parser.add_argument("--environment-file", default=None)
    parser.add_argument("--report-environment", action="store_true")
    return parser


def main(argv: cabc.Sequence[str] | None = None) -> int:
    """Record the runtime, report the decision, and publish it when asked.

    Parameters
    ----------
    argv
        ``--directory`` names the run's log directory, ``--runner`` the runner
        class, and ``--environment-file`` the file to write the decision into
        when ``--report-environment`` is given. Each also falls back to the
        environment, so a workflow step needs no wiring.

    Returns
    -------
    int
        The process exit status. A runtime that cannot be read is a failure
        rather than a silent default, because the decision depends on it.
    """
    arguments = _parser().parse_args(argv)
    try:
        recorded = record(runner=arguments.runner)
    except PodmanRuntimeError as failure:
        print(f"podman runtime: {failure}", file=sys.stderr)
        return 1
    decision = decide(
        recorded, caller_value=_environment_value(MOUNT_DETECTION_VARIABLE)
    )
    if arguments.directory:
        directory = Path(arguments.directory)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / RUNTIME_RECORD_NAME).write_text(
            _record_document(recorded, decision), encoding="utf-8"
        )
    print(
        f"podman {recorded.version} rootless={recorded.rootless}"
        f" driver={recorded.graph_driver}"
        f" decision={decision.value or 'default'} ({decision.reason})"
    )
    if arguments.report_environment and decision.value is not None:
        target = arguments.environment_file or os.environ.get(ENVIRONMENT_FILE_ENV, "")
        _publish(target, decision)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
