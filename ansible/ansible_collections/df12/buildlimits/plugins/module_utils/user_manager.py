# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Decide whether a running systemd user manager holds a required group.

Adding an account to a group changes nothing for a process that is already
running, and a user manager passes its own groups to every service it starts.
This module answers, without changing anything, whether the account holds the
group, whether the manager is running, and whether that running manager's
process credentials include the group. A role can then restart the manager
exactly when it is stale instead of on every run.

The decision reads the manager's ``/proc/<pid>/status`` entry, never the
account database alone: a correct account entry is not evidence that the
running manager is current. Account and group lookups are injected so a test
can supply a scripted name service while running the same decision.
"""

from __future__ import annotations

import dataclasses as dc
import time
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils import (
    proc_credentials,
    user_accounts,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    QueryError,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    optional_int,
    parse_show,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

SHOW_PROPERTIES = ("ActiveState", "SubState", "MainPID")
# A unit in a transitional state still owns the main process systemd reports,
# so its process credentials are the ones its services will inherit.
RUNNING_STATES = frozenset({"active", "activating", "reloading"})
EXIT_SUCCESS = 0


@dc.dataclass(frozen=True, slots=True)
class ManagerLimits:
    """The client-side bounds of one systemd query.

    Attributes
    ----------
    query_timeout : int
        The per-query bound in seconds; 0 leaves it unbounded.
    deadline_epoch : float
        The caller's absolute deadline in epoch seconds; 0 disables it. The
        remaining time is recomputed before every query, so a retry that
        starts at or after the deadline is refused without running systemd.
    """

    query_timeout: int = 0
    deadline_epoch: float = 0.0


DEFAULT_LIMITS = ManagerLimits()


@dc.dataclass(frozen=True, slots=True)
class ManagerState:
    """What one systemd query says about the manager's process.

    Attributes
    ----------
    unit : str
        The system unit that runs the manager.
    active_state : str
        The unit's ``ActiveState``, empty when it could not be read.
    sub_state : str
        The unit's ``SubState``, empty when it could not be read.
    pid : int
        The main process identifier, or 0 when there is none.
    credentials : proc_credentials.ProcessCredentials or None
        The main process's credentials, or ``None`` when it has exited.
    """

    unit: str
    active_state: str
    sub_state: str
    pid: int
    credentials: proc_credentials.ProcessCredentials | None

    @property
    def running(self) -> bool:
        """Report whether the manager has a live main process.

        Returns
        -------
        bool
            ``True`` when the unit is active or becoming active and its
            credentials were read. A transitional unit owns the process whose
            credentials its services inherit, so it is inspected the same way.
        """
        return self.active_state in RUNNING_STATES and self.credentials is not None


type RunCommand = cabc.Callable[[list[str]], tuple[int, str, str]]


def main_pid(properties: cabc.Mapping[str, str]) -> int:
    """Return the unit's main process identifier, or 0 when it has none.

    Parameters
    ----------
    properties : Mapping[str, str]
        The unit's properties.

    Returns
    -------
    int
        The identifier, or 0 for an empty or non-numeric value.

    Examples
    --------
    >>> main_pid({"MainPID": "42"}), main_pid({"MainPID": ""})
    (42, 0)
    """
    return optional_int(properties.get("MainPID")) or 0


def unit_properties(
    run_command: RunCommand, unit: str, limits: ManagerLimits = DEFAULT_LIMITS
) -> dict[str, str]:
    """Read the manager unit's state properties.

    Parameters
    ----------
    run_command : RunCommand
        Runs a command and returns its return code, stdout and stderr.
    unit : str
        The system unit that runs the manager.
    limits : ManagerLimits
        The client-side bound and absolute deadline. A bound stops a stalled
        systemd query from outliving the role's readiness deadline.

    Returns
    -------
    dict[str, str]
        The properties in :data:`SHOW_PROPERTIES`.

    Raises
    ------
    QueryError
        If systemd cannot describe the unit or the deadline has expired.
    """
    bound = limits.query_timeout
    if limits.deadline_epoch > 0:
        remaining = limits.deadline_epoch - time.time()
        if remaining <= 0:
            msg = (
                f"the readiness deadline passed before the query of {unit}; "
                "systemd was not asked again"
            )
            raise QueryError(msg)
        if bound > 0:
            bound = min(bound, max(int(remaining), 1))
    argv = ["systemctl", "show", unit, "--property=" + ",".join(SHOW_PROPERTIES)]
    if bound > 0:
        argv = ["timeout", str(bound), *argv]
    rc, out, err = run_command(argv)
    if rc != EXIT_SUCCESS:
        msg = f"systemctl show {unit} failed (rc={rc}): {err.strip()}"
        raise QueryError(msg)
    return parse_show(out)


def process_credentials(
    proc_root: Path, pid: int
) -> proc_credentials.ProcessCredentials | None:
    """Read one process's credentials.

    Parameters
    ----------
    proc_root : Path
        The proc filesystem.
    pid : int
        The process identifier.

    Returns
    -------
    ProcessCredentials or None
        The credentials, or ``None`` when the process has already exited.

    Raises
    ------
    QueryError
        If the process exists but its status entry cannot be read.
    """
    try:
        return proc_credentials.parse_status(
            (proc_root / str(pid) / "status").read_text()
        )
    except FileNotFoundError:
        return None
    except OSError as error:
        msg = f"cannot read the credentials of process {pid}: {error}"
        raise QueryError(msg) from error


def manager_state(
    run_command: RunCommand,
    unit: str,
    proc_root: Path,
    limits: ManagerLimits = DEFAULT_LIMITS,
) -> ManagerState:
    """Read the manager unit's state and its main process's credentials.

    Parameters
    ----------
    run_command : RunCommand
        Runs the systemd query.
    unit : str
        The system unit that runs the manager.
    proc_root : Path
        The proc filesystem.
    limits : ManagerLimits
        The client-side bound and absolute deadline for the systemd query.

    Returns
    -------
    ManagerState
        The unit's state and, when it has one, its main process's credentials.

    Raises
    ------
    QueryError
        If systemd cannot describe the unit or its status entry is unreadable.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the helpers.
    properties = unit_properties(run_command, unit, limits)
    pid = main_pid(properties)
    return ManagerState(
        unit=unit,
        active_state=properties.get("ActiveState", ""),
        sub_state=properties.get("SubState", ""),
        pid=pid,
        credentials=process_credentials(proc_root, pid) if pid else None,
    )


def holds_group(state: ManagerState, gid: int | None) -> bool:
    """Report whether the observed manager holds *gid*.

    Parameters
    ----------
    state : ManagerState
        The observed manager.
    gid : int or None
        The required group identifier.

    Returns
    -------
    bool
        ``True`` only when a required group exists and the credentials have it.
    """
    if gid is None or state.credentials is None:
        return False
    return state.credentials.has_group(gid)


@dc.dataclass(frozen=True, slots=True)
class ManagerQuery:
    """The inputs of one user-manager inspection.

    Attributes
    ----------
    user : str
        The account whose manager is inspected.
    group : str
        The group the running manager must hold.
    unit : str
        The system unit that runs the manager; derived when empty.
    proc_root : Path
        The proc filesystem.
    linger_root : Path
        The directory holding one marker file per lingering account.
    runtime_root : Path
        The directory holding one runtime directory per account.
    run_command : RunCommand
        Runs the systemd query.
    limits : ManagerLimits
        The client-side bound and absolute deadline for the systemd query.
    accounts : Callable[[], user_accounts.SystemAccounts]
        Supplies the account database, so a test can script it.
    """

    user: str
    group: str
    unit: str
    proc_root: Path
    linger_root: Path
    runtime_root: Path
    run_command: RunCommand
    limits: ManagerLimits = DEFAULT_LIMITS
    accounts: cabc.Callable[[], user_accounts.SystemAccounts] = (
        user_accounts.SystemAccounts
    )


def inspect(query: ManagerQuery) -> dict[str, object]:
    """Collect the account's and the running manager's group credentials.

    Parameters
    ----------
    query : ManagerQuery
        The account, group, paths and query runner to use.

    Returns
    -------
    dict[str, object]
        The module's return values.

    Raises
    ------
    QueryError
        If the unit's properties or the account's groups cannot be read.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the helpers
    # below, which this function only propagates.
    database = query.accounts()
    account = database.account(query.user)
    gid = database.group_id(query.group)
    member = gid is not None and gid in account.group_ids
    resolved_unit = query.unit or (
        f"user@{account.uid}.service" if account.uid is not None else ""
    )
    state = (
        manager_state(
            query.run_command,
            resolved_unit,
            query.proc_root,
            query.limits,
        )
        if account.exists
        else ManagerState(resolved_unit, "", "", 0, None)
    )
    has_group = holds_group(state, gid)
    return {
        "changed": False,
        "user": query.user,
        "uid": account.uid,
        "group": query.group,
        "gid": gid,
        "user_exists": account.exists,
        "group_exists": gid is not None,
        "account_member": member,
        "linger_enabled": (query.linger_root / query.user).exists(),
        "unit": resolved_unit,
        "runtime_dir": (
            str(query.runtime_root / str(account.uid))
            if account.uid is not None
            else ""
        ),
        "manager_active_state": state.active_state,
        "manager_sub_state": state.sub_state,
        "manager_pid": state.pid if state.running else 0,
        "manager_running": state.running,
        "manager_has_group": has_group,
        "stale": member and state.running and not has_group,
    }
