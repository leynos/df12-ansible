"""Print a local Lody session's process tree without exposing command arguments.

The command resolves the session through Lody's offline metadata, then reports
only the local agent processes that belong to it. Labels name interpreter entry
points; the remaining arguments stay hidden, and the result is a snapshot.
"""

import argparse
import sys
import uuid

import lody_session_tree_lody as lody_api
import lody_session_tree_procs as procs
import lody_session_tree_session as session

# The description is the launcher's original one-line summary, so the command
# help keeps the shape operators already know.
DESCRIPTION = (
    "Print a local Lody session's process tree without exposing command arguments."
)


def _tree_parser() -> argparse.ArgumentParser:
    """Build the command-line parser for the session tree report.

    Returns
    -------
    argparse.ArgumentParser
        Parser accepting a session UUID and an optional workspace selector.
    """
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("session_id", help="Lody session UUID")
    parser.add_argument("--workspace", help="Workspace ID, slug, or name")
    return parser


def _session_id(parser: argparse.ArgumentParser, value: str) -> str:
    """Normalise the session identifier, rejecting a non-UUID value.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        Parser used to report an invalid identifier.
    value : str
        Session identifier as written on the command line.

    Returns
    -------
    str
        The canonical UUID spelling.
    """
    try:
        return str(uuid.UUID(value))
    except ValueError:
        parser.error("session_id must be a UUID")
    return value


def _metadata_fields(meta: dict[str, object]) -> tuple[str, str]:
    """Extract the native session id and status type from the metadata.

    Parameters
    ----------
    meta : dict[str, object]
        Offline session metadata, which may carry unexpected shapes.

    Returns
    -------
    tuple[str, str]
        The native transcript id, empty when absent, and the status type.
    """
    native_id = meta.get("acpSessionId")
    if not isinstance(native_id, str):
        native_id = ""
    status = meta.get("status")
    status_type = status.get("type", "?") if isinstance(status, dict) else "?"
    return native_id, status_type


def _print_header(
    session_id: str,
    meta: dict[str, object],
    native_id: str,
    status_type: str,
) -> None:
    """Print the session identity lines before any process tree.

    Parameters
    ----------
    session_id : str
        Canonical session UUID.
    meta : dict[str, object]
        Offline session metadata.
    native_id : str
        Native transcript id, empty when unknown.
    status_type : str
        Session status type, or ``?`` when the metadata omits it.
    """
    agent = meta.get("agentType", "?")
    print(
        f"Session: {session_id}  agent: {agent}"
        f"  status: {status_type} (offline metadata; may lag the daemon)"
    )
    print(f"Native session: {native_id or 'unknown'}")
    print(f"Last session update: {lody_api.last_session_update(meta)}")


def main() -> int:
    """Render the session's local agent process tree.

    Returns
    -------
    int
        Zero when a tree was printed, one when no agent process matched, and
        two when Lody metadata could not be read.
    """
    parser = _tree_parser()
    args = parser.parse_args()
    args.session_id = _session_id(parser, args.session_id)
    try:
        meta = lody_api.session_metadata(args)
    except (OSError, RuntimeError) as error:
        print(f"lody-session-tree: {error}", file=sys.stderr)
        return 2
    native_id, status_type = _metadata_fields(meta)
    processes = procs.snapshot()
    candidates = session.session_candidates(processes, args.session_id, native_id)
    _print_header(args.session_id, meta, native_id, status_type)
    if not candidates:
        print(
            "No matching local agent process found (stopped, remote, or inaccessible)."
        )
        return 1
    roots = session.session_roots(
        candidates,
        processes,
        args.session_id,
        native_id,
    )
    session.render_tree(processes, roots, session.host_clock())
    print(
        "Only interpreter entry points shown; other arguments omitted. "
        "This is a snapshot."
    )
    return 0
