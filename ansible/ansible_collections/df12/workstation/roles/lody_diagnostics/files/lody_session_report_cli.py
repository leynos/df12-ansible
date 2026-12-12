"""Report non-archived Lody sessions with visible collection progress.

Session data comes from Lody's local cache unless --sync refreshes it. Workspace
enumeration always queries Lody, so omitting --workspace still contacts the
daemon. History age includes local agent transcript activity, because Lody's
history-entry timestamp does not advance during streamed updates. Lody
operations are read-only. A disposable SQLite log index uses XDG_CACHE_HOME;
retained logs may not cover every session or turn.
"""

import argparse
import concurrent.futures
import datetime as dt
import math
import shutil
import sys

import lody_session_report_classify as classify_api
import lody_session_report_history as history_api
import lody_session_report_inventory as inventory_api
import lody_session_report_lody as lody_api
import lody_session_report_logs as logs_api
import lody_session_report_render as render_api
import lody_session_report_turns as turns_api

MAX_CLI_TIMEOUT_SECONDS = 300.0
MAX_WORKERS = 8


def _report_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for the session report.

    Returns
    -------
    argparse.ArgumentParser
        Parser accepting workspace filters, thresholds and output options.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workspace",
        action="append",
        help="Workspace selector; repeatable, default all accessible",
    )
    parser.add_argument(
        "--minutes", type=float, default=20, help="Inactivity threshold (default 20)"
    )
    parser.add_argument(
        "--timeout", type=float, default=60, help="Per-CLI timeout seconds"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=3,
        help="Concurrent read-only lookups (default 3)",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Sync CLI reads instead of using the local cache",
    )
    parser.add_argument(
        "--json", action="store_true", help="Emit JSON; progress stays on stderr"
    )
    caching = parser.add_mutually_exclusive_group()
    caching.add_argument(
        "--no-cache", action="store_true", help="Scan logs without SQLite"
    )
    caching.add_argument(
        "--rebuild-cache", action="store_true", help="Rebuild the disposable log index"
    )
    return parser


def _options() -> argparse.Namespace:
    """Parse and validate the command-line options.

    Returns
    -------
    argparse.Namespace
        Validated options, including the resolved Lody CLI path.
    """
    parser = _report_parser()
    options = parser.parse_args()
    if not _report_ranges(options.minutes, options.timeout, options.workers):
        parser.error(
            "minutes must be positive/finite, timeout 0\N{EN DASH}300s, "
            "workers 1\N{EN DASH}8"
        )
    options.lody = shutil.which("lody")
    if not options.lody:
        parser.error("lody is not on PATH")
    return options


def _report_ranges(minutes: float, timeout: float, workers: int) -> bool:
    """Report whether every numeric option is inside its supported range.

    Parameters
    ----------
    minutes : float
        Inactivity threshold in minutes.
    timeout : float
        Per-CLI timeout in seconds.
    workers : int
        Concurrent read-only lookup count.

    Returns
    -------
    bool
        Whether every option is acceptable.
    """
    return all((
        0 < minutes < math.inf,
        0 < timeout <= MAX_CLI_TIMEOUT_SECONDS,
        1 <= workers <= MAX_WORKERS,
    ))


def _collect_histories(
    selected: list[dict],
    options: argparse.Namespace,
    progress: logs_api.Progress,
    warnings: list[str],
) -> dict[str, dict]:
    """Read the selected sessions' histories with bounded concurrency.

    Parameters
    ----------
    selected : list[dict]
        Sessions whose history must be read.
    options : argparse.Namespace
        Validated command-line options.
    progress : logs_api.Progress
        Collector that reports collection progress.
    warnings : list[str]
        Collector for unavailable evidence, appended in place.

    Returns
    -------
    dict[str, dict]
        Updated session records keyed by session identifier.
    """
    done = 0
    label = "Collecting active and pending-turn histories"
    progress.update(label, done, len(selected))
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=options.workers)
    updates: dict[str, dict] = {}
    try:
        futures = {
            pool.submit(history_api.history_details, session, options): session
            for session in selected
        }
        for future in concurrent.futures.as_completed(futures):
            session = futures[future]
            try:
                updates[session["id"]] = future.result()
            except (
                OSError,
                RuntimeError,
                lody_api.subprocess.TimeoutExpired,
            ) as error:
                warnings.append(
                    f"{session['id']}: {type(error).__name__}; history unavailable"
                )
            done += 1
            progress.update(label, done, len(selected))
    except BaseException:
        # A context manager would block in __exit__ waiting for workers that are
        # still running CLI subprocesses; cancel them before unwinding.
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    pool.shutdown()
    return updates


def main() -> int:
    """Enumerate workspaces, scan logs, and query active histories with progress.

    Returns
    -------
    int
        Zero when the report was complete, otherwise one.
    """
    options = _options()
    warnings: list[str] = []
    with logs_api.Progress() as progress:
        progress.update("Enumerating workspaces")
        sessions = inventory_api.enumerate_sessions(options, progress, warnings)
        turns = turns_api.collect_turns(
            {session["id"] for session in sessions},
            progress,
            warnings,
            turns_api.CacheOptions(
                enabled=not options.no_cache,
                rebuild=options.rebuild_cache,
            ),
        )
        selected = inventory_api.selected_sessions(sessions)
        updates = _collect_histories(selected, options, progress, warnings)
        sessions = [updates.get(session["id"], session) for session in sessions]
        progress.update("Building report", len(sessions), len(sessions))
        now = dt.datetime.now(dt.UTC)
        rows = [
            classify_api.classify(
                session,
                turns.get(session["id"]),
                now,
                options.minutes,
            )
            for session in sessions
        ]
    return render_api.emit(options, rows, now, warnings)


def run() -> int:
    """Run the report, translating cancellation and lookup failures.

    Returns
    -------
    int
        The report's exit status, 130 after cancellation, or 2 after a failure.
    """
    try:
        return main()
    except KeyboardInterrupt:
        print("\nCollection cancelled.", file=sys.stderr)
        return 130
    except (OSError, RuntimeError, lody_api.subprocess.TimeoutExpired) as error:
        print(f"lody-session-report: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
