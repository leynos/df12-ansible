"""Enumerate session inventories for the installed ``lody-session-report``.

The module turns workspace selectors into one de-duplicated, non-archived
session inventory and selects the sessions whose history the report must read.
Every read goes through the allowlisted Lody boundary.
"""

import argparse
import typing as typ

import lody_session_report_classify as classify_api
import lody_session_report_lody as lody_api
import lody_session_report_logs as logs_api

SESSION_LIMIT = 100000
INVENTORY_WARNING = "Inventory limit reached for {workspace}; results may be incomplete"


def enumerate_sessions(
    options: argparse.Namespace,
    progress: logs_api.Progress,
    warnings: list[str],
) -> list[dict]:
    """Enumerate non-archived sessions across the selected workspaces.

    Parameters
    ----------
    options : argparse.Namespace
        Validated command-line options.
    progress : logs_api.Progress
        Collector that reports which workspace is being read.
    warnings : list[str]
        Collector for incomplete evidence, appended in place.

    Returns
    -------
    list[dict]
        Non-archived session records, each tagged with its workspace.
    """
    workspaces = (
        unique(options.workspace) if options.workspace else _listed_workspaces(options)
    )
    sessions: list[dict] = []
    seen: set[str] = set()
    for workspace in workspaces:
        listed = _workspace_sessions(workspace, options, progress)
        _append_sessions(listed, workspace, sessions, seen)
        if len(listed) == SESSION_LIMIT:
            warnings.append(INVENTORY_WARNING.format(workspace=workspace))
    return sessions


def _workspace_sessions(
    workspace: str,
    options: argparse.Namespace,
    progress: logs_api.Progress,
) -> list[dict]:
    """Read one workspace's non-archived session inventory.

    Parameters
    ----------
    workspace : str
        Workspace selector to enumerate.
    options : argparse.Namespace
        Validated command-line options.
    progress : logs_api.Progress
        Collector that reports which workspace is being read.

    Returns
    -------
    list[dict]
        Every session the workspace returned, archived or not.
    """
    progress.update(f"Enumerating non-archived sessions: {workspace}")
    data = lody_api.cli(
        [
            "session",
            "list",
            "--workspace",
            workspace,
            "--limit",
            str(SESSION_LIMIT),
        ],
        options,
    )
    return typ.cast("list[dict]", data["sessions"])


def _append_sessions(
    listed: list[dict],
    workspace: str,
    sessions: list[dict],
    seen: set[str],
) -> None:
    """Append a workspace's new, non-archived sessions to the inventory.

    Parameters
    ----------
    listed : list[dict]
        Sessions the workspace returned.
    workspace : str
        Workspace the sessions belong to.
    sessions : list[dict]
        Inventory to extend in place.
    seen : set[str]
        Session identifiers already added, extended in place.
    """
    for session in listed:
        if session.get("isArchived") or _claim_session(session, seen):
            continue
        sessions.append({**session, "workspace": workspace})


def _claim_session(session: dict, seen: set[str]) -> bool:
    """Claim a session identifier, reporting whether it was already seen.

    Parameters
    ----------
    session : dict
        Session about to be added.
    seen : set[str]
        Identifiers already claimed, extended in place.

    Returns
    -------
    bool
        Whether the session was already present in the inventory.
    """
    session_id = session.get("id")
    if not isinstance(session_id, str):
        return False
    if session_id in seen:
        return True
    seen.add(session_id)
    return False


def unique(values: list[str]) -> list[str]:
    """Remove repeated selectors while preserving their input order.

    Parameters
    ----------
    values : list[str]
        Workspace selectors as written on the command line.

    Returns
    -------
    list[str]
        Each distinct selector once, in first-seen order.
    """
    return list(dict.fromkeys(values))


def _listed_workspaces(options: argparse.Namespace) -> list[str]:
    """Enumerate every accessible workspace, which always contacts Lody.

    Parameters
    ----------
    options : argparse.Namespace
        Validated command-line options.

    Returns
    -------
    list[str]
        Workspace identifiers from the daemon's live inventory.
    """
    data = lody_api.cli(["workspace", "list"], options)
    listed = typ.cast("list[dict]", data["workspaces"])
    return [workspace["id"] for workspace in listed]


def selected_sessions(sessions: list[dict]) -> list[dict]:
    """Select the sessions whose history this report must read.

    Parameters
    ----------
    sessions : list[dict]
        Non-archived session records.

    Returns
    -------
    list[dict]
        Active sessions and idle sessions with an unhandled user message.
    """
    return [session for session in sessions if _needs_history(session)]


def _needs_history(session: dict) -> bool:
    """Report whether a session's history can change this report.

    Parameters
    ----------
    session : dict
        One non-archived session record.

    Returns
    -------
    bool
        Whether the session is active or has an undelivered user message.
    """
    if _status_type(session) in classify_api.ACTIVE:
        return True
    if _status_type(session) != "idle":
        return False
    latest = session.get("latestUserMsgId")
    return bool(latest) and latest != session.get("lastHandledUserMsgId")


def _status_type(session: dict) -> object:
    """Read a session's status type without trusting its shape.

    Parameters
    ----------
    session : dict
        One session record.

    Returns
    -------
    object
        The status type, or ``None`` when the record carries none.
    """
    status = session.get("status", {})
    value = status.get("type") if isinstance(status, dict) else None
    return value if isinstance(value, str) else None
