"""Render the installed ``lody-session-report`` output.

The text form groups sessions by the evidence that needs attention. Every
group prints a count, including when it is empty, so an absent category is
distinguishable from a category that was never evaluated.
"""

import argparse
import datetime as dt
import json


def emit(
    options: argparse.Namespace,
    rows: list[dict],
    now: dt.datetime,
    warnings: list[str],
) -> int:
    """Print the report in the requested form and derive the exit status.

    Parameters
    ----------
    options : argparse.Namespace
        Validated command-line options.
    rows : list[dict]
        Classified report rows.
    now : datetime
        Collection time reported with the output.
    warnings : list[str]
        Incomplete-evidence warnings collected during the run.

    Returns
    -------
    int
        Zero when no warning was recorded, otherwise one.
    """
    if options.json:
        print(
            json.dumps(
                {
                    "collected_at": now.isoformat(),
                    "sessions": rows,
                    "warnings": warnings,
                },
                indent=2,
            )
        )
    else:
        print_report(rows, now, warnings, options.minutes)
    return 1 if warnings else 0


def elapsed(seconds: float | None) -> str:
    """Format elapsed durations without pretending missing times are zero.

    Parameters
    ----------
    seconds : float | None
        Elapsed seconds, absent when the evidence is unknown.

    Returns
    -------
    str
        A compact day/hour/minute/second duration, or ``unknown``.
    """
    if seconds is None:
        return "unknown"
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    return (
        (f"{days}d " if days else "")
        + (f"{hours}h " if hours or days else "")
        + f"{minutes}m {seconds}s"
    )


def print_report(
    rows: list[dict],
    now: dt.datetime,
    warnings: list[str],
    minutes: float,
) -> None:
    """Print all requested groups, including sessions with incomplete evidence.

    Parameters
    ----------
    rows : list[dict]
        Classified report rows.
    now : datetime
        Collection time reported in the heading.
    warnings : list[str]
        Incomplete-evidence warnings collected during the run.
    minutes : float
        Inactivity threshold in minutes, used in group titles.
    """
    stamp = now.astimezone().isoformat(timespec="seconds")
    print(f"Lody session report · {stamp} · {len(rows)} non-archived sessions")
    for title, flag in _groups(minutes):
        selected = [row for row in rows if row[flag]]
        rule = "━" * min(80, len(title) + 6)
        print(f"\n{title} ({len(selected)})\n{rule}")
        for row in selected:
            print(f"{row['id']}  {row['workspace']}/{row['repository']}")
            print(f"  {_detail(row, flag)}")
        if not selected:
            print("None")
    other = [row for row in rows if _is_other(row)]
    print(f"\nOTHER / COMPLETION NOT ESTABLISHED ({len(other)})")
    for row in other:
        print(
            f"{row['id']}  {row['workspace']}/{row['repository']}"
            f"  state={row['state']}, outcome={row['outcome']}"
        )
    print(
        "\nHistory age uses visible assistant history plus local agent "
        "output/tool activity; heartbeats are excluded."
    )
    print(
        "Completion/error times come from retained latest-turn logs. "
        "Missing logs are unknown, not success."
    )
    for warning in warnings:
        print(f"WARNING: {warning}")


def _groups(minutes: float) -> list[tuple[str, str]]:
    """Return the report's group titles and their selection flags.

    Parameters
    ----------
    minutes : float
        Inactivity threshold in minutes, used in group titles.

    Returns
    -------
    list[tuple[str, str]]
        Group titles paired with the row flag that selects their members.
    """
    return [
        ("LATEST TURN ENDED IN ERROR", "latest_turn_error"),
        (f"UNDELIVERED / ORPHANED USER TURNS (IDLE >{minutes:g}m)", "orphaned_turn"),
        (f"ACTIVE >{minutes:g}m, NO ASSISTANT HISTORY", "missing_history"),
        (f"ACTIVE, HISTORY SILENT >{minutes:g}m", "stale_history"),
        ("ACTIVE SESSIONS", "active"),
        ("COMPLETED SESSIONS", "completed"),
    ]


def _detail(row: dict, flag: str) -> str:
    """Render the detail line for one selected row.

    Parameters
    ----------
    row : dict
        Classified report row.
    flag : str
        The group flag that selected the row.

    Returns
    -------
    str
        A single-line explanation of the row's evidence.
    """
    if flag == "orphaned_turn":
        return (
            f"pending {elapsed(row['pending_turn_age_seconds'])}; "
            f"user turn {row['pending_user_turn_id']} missing from local history"
        )
    if flag == "completed":
        return f"completed {elapsed(row['completion_age_seconds'])} ago"
    if flag == "latest_turn_error":
        return f"ended {row['ended_at']}; " + " ".join(str(row["error"]).split())[:180]
    return _runtime_detail(row)


def _runtime_detail(row: dict) -> str:
    """Render the runtime and history-age detail for an active session.

    Parameters
    ----------
    row : dict
        Classified report row.

    Returns
    -------
    str
        The runtime, its estimate marker, and the visible history age.
    """
    detail = f"runtime {elapsed(row['duration_seconds'])}" + (
        " (since prompt; estimated)" if row["duration_estimated_from_prompt"] else ""
    )
    detail += f"; history age {elapsed(row['history_age_seconds'])}"
    if not row["history_available"]:
        detail += "; history lookup unavailable"
    return detail


def _is_other(row: dict) -> bool:
    """Report whether a row lacks every classified state.

    Parameters
    ----------
    row : dict
        Classified report row.

    Returns
    -------
    bool
        Whether the row belongs in the miscellaneous list.
    """
    if row["active"] or row["completed"]:
        return False
    return not row["latest_turn_error"] and not row["orphaned_turn"]
