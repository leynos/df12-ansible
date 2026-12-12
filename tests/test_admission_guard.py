"""Behaviour spec for the guarded user-manager restart's predicate.

The storage migration repeats the compile-admission check in the same process
as the ``systemctl restart``, because [ADR 011] requires the second check
"immediately before" the stop and two Ansible tasks are seconds apart. This
module pins the predicate that decides it. The role's wiring of the guard is
specified separately in :mod:`test_admission_guard_role`.

The predicate reads counts, never readiness. ``build_limits.status.describe``
reports ``healthy`` while groups hold tokens, so a predicate built on it would
restart the manager mid-build. The counts it reads are the top-level ``held``,
the ``queued`` request list, and the ``groups`` list, whose every member holds
a token. A document that omits a count, a malformed one, and the empty output
a failed probe leaves are all refused, so an older supervisor fails closed
rather than reading as quiet.

[ADR 011]: docs/adrs/adr-0011-sccache-under-compile-admission.md

Run with::

    uv run pytest tests/test_admission_guard.py
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys

import pytest
from admission_guard_fixtures import (
    GUARD_PATH,
    LIVE_GROUP,
    MISSING,
    document,
    document_object,
    load_guard,
)

GUARD = load_guard()


def test_the_quiet_document_is_accepted() -> None:
    """A pool with no held token, no queue and no live group is quiet."""
    assert GUARD.is_quiet(document()), "the baseline document must be quiet"
    assert GUARD.exit_code(document()) == GUARD.QUIET, (
        "a quiet pool maps to the shell's success status"
    )
    assert GUARD.QUIET == 0, "success must be the shell's own zero"
    assert GUARD.BUSY == 3, "the refusal category is exit 3, which the role reports"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("held", 1, id="one-token-held"),
        pytest.param("held", 4, id="saturated"),
        pytest.param("queued", [{"request": 1}], id="one-request-waiting"),
        pytest.param("held", MISSING, id="held-absent"),
        pytest.param("queued", MISSING, id="queued-absent"),
        pytest.param("held", "0", id="held-text"),
        pytest.param("held", True, id="held-boolean"),
        pytest.param("queued", {}, id="queued-mapping"),
        pytest.param("queued", None, id="queued-null"),
        pytest.param("queued", "none waiting", id="queued-text"),
    ],
)
def test_a_top_level_count_decides_quiet(field: str, value: object) -> None:
    """A held token or a waiting request is never quiet, and neither is a gap.

    ``held`` is the token count and top-level ``queued`` is the list of waiting
    requests, so a missing one must not default to zero. A string count is not
    a count either: this supervisor emits integers, and accepting ``"0"``
    would accept any text that happens to convert.
    """
    reported = document(**{field: value})
    assert not GUARD.is_quiet(reported), f"{field}={value!r} must not read as quiet"
    assert GUARD.exit_code(reported) == GUARD.BUSY, (
        f"{field}={value!r} must map to the refusal status"
    )


@pytest.mark.parametrize(
    "state",
    [
        pytest.param("running", id="running"),
        pytest.param("draining", id="draining"),
        pytest.param("server-drain", id="server-drain"),
    ],
)
def test_a_live_group_decides_quiet(state: str) -> None:
    """Every group in the list blocks the restart, whatever its state.

    ``build_limits.status.describe`` lists each group under top-level
    ``groups``, and a group exists only while it holds a token, in one of the
    running, draining and server-drain states. Stopping the manager kills
    every user service, so a group still finishing its work is exactly the
    case ADR 011's drain guard exists to catch. The list itself is read, not
    a count inside an ``admission`` object, because the producer emits none.
    """
    reported = document(groups=[dict(LIVE_GROUP, state=state)])
    assert not GUARD.is_quiet(reported), (
        f"a live group in state {state!r} must not read as quiet"
    )
    assert GUARD.exit_code(reported) == GUARD.BUSY, (
        f"a live group in state {state!r} must map to the refusal status"
    )


@pytest.mark.parametrize(
    "reported",
    [
        pytest.param("", id="empty-probe-output"),
        pytest.param("   ", id="blank-probe-output"),
        pytest.param("build-limits-status: no supervisor", id="cli-diagnostic"),
        pytest.param("[]", id="json-list"),
        pytest.param("null", id="json-null"),
        pytest.param("0", id="json-number"),
        pytest.param('{"held": 0}', id="no-queue-or-groups"),
        pytest.param('{"held": 0, "queued": []}', id="no-groups"),
        pytest.param('{"held": 0, "groups": []}', id="no-queue"),
    ],
)
def test_unreadable_documents_are_not_quiet(reported: str) -> None:
    """An unreachable or older supervisor must read as a refusal.

    Empty output is what a failed probe leaves, and a supervisor too old to
    report the counts must not be trusted: both take the refusal path rather
    than restarting the manager on an assumption.
    """
    assert not GUARD.is_quiet(reported), f"{reported!r} must not read as quiet"
    assert GUARD.exit_code(reported) == GUARD.BUSY, (
        f"{reported!r} must map to the refusal status"
    )


def test_the_health_flag_never_decides_quiet() -> None:
    """``healthy`` is true while the pool is busy, so it cannot decide quiet.

    ``build_limits.status.describe`` reports ``healthy`` from the admission's
    own flag, which stays true while groups hold tokens. Changing only that
    flag must not change the verdict in either direction.
    """
    idle = document_object(healthy=False, health_reason="saturated")
    assert GUARD.is_quiet(json.dumps(idle)), (
        "an idle pool whose health flag is false is still quiet"
    )
    busy = document_object(
        held=4, queued=[{"request": 1}], healthy=True, groups=[dict(LIVE_GROUP)]
    )
    assert not GUARD.is_quiet(json.dumps(busy)), (
        "a saturated pool that calls itself healthy is not quiet"
    )


def test_the_guard_imports_nothing_outside_the_standard_library() -> None:
    """The guard runs under ``python3 -I`` on a possibly minimal host.

    ``-I`` drops the script's directory and the caller's ``PYTHONPATH`` from
    the import path, so a third-party import would fail at the exact moment
    the guard is supposed to protect the restart.

    The scan walks the parsed module rather than its lines, so a second name
    on one ``import`` statement and an import nested in a function are both
    seen. A line scan misses the second and mistakes the first for a single
    ``os,`` module, which only ever fails for the wrong reason.
    """
    imported: set[str] = set()
    for node in ast.walk(ast.parse(GUARD_PATH.read_text(encoding="utf-8"))):
        match node:
            case ast.Import(names=names):
                imported.update(alias.name.split(".")[0] for alias in names)
            case ast.ImportFrom(module=str() as module, level=0):
                imported.add(module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names), (
        f"the guard must import only standard-library modules; got {imported!r}"
    )


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        pytest.param(document(), 0, id="quiet"),
        pytest.param(document(held=4), 3, id="saturated"),
        pytest.param("", 3, id="empty-probe-output"),
    ],
)
def test_the_installed_guard_runs_as_a_script_under_an_isolated_interpreter(
    reported: str, expected: int
) -> None:
    """The guard must work under ``python3 -I <path>``, as the shell runs it.

    ``-I`` drops ``PYTHONPATH``, the script's directory and site packages from
    the import path, so a guard that only appears to work under pytest would
    fail on the host at the moment it guards the restart.
    """
    completed = subprocess.run(
        [sys.executable, "-I", str(GUARD_PATH)],
        input=reported,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == expected, (
        f"the guard must exit {expected} for {reported!r}; "
        f"stderr was {completed.stderr!r}"
    )
