"""Prove the fail-closed isolation boundary before any admission converge.

The checks are ordered from the cheapest host fact to the only one that
exercises Ansible: the synthetic runtime directory must be absent, the
``systemctl`` substitute must exist and resolve first on ``PATH``, and a
``systemd_service`` canary must reach that substitute. The last check is what
makes the boundary real, because ``ansible.builtin.systemd_service`` derives
``XDG_RUNTIME_DIR`` from the runner's effective uid rather than the synthetic
one.
"""

from __future__ import annotations

import pathlib
import shutil
import typing as typ

from admission_transition_state import IsolationPreflightError, event_argv
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from admission_transition_fakes import FakeCommands

CANARY_ROLE = "admission_transitions.contracts.canary"


def preflight(
    *,
    root: pathlib.Path,
    fakes: FakeCommands,
    synthetic_uid: str,
    collections_path: pathlib.Path,
) -> None:
    """Prove the fail-closed boundary before any admission converge.

    Parameters
    ----------
    root
        Example root the canary runner writes under.
    fakes
        The example's command substitutes.
    synthetic_uid
        Uid whose runtime directory must be absent.
    collections_path
        Disposable collections root holding the canary role.
    """
    _require_absent_runtime_directory(synthetic_uid)
    _require_substitute_on_path(fakes)
    _require_canary_reaches_substitute(root, fakes, collections_path)


def _require_absent_runtime_directory(synthetic_uid: str) -> None:
    """Reject a host where the synthetic runtime directory exists.

    Raises
    ------
    IsolationPreflightError
        If the synthetic runtime directory already exists.
    """
    runtime = pathlib.Path(f"/run/user/{synthetic_uid}")
    if runtime.exists():
        message = f"synthetic runtime directory {runtime} exists"
        raise IsolationPreflightError(message)


def _require_substitute_on_path(fakes: FakeCommands) -> None:
    """Require ``systemctl`` to resolve first to the substitute.

    Raises
    ------
    IsolationPreflightError
        If the substitute is absent or does not resolve first.
    """
    if not fakes.systemctl.exists():
        message = "the systemctl substitute is absent"
        raise IsolationPreflightError(message)
    resolved = shutil.which("systemctl")
    if (
        resolved is None
        or pathlib.Path(resolved).resolve() != fakes.systemctl.resolve()
    ):
        message = f"systemctl resolves to {resolved!r}, not the substitute"
        raise IsolationPreflightError(message)


def _require_canary_reaches_substitute(
    root: pathlib.Path, fakes: FakeCommands, collections_path: pathlib.Path
) -> None:
    """Require a ``systemd_service`` canary to reach the substitute.

    Raises
    ------
    IsolationPreflightError
        If the canary fails or leaves no substitute log entry.
    """
    before = len(fakes.events("systemctl"))
    canary = RoleHarness(
        root / "canary-runner",
        CANARY_ROLE,
        config=RoleHarnessConfig(repo_root=root, collections_path=collections_path),
    )
    result = canary.converge({})
    events = fakes.events("systemctl", before)
    saw_reload = any("daemon-reload" in event_argv(event) for event in events)
    if not result.is_successful() or not saw_reload:
        message = "the systemd_service canary did not reach the substitute"
        raise IsolationPreflightError(message)
