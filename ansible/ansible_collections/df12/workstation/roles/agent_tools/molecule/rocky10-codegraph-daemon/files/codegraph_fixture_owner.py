#!/usr/bin/python3
"""Observe the owner's user manager while the engine's own quota is exhausted.

The isolation proof is one question with two halves: the ``codegraph`` UID can
be made to spend its whole inotify budget, and the owner's user manager is
unaffected while it does. This module is the second half. It asks the manager
whether it answers, asks the kernel whether the owner can still add a watch, and
creates the two transient scopes compiler work is shaped like.

Every durable effect says so in its name, and no query can reach one.
:func:`create_owner_watch` adds a watch through the probe child, and
:func:`create_owner_scopes` adds the two transient units, one of them through
the imported :func:`~codegraph_fixture_scopes.create_manager_scope`.
:func:`create_owner_evidence` is the composing entry point for a caller that
wants everything. :func:`manager_state`, :func:`scope_collected` and
:func:`observe_owner` only read, and the evidence query takes the watch answer
as data, so reading the evidence cannot be what spends a watch.

Each function reports its observation rather than raising, so a check that could
not run is a field the playbook names instead of a traceback from a helper.
"""

from __future__ import annotations

import errno
import json
import os
import pathlib
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import typing as typ

from codegraph_fixture_scopes import create_manager_scope, wait_for_collection
from codegraph_fixture_watches import run_bounded

if typ.TYPE_CHECKING:
    import collections.abc as cabc

SCOPE_UNIT = "cg-iso-scope.scope"
WRAPPER_UNIT = "cg-iso-wrapper.service"
MANAGER_STATES = frozenset({"running", "degraded"})
# The owner's probe is the `probe` subcommand of the module that dispatches it,
# so the owner adds the watch through the same code path the proof reads.
# ``codegraph_fixture_watches`` supplies the primitives; it is a library with
# no ``__main__``, and naming it here would run an empty script that exits
# zero, which is how this check silently became "the owner printed nothing".
INOTIFY_PATH = pathlib.Path(__file__).with_name("codegraph_fixture_inotify.py")
type Check = tuple[dict[str, object], bool]


def manager_state() -> Check:
    """Ask the owner's user manager whether it is still running.

    Returns
    -------
    Check
        ``state`` as the manager reports it and ``ok`` when that state is one
        the fixture accepts; otherwise ``ok`` is false and ``error`` explains
        why the manager did not answer acceptably.
    """
    try:
        answer = run_bounded(
            ["timeout", "10", "systemctl", "--user", "is-system-running"],
            as_owner=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return (
            {"state": "", "ok": False, "error": f"manager query failed: {error}"},
            False,
        )
    state = answer.stdout.strip()
    if state in MANAGER_STATES:
        return {"state": state, "ok": True}, True
    return (
        {
            "state": state,
            "ok": False,
            "error": f"owner manager answered {state!r}: {answer.stderr.strip()}",
        },
        False,
    )


def create_owner_watch() -> Check:
    """Add one inotify watch as the owner and report the kernel's answer.

    This runs the ``probe`` subcommand as the owner, so the watch is charged to
    the same UID whose quota the proof exhausts -- not to this helper's. It is a
    mutation: the watch lives until the child exits, and a caller that only
    wants to know whether the owner *can* add one still has to spend one.

    Returns
    -------
    Check
        ``errno`` the kernel returned to the owner's own watch attempt, zero
        when accepted; ``error`` when the probe itself could not run.
    """
    try:
        answered = run_bounded(
            ["/usr/bin/python3", str(INOTIFY_PATH), "probe"],
            as_owner=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {"errno": errno.EIO, "error": f"owner probe failed: {error}"}, False
    try:
        document = json.loads(answered.stdout)
    except json.JSONDecodeError:
        return (
            {"errno": errno.EIO, "error": f"owner probe printed {answered.stdout!r}"},
            False,
        )
    if not isinstance(document, dict):
        return (
            {"errno": errno.EIO, "error": f"owner probe printed {answered.stdout!r}"},
            False,
        )
    return document, document.get("errno") == 0


def create_scope() -> Check:
    """Create one transient scope under the owner's user manager.

    The scope is made from inside a transient service: a bare ``--scope`` run
    from root's cgroup would ask the manager to move a process it cannot own.
    This is the only mutation the owner's manager sees, so it is a subcommand
    of its own and reports status rather than the evidence a query reports.

    Returns
    -------
    Check
        ``returncode`` of the creating command, plus ``stderr`` or ``error``
        when the scope was not created.
    """
    try:
        created = run_bounded(
            [
                "systemd-run",
                "--user",
                "--wait",
                "--pipe",
                "--collect",
                "--quiet",
                "--service-type=exec",
                f"--unit={WRAPPER_UNIT}",
                "systemd-run",
                "--user",
                "--scope",
                "--collect",
                "--quiet",
                "-p",
                "CollectMode=inactive-or-failed",
                f"--unit={SCOPE_UNIT}",
                "/bin/true",
            ],
            as_owner=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return {"returncode": None, "error": f"scope creation failed: {error}"}, False
    if created.returncode == 0:
        return {"returncode": 0}, True
    return {"returncode": created.returncode, "stderr": created.stderr.strip()}, False


def scope_collected() -> Check:
    """Wait for the finished transient scope to disappear from the manager.

    Returns
    -------
    Check
        ``collected_after_seconds`` when the manager collected the scope;
        otherwise ``timeout`` is true and ``error`` or the unit name says what
        was still listed.
    """
    collected = wait_for_collection(SCOPE_UNIT)
    return collected, not collected.get("timeout")


def observe_owner(
    scopes: dict[str, dict[str, object]], watch: dict[str, object]
) -> dict[str, object]:
    """Report the owner's half of the evidence already gathered.

    This is a query: it only asks the manager and the kernel, so a caller can
    read it again after the mutations, and the checks it cannot make -- because
    a scope was never created or the manager never answered -- stay explicit
    ``skipped`` fields rather than disappearing. The watch answer arrives as
    data because adding the watch is a mutation; a query that added one while
    reporting it could not be re-run against the same budget.

    Parameters
    ----------
    scopes : dict[str, dict[str, object]]
        The scopes :func:`create_owner_scopes` created and their own reports.
    watch : dict[str, object]
        The document :func:`create_owner_watch` reported.

    Returns
    -------
    dict[str, object]
        ``manager_state``, ``owner_watch``, the generic scope's collection time
        and ``build_limits``: the same observation for the scope inside the
        compiler slice. A check that could not run leaves the failing value
        absent, which the playbook's assertions report.
    """
    manager, is_manager_ok = manager_state()
    collected: dict[str, object] = {"skipped": "no transient scope was created"}
    if scopes.get("generic", {}).get("returncode") == 0:
        collected, _ = scope_collected()
    limits_scope = scopes.get("build_limits", {"skipped": "manager unresponsive"})
    limits_collected: dict[str, object] = {"skipped": "no build-limits scope was made"}
    if "ActiveState" in limits_scope:
        limits_collected = wait_for_collection(str(limits_scope["unit"]))
    return {
        "manager": manager,
        "manager_state": manager.get("state", "") if is_manager_ok else "",
        "owner_watch": watch,
        "scope": scopes.get("generic", {"skipped": "manager unresponsive"}),
        "scope_collected_after_seconds": collected.get("collected_after_seconds"),
        "build_limits": {
            **limits_scope,
            "collected_after_seconds": limits_collected.get("collected_after_seconds"),
        },
    }


def create_owner_scopes() -> dict[str, dict[str, object]]:
    """Create the transient scopes the owner's evidence is read from.

    Both scopes are mutations the owner's manager performs, and both run only
    after the manager has answered, so a dead manager is reported as such rather
    than masked by a failed scope creation. The generic scope is the control;
    the build-limits one is the shape compiler work takes.

    Returns
    -------
    dict[str, dict[str, object]]
        The created scopes' own reports under ``generic`` and ``build_limits``,
        or the ``skipped`` reason a scope was not attempted.
    """
    _, is_manager_ok = manager_state()
    if not is_manager_ok:
        unanswered = {"skipped": "manager unresponsive"}
        return {"generic": dict(unanswered), "build_limits": dict(unanswered)}
    scope, _ = create_scope()
    return {"generic": scope, "build_limits": create_manager_scope(os.getpid(), 1)}


def create_owner_evidence() -> dict[str, object]:
    """Create the owner's watch and scopes, then report the evidence.

    This is the one call that performs every mutation the owner's half needs,
    named so a caller cannot read it as a query. :func:`observe_owner` is the
    read-only alternative for a caller that already holds both answers.

    Returns
    -------
    dict[str, object]
        The observation :func:`observe_owner` makes after the watch and the
        scopes exist.
    """
    watch, _ = create_owner_watch()
    return observe_owner(create_owner_scopes(), watch)


# The subcommands the playbook runs directly. `manager-state` and
# `scope-collected` only read; `create-scope` and `owner-watch` add a unit and
# a watch. The two mutating entries are the `create_`-named functions, so a
# caller can tell which is which from this table without reading the bodies,
# and the keys keep the names the playbook already invokes.
COMMANDS: typ.Final[dict[str, cabc.Callable[[], Check]]] = {
    "manager-state": manager_state,
    "owner-watch": create_owner_watch,
    "create-scope": create_scope,
    "scope-collected": scope_collected,
}
