"""Discover the CodeGraph daemon fixtures and adjudicate their gate coverage.

The daemon scenario's Python modules reach formatting, lint and typecheck only
through explicit path lists, so an omission survives every gate. This module
supplies the shared vocabulary for the completeness contract: it discovers the
modules on disk, names the eight default gates, extracts each gate's recorded
subjects, and reports the fixture paths a gate did not receive.

Public API
----------
discover_fixture_modules(root)
    Return the scenario's Python modules as repository-relative paths.
discover_symlinked_directories(root)
    Return scenario directories that are symlinks and are not followed.
path_is_covered(path, subjects)
    Return whether a gate subject names a path or one of its ancestors.
subjects_by_gate(recordings)
    Return every gate's recorded subjects.

Private helpers
---------------
_visible_subdirectories(current, names)
    Return the subdirectories discovery should descend into.
_is_fixture_module(candidate)
    Return whether a regular file is a Python fixture module.
_has_python_shebang(path)
    Return whether an extensionless file names Python in its shebang.
_marker_index(arguments, gate)
    Return where a gate's marker starts, or None when it does not match.
_is_collection_typecheck(arguments)
    Return whether a recorded uv invocation is the collection ty check.
_gate_subjects(gate, invocations)
    Return the subjects one gate's recording delivered.
"""

from __future__ import annotations

import dataclasses as dc
import os
import typing as typ
from pathlib import Path

from test_makefile_typecheck import _subjects_after_scripts_search_path

SCENARIO: typ.Final = Path(
    "ansible/ansible_collections/df12/workstation/roles/agent_tools/molecule/"
    "rocky10-codegraph-daemon"
)
SCENARIO_PREFIX: typ.Final = f"{SCENARIO.as_posix()}/"
FIXTURE_LIST_VARIABLE: typ.Final = "CODEGRAPH_DAEMON_FIXTURES_PY"
VERIFY_SEQUENCE: typ.Final = f"{SCENARIO_PREFIX}files/verify_failure_sequence.py"

type RecordedInvocation = tuple[str, tuple[str, ...]]
type Recordings = dict[str, list[RecordedInvocation]]


@dc.dataclass(frozen=True, slots=True)
class Gate:
    """One default gate and the recorded invocation that must receive a path."""

    name: str
    target: str
    marker: tuple[str, ...]
    at_start: bool = False


GATES: typ.Final = (
    Gate("fmt-python-format", "fmt-python", ("format",), at_start=True),
    Gate(
        "fmt-python-imports",
        "fmt-python",
        ("check", "--select", "I", "--fix"),
        at_start=True,
    ),
    Gate("check-fmt-format", "check-fmt", ("format", "--check"), at_start=True),
    Gate(
        "check-fmt-imports",
        "check-fmt",
        ("check", "--select", "I", "--diff"),
        at_start=True,
    ),
    Gate("ruff-lint", "lint", ("check",), at_start=True),
    Gate("pylint-standard", "lint", ("--rcfile=pylintrc.toml",)),
    Gate("pylint-df12", "lint", ("--rcfile=pylintrc-df12.toml",)),
    Gate("typecheck-collection", "typecheck", ()),
)
GATE_NAMES: typ.Final = tuple(gate.name for gate in GATES)


def _has_python_shebang(path: Path) -> bool:
    """Return whether an extensionless file names Python in its shebang."""
    with path.open("rb") as stream:
        first_line = stream.readline(200)
    return first_line.startswith(b"#!") and b"python" in first_line


def _visible_subdirectories(current: Path, names: list[str]) -> list[str]:
    """Return the subdirectories discovery should descend into."""
    return sorted(
        name
        for name in names
        if not name.startswith(".")
        and name != "__pycache__"
        and not (current / name).is_symlink()
    )


def _is_fixture_module(candidate: Path) -> bool:
    """Return whether a file, possibly a symlink, is a Python fixture module."""
    if candidate.name.startswith("."):
        return False
    # Follow file symlinks so a linked helper cannot escape the inventory; a
    # symlink to a directory or a broken link is not a module.
    if not candidate.is_file():
        return False
    if candidate.suffix == ".py":
        return True
    return not candidate.suffix and _has_python_shebang(candidate)


def discover_fixture_modules(root: Path) -> tuple[str, ...]:
    """Return the scenario's Python modules as repository-relative paths.

    Parameters
    ----------
    root : pathlib.Path
        Repository or disposable-tree root holding the scenario.

    Returns
    -------
    tuple[str, ...]
        Sorted repository-relative POSIX paths for every ``.py`` file and every
        extensionless file whose first line is a Python shebang. Symlinks to
        files are included; hidden components and ``__pycache__`` are skipped.
        Symlinked directories are not followed and are reported separately by
        :func:`discover_symlinked_directories`.
    """
    discovered: list[str] = []
    for directory, subdirectories, filenames in os.walk(
        root / SCENARIO, followlinks=False
    ):
        current = Path(directory)
        subdirectories[:] = _visible_subdirectories(current, subdirectories)
        discovered.extend(
            (current / name).relative_to(root).as_posix()
            for name in sorted(filenames)
            if _is_fixture_module(current / name)
        )
    return tuple(sorted(discovered))


def discover_symlinked_directories(root: Path) -> tuple[str, ...]:
    """Return scenario directories that are symlinks and are not followed.

    Parameters
    ----------
    root : pathlib.Path
        Repository or disposable-tree root holding the scenario.

    Returns
    -------
    tuple[str, ...]
        Sorted repository-relative POSIX paths for symlinked directories. The
        contract rejects a non-empty result, because such a directory could
        hide Python modules without entering the inventory.
    """
    found: list[str] = []
    for directory, subdirectories, _ in os.walk(root / SCENARIO, followlinks=False):
        current = Path(directory)
        found.extend(
            (current / name).relative_to(root).as_posix()
            for name in sorted(subdirectories)
            if (current / name).is_symlink()
        )
    return tuple(sorted(found))


def path_is_covered(path: str, subjects: tuple[str, ...]) -> bool:
    """Return whether a gate subject names the path or one of its ancestors.

    Parameters
    ----------
    path : str
        Repository-relative fixture path.
    subjects : tuple[str, ...]
        Paths or directory roots the gate received.

    Returns
    -------
    bool
        True for an exact subject or a separator-bounded ancestor, so
        ``files-old`` never covers ``files/x.py``.
    """
    for subject in subjects:
        ancestor = subject.rstrip("/")
        if path == ancestor or path.startswith(f"{ancestor}/"):
            return True
    return False


def _marker_index(arguments: tuple[str, ...], gate: Gate) -> int | None:
    """Return where a gate's marker starts, or None when it does not match."""
    if gate.at_start:
        return 0 if arguments[: len(gate.marker)] == gate.marker else None
    width = len(gate.marker)
    for index in range(len(arguments) - width + 1):
        if arguments[index : index + width] == gate.marker:
            return index
    return None


def _is_collection_typecheck(arguments: tuple[str, ...]) -> bool:
    """Return whether a recorded uv invocation is the collection ty check."""
    return (
        "ty" in arguments
        and "check" in arguments
        and "--extra-search-path" in arguments
    )


def _gate_subjects(
    gate: Gate, invocations: list[RecordedInvocation]
) -> tuple[str, ...]:
    """Return the subjects one gate's recording delivered."""
    if gate.target == "typecheck":
        matches = [
            arguments
            for _, arguments in invocations
            if _is_collection_typecheck(arguments)
        ]
        assert len(matches) == 1, (
            f"the {gate.name} gate must match exactly one invocation; "
            f"matched {len(matches)}"
        )
        return _subjects_after_scripts_search_path(matches[0])
    matches = [
        arguments[index + len(gate.marker) :]
        for _, arguments in invocations
        if (index := _marker_index(arguments, gate)) is not None
    ]
    assert len(matches) == 1, (
        f"the {gate.name} gate must match exactly one invocation; "
        f"matched {len(matches)}"
    )
    return matches[0]


def subjects_by_gate(recordings: Recordings) -> dict[str, tuple[str, ...]]:
    """Return every gate's subjects from one set of recordings.

    Parameters
    ----------
    recordings : Recordings
        Recorded invocations keyed by the Makefile target that produced them.

    Returns
    -------
    dict[str, tuple[str, ...]]
        Each gate name mapped to the subjects its invocation received.
    """
    return {gate.name: _gate_subjects(gate, recordings[gate.target]) for gate in GATES}
