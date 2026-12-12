"""Fixtures shared by the admission guard's two contract modules.

The guard is installed by a root play and run as a script under
``python3 -I``, so nothing imports it statically: both test modules load it
by path from the checked-in file. This module holds that loader and the
document builder, so the behaviour spec and the role-wiring spec describe the
same guard from the same source.

Public API
----------
GUARD_PATH
    The checked-in guard file, which is also the role's ``copy`` source.

load_guard()
    Execute the guard by path and return it under a typed protocol.

document(**overrides)
    Return a quiet ``build-limits-status --json`` document with overrides.

document_object(**overrides)
    The same document as a mapping, for tests that edit one field.

LIVE_GROUP
    One entry of the top-level ``groups`` list: a group that holds a token.

MISSING
    Sentinel that removes a field, standing in for a supervisor that does not
    report it.
"""

from __future__ import annotations

import importlib.util
import json
import typing as typ

from conftest import REPO_ROOT

GUARD_PATH = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/files/admission_guard.py"
)

# A sentinel that removes a field instead of replacing it, because an older
# supervisor's document is a document with the field absent rather than null.
MISSING = object()

# One live group as ``build_limits.status.describe`` reports it: a member of
# the top-level ``groups`` list, whose every entry holds a token. Only the
# fields the guard's predicate looks at are kept, so a test that adds a group
# varies the shape that decides the verdict rather than the detail.
LIVE_GROUP: dict[str, object] = {
    "group": "g1",
    "state": "running",
    "cached": False,
}


class Guard(typ.Protocol):
    """The surface the role's shell uses, as the executed module provides it."""

    QUIET: int
    BUSY: int

    def is_quiet(self, document: str) -> bool:
        """Return whether a ``--json`` document reports a quiet pool."""

    def exit_code(self, document: str) -> int:
        """Return the shell status for one probe result."""


def load_guard() -> Guard:
    """Load the guard from its path, as the role's shell does.

    Returns
    -------
    Guard
        The executed module, with ``is_quiet``, ``exit_code``, ``QUIET`` and
        ``BUSY``.

    Raises
    ------
    AssertionError
        If the checked-in guard cannot be located as a Python module.
    """
    spec = importlib.util.spec_from_file_location("admission_guard", GUARD_PATH)
    if spec is None or spec.loader is None:
        msg = f"expected {GUARD_PATH} to be loadable as a Python module"
        raise AssertionError(msg)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return typ.cast("Guard", module)


def document_object(**overrides: object) -> dict[str, object]:
    """Return the fields of a quiet document with *overrides* applied.

    Parameters
    ----------
    **overrides : object
        Top-level fields to replace. Passing :data:`MISSING` removes the
        field, which is what a supervisor that does not report it emits.

    Returns
    -------
    dict[str, object]
        The document as a mapping, ready to serialize or edit.
    """
    # The fields ``build_limits.status.describe`` emits that the predicate
    # must not be fooled by, plus the three counts it reads. `healthy` is a
    # readiness flag and stays true while groups hold tokens, which is why a
    # test changes it and expects no change in the verdict.
    document: dict[str, object] = {
        "capacity": 2,
        "held": 0,
        "healthy": True,
        "health_reason": None,
        "queued": [],
        "groups": [],
    }
    for key, value in overrides.items():
        if value is MISSING:
            document.pop(key, None)
        else:
            document[key] = value
    return document


def document(**overrides: object) -> str:
    """Return the serialized quiet document with *overrides* applied.

    Returns
    -------
    str
        The JSON text ``build-limits-status --json`` would print.
    """
    return json.dumps(document_object(**overrides))
