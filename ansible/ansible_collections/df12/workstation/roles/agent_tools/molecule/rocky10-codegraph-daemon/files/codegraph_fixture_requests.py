"""Fixture-only index and query replies for the stand-in CodeGraph engine."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import socket
import sys
import time
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# While this file exists the stand-in accepts and reads every request but
# answers none, as the wedged engine in site issue 429 did. The
# liveness verifier creates and removes it; the engine only tests existence.
# The default is the dedicated engine user's state directory, which ordinary
# users cannot traverse. Unit-test stand-ins override the variable with an
# isolated path so they never stat the host's live directory.
UNRESPONSIVE_MARKER_ENV = "CODEGRAPH_FIXTURE_UNRESPONSIVE"
UNRESPONSIVE_MARKER = pathlib.Path(
    os.environ.get(UNRESPONSIVE_MARKER_ENV, "/var/lib/codegraph/fixture-unresponsive")
)

# The OOM recovery experiment arms this marker and then sends one
# `fixture/allocate` request. The handler consumes the marker before it
# allocates, so the engine that systemd starts after the kill cannot allocate
# again by itself; a second trigger needs a second deliberate arming. Like the
# unresponsive marker, the default path is in the engine's home, and unit-test
# stand-ins override it with an isolated path.
OOM_TRIGGER_ENV = "CODEGRAPH_FIXTURE_OOM_TRIGGER"
OOM_TRIGGER_MARKER = pathlib.Path(
    os.environ.get(OOM_TRIGGER_ENV, "/var/lib/codegraph/fixture-oom-trigger")
)
# Small chunks keep the growth observable and the cap bounded: the fixture
# ceiling the verifier installs is idle use plus 64 MiB, so a kill normally
# arrives within the first few chunks. If it does not, the cap and deadline
# end the process with a distinctive status rather than hanging the gate.
OOM_CHUNK_BYTES = 8 * 1024 * 1024
OOM_CAP_BYTES = 1024 * 1024 * 1024
OOM_SECONDS = 60.0
OOM_CAP_EXIT_STATUS = 75


def _index_source(
    workspace_context: tuple[str, pathlib.Path],
    callbacks: tuple[
        cabc.Callable[[pathlib.Path, dict[str, object]], None],
        cabc.Callable[[pathlib.Path, pathlib.Path], int | None],
        cabc.Callable[[int, pathlib.Path, pathlib.Path], None],
    ],
) -> tuple[str | None, dict[str, object]]:
    """Read and watch the source before publishing an indexed result.

    Returns
    -------
    tuple[str | None, dict[str, object]]
        Indexed text and response, or no new index and an error response.
    """
    workspace, event_path = workspace_context
    record_event, hold_watch, start_observer = callbacks
    source = pathlib.Path(workspace) / "tracked.txt"
    try:
        text = source.read_text(encoding="utf-8").strip()
        descriptor = hold_watch(event_path, source.parent)
    except OSError as error:
        return None, {"error": str(error)}
    if descriptor is None:
        return None, {"error": "the engine could not watch the source directory"}
    try:
        start_observer(descriptor, source.parent, event_path)
        record_event(event_path, {"event": "source-watch", "workspace": workspace})
    except OSError as error:
        return text, {"error": str(error)}
    return text, {"indexed": text}


def _query_source(
    request: dict[str, object], indexed_text: str | None
) -> dict[str, object]:
    """Return matches for the latest successfully indexed source.

    Returns
    -------
    dict[str, object]
        Matching source text, or an empty match list.
    """
    params = request.get("params")
    term = params.get("term") if isinstance(params, dict) else None
    matches = (
        [indexed_text]
        if indexed_text and isinstance(term, str) and term in indexed_text
        else []
    )
    return {"matches": matches}


def _withheld_every_answer(
    request_stream: typ.BinaryIO,
    event_path: pathlib.Path,
    record_event: cabc.Callable[[pathlib.Path, dict[str, object]], None],
) -> bool:
    """Drain the client without answering while the unresponsive marker exists.

    Returns
    -------
    bool
        Whether the marker was present, so the requests went unanswered.
    """
    if not UNRESPONSIVE_MARKER.exists():
        return False
    record_event(event_path, {"event": "unresponsive"})
    for _request_line in request_stream:
        continue
    return True


def _allocate_until(deadline: float) -> tuple[list[bytearray], int]:
    """Allocate page-touched chunks up to the cap or the deadline.

    Every page of every chunk is written: an untouched ``bytearray`` can stay
    on the shared zero page and never be charged, which would let the process
    outlive its ceiling.

    Returns
    -------
    tuple[list[bytearray], int]
        The retained chunks and the bytes they hold. The caller must keep the
        list alive, because freeing a chunk would return its charge.
    """
    chunks: list[bytearray] = []
    allocated = 0
    while allocated < OOM_CAP_BYTES and time.monotonic() < deadline:
        chunk = bytearray(OOM_CHUNK_BYTES)
        chunk[::4096] = b"\x01" * (OOM_CHUNK_BYTES // 4096)
        chunks.append(chunk)
        allocated += OOM_CHUNK_BYTES
    return chunks, allocated


def _exhaust_memory(
    event_path: pathlib.Path,
    record_event: cabc.Callable[[pathlib.Path, dict[str, object]], None],
) -> bool:
    """Consume the trigger marker and allocate until the kernel OOM-kills us.

    The allocation stays in this process, so the kernel charges it, and the
    kill, to the engine's own cgroup.

    Returns
    -------
    bool
        Whether the request was armed. A return means the marker was absent;
        an armed request never returns, because the process is either
        OOM-killed or exits with :data:`OOM_CAP_EXIT_STATUS`.
    """
    try:
        OOM_TRIGGER_MARKER.unlink()
    except FileNotFoundError:
        return False
    record_event(event_path, {"event": "oom-trigger", "pid": os.getpid()})
    chunks, allocated = _allocate_until(time.monotonic() + OOM_SECONDS)
    record_event(
        event_path,
        {"event": "oom-cap", "bytes": allocated, "chunks": len(chunks)},
    )
    os._exit(OOM_CAP_EXIT_STATUS)


def _dispatch_request(
    request: dict[str, object],
    workspace_context: tuple[str, pathlib.Path],
    callbacks: tuple[
        cabc.Callable[[pathlib.Path, dict[str, object]], None],
        cabc.Callable[[pathlib.Path, pathlib.Path], int | None],
        cabc.Callable[[int, pathlib.Path, pathlib.Path], None],
    ],
    indexed_text: str | None,
) -> tuple[dict[str, object], str | None]:
    """Answer one fixture request and carry the current index forward.

    Returns
    -------
    tuple[dict[str, object], str | None]
        The result to reply with, and the index text the next request sees.
    """
    match request.get("method"):
        case "fixture/index":
            new_text, result = _index_source(workspace_context, callbacks)
            # Only a successful index replaces the text this connection already
            # published. A read that succeeded but could not be watched still
            # returns an error, and must not publish its text either.
            if new_text is not None and "error" not in result:
                indexed_text = new_text
            return result, indexed_text
        case "fixture/query":
            return _query_source(request, indexed_text), indexed_text
        case "fixture/allocate":
            # An armed allocation never returns: the process is OOM-killed or
            # exits at the cap. Reaching the reply means no marker was armed.
            _exhaust_memory(workspace_context[1], callbacks[0])
            return {"error": "the allocate trigger is not armed"}, indexed_text
        case _:
            return {"fixture": True}, indexed_text


def _answer_requests(
    connection: socket.socket,
    request_stream: typ.BinaryIO,
    workspace_context: tuple[str, pathlib.Path],
    callbacks: tuple[
        cabc.Callable[[pathlib.Path, dict[str, object]], None],
        cabc.Callable[[pathlib.Path, pathlib.Path], int | None],
        cabc.Callable[[int, pathlib.Path, pathlib.Path], None],
    ],
) -> None:
    """Read source, retain its watch, and answer fixture index and query calls.

    While :data:`UNRESPONSIVE_MARKER` exists, every request is read and
    dropped until the client hangs up, so the client sees a live socket that
    never answers. An armed ``fixture/allocate`` request ends the process
    instead, which is how the recovery experiment reaches the memory ceiling.
    """
    if _withheld_every_answer(request_stream, workspace_context[1], callbacks[0]):
        return
    indexed_text: str | None = None
    for request_line in request_stream:
        try:
            request = json.loads(request_line)
        except json.JSONDecodeError:
            continue
        if not isinstance(request, dict) or "id" not in request:
            continue
        result, indexed_text = _dispatch_request(
            request, workspace_context, callbacks, indexed_text
        )
        response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
        connection.sendall(
            json.dumps(response, separators=(",", ":")).encode("utf-8") + b"\n"
        )


class Exchange(typ.NamedTuple):
    """One client exchange with a fixture engine.

    A named tuple rather than a dataclass: the Molecule tests load this module
    by path without registering it in `sys.modules`, and `dataclass(slots=True)`
    reads the defining module from there.

    Attributes
    ----------
    socket_path
        Unix socket the stand-in engine listens on.
    workspace
        Workspace named in the first ``cg_attach`` frame.
    requests
        JSON-RPC request objects, each carrying an ``id``.
    timeout
        Seconds one socket operation may take.
    expect_replies
        Whether to read one reply per request. The one-shot allocate request
        deliberately ends the engine process, so it expects no reply.
    """

    socket_path: str | os.PathLike[str]
    workspace: str
    requests: cabc.Iterable[dict[str, object]]
    timeout: float = 10.0
    expect_replies: bool = True


def send_requests(exchange: Exchange) -> list[dict[str, object]]:
    """Attach to a fixture engine and exchange newline-delimited JSON-RPC.

    Parameters
    ----------
    exchange
        The socket, workspace, requests, and reply expectation to use.

    Returns
    -------
    list[dict[str, object]]
        Decoded replies in request order; empty when replies are not expected.

    Raises
    ------
    ConnectionError
        If the engine closes the connection before answering an expected
        reply. Socket failures surface as the ``OSError`` subclasses the
        ``socket`` module raises.
    """
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(exchange.timeout)
        connection.connect(os.fspath(exchange.socket_path))
        with connection.makefile("rwb") as stream:
            attach = {"cg_attach": {"workspace": exchange.workspace}}
            stream.write(json.dumps(attach).encode("utf-8") + b"\n")
            stream.flush()
            replies: list[dict[str, object]] = []
            for request in exchange.requests:
                stream.write(json.dumps(request).encode("utf-8") + b"\n")
                stream.flush()
                if not exchange.expect_replies:
                    continue
                reply = stream.readline()
                if not reply:
                    msg = "the fixture engine closed the connection without a reply"
                    raise ConnectionError(msg)
                replies.append(typ.cast("dict[str, object]", json.loads(reply)))
            return replies


def main(argv: list[str] | None = None) -> int:
    r"""Run one fixture client exchange from the command line.

    Parameters
    ----------
    argv
        Arguments to parse; ``None`` reads ``sys.argv``.

    Returns
    -------
    int
        Zero after the exchange completes.

    Examples
    --------
    Prove the recovered engine answers a query::

        codegraph_fixture_requests.py --socket /run/codegraph/cg-engine.sock \
            --workspace /opt/codegraph/liveness-probe \
            --request '{"jsonrpc": "2.0", "id": 1, "method": "fixture/query"}'
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--request", action="append", default=[], metavar="JSON")
    parser.add_argument("--no-replies", action="store_true")
    parser.add_argument("--timeout", type=float, default=10.0)
    arguments = parser.parse_args(argv)
    try:
        requests = [json.loads(request) for request in arguments.request]
    except json.JSONDecodeError as error:
        parser.error(f"--request is not valid JSON: {error}")
    for request in requests:
        # The engine ignores anything without an id, so a client that sends
        # one would silently dispatch nothing.
        if not isinstance(request, dict) or "id" not in request:
            parser.error("each --request must be a JSON object with an 'id'")
    replies = send_requests(
        Exchange(
            socket_path=arguments.socket,
            workspace=arguments.workspace,
            requests=requests,
            timeout=arguments.timeout,
            expect_replies=not arguments.no_replies,
        )
    )
    print(json.dumps(replies))
    return 0


if __name__ == "__main__":
    sys.exit(main())
