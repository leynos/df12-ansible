#!/usr/bin/env python3
"""Stand-in CodeGraph engine for the managed Molecule fixtures.

It serves a Unix socket and holds a real inotify watch as the engine's UID, so
the admission and transition checks run against a real engine identity in the
container. It loads ``codegraph_fixture_requests.py`` by path, sibling first
and then the root-owned ``/opt/codegraph/fixture-support`` copy, under a
private module name, without reading or extending ``sys.path``.
"""

from __future__ import annotations

import argparse
import contextlib

# A deliberate, fixture-only exception to the repository's rule against
# `ctypes`: the standard library has no inotify binding, and the stand-in must
# hold a real watch so the verifier can attribute it to the engine's UID. It
# runs only inside the disposable Molecule container.
import ctypes
import importlib.util
import json
import os
import pathlib
import select
import signal
import socket
import struct
import sys
import threading
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_FIXTURE_HELPER = "codegraph_fixture_requests.py"
_FIXTURE_SUPPORT = pathlib.Path("/opt/codegraph/fixture-support")
_HELPER_MODULE = "_codegraph_fixture_requests"


def _load_answer_requests(
    script_directory: pathlib.Path | None = None,
    support_directory: pathlib.Path | None = None,
) -> cabc.Callable[..., None]:
    """Load the fixture request responder by path, never through ``sys.path``.

    A promoted engine has no sibling helper and uses the root-owned support
    copy; loading by path keeps a same-named module on ``sys.path`` out.

    Returns
    -------
    cabc.Callable[..., None]
        The helper's request responder.

    Raises
    ------
    FileNotFoundError
        If neither the sibling helper nor the support copy exists.
    ImportError
        If the located helper cannot produce an executable module spec.
    """
    script_directory = script_directory or pathlib.Path(__file__).resolve().parent
    support_directory = support_directory or _FIXTURE_SUPPORT
    candidates = (
        script_directory / _FIXTURE_HELPER,
        support_directory / _FIXTURE_HELPER,
    )
    # `filter` keeps the first existing candidate without adding a branch.
    helper_path = next(filter(pathlib.Path.is_file, candidates), None)
    if helper_path is None:
        message = f"fixture helper missing: {candidates[0]} or {candidates[1]}"
        raise FileNotFoundError(message)
    spec = importlib.util.spec_from_file_location(_HELPER_MODULE, helper_path)
    if spec is None or spec.loader is None:
        message = f"cannot load fixture helper {helper_path}"
        raise ImportError(message)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return typ.cast("cabc.Callable[..., None]", vars(module)["_answer_requests"])


_answer_requests = _load_answer_requests()

_stopping = threading.Event()
_event_lock = threading.Lock()
ENGINE_CONNECTION_EVENT = "connection"
# Engine state lives under its home, which the unit may write under
# `ProtectSystem=strict`; `/run/codegraph` is removed on every stop.
DEFAULT_EVENTS = "/var/lib/codegraph/fixture-events.jsonl"
WATCHED_DIRECTORY = pathlib.Path("/var/lib/codegraph")
IN_CREATE_OR_DELETE = 0x100 | 0x200
# Held for the process lifetime so the watch is charged to this UID until exit.
_inotify_descriptors: list[int] = []


def _record_event(event_path: pathlib.Path, record: cabc.Mapping[str, object]) -> None:
    """Append one fixture event without interleaving concurrent clients."""
    event_path.parent.mkdir(parents=True, exist_ok=True)
    with _event_lock, event_path.open("a", encoding="utf-8") as event_file:
        event_file.write(json.dumps(record, sort_keys=True) + "\n")


def _attached_workspace(stream: typ.BinaryIO, event_path: pathlib.Path) -> str | None:
    """Read the workspace from the first valid attach frame.

    Returns
    -------
    str | None
        The attached workspace, or ``None`` for an invalid frame.
    """
    attach_line = stream.readline()
    if not attach_line:
        return None
    try:
        attach = json.loads(attach_line)
    except json.JSONDecodeError:
        _record_event(event_path, {"event": "invalid-frame"})
        return None
    request = attach.get("cg_attach") if isinstance(attach, dict) else None
    workspace = request.get("workspace") if isinstance(request, dict) else None
    if not isinstance(workspace, str):
        _record_event(event_path, {"event": "invalid-attach"})
        return None
    return workspace


def _handle_client(
    connection: socket.socket,
    event_path: pathlib.Path,
    *,
    close_on_connect: bool,
    close_after_attach: bool,
) -> None:
    """Record the attach and answer newline-delimited JSON-RPC requests."""
    with connection:
        if close_on_connect:
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
            disconnect = {"event": "disconnect", "pid": os.getpid()}
            _record_event(event_path, disconnect)
            return
        with connection.makefile("rb") as stream:
            workspace = _attached_workspace(stream, event_path)
            if workspace is None:
                return
            attach = {"event": "attach", "pid": os.getpid(), "workspace": workspace}
            _record_event(event_path, attach)
            if not close_after_attach:
                _answer_requests(
                    connection,
                    stream,
                    (workspace, event_path),
                    (_record_event, _hold_inotify_watch, _start_source_observer),
                )


def _socket_is_already_served(
    socket_path: pathlib.Path, event_path: pathlib.Path
) -> bool:
    """Report whether a live process already accepts the managed socket.

    Returns
    -------
    bool
        Whether the existing socket accepted a probe connection.
    """
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.2)
            probe.connect(str(socket_path))
    except OSError:
        if socket_path.exists() or socket_path.is_socket():
            socket_path.unlink()
        return False
    served = {"event": "already-serving", "pid": os.getpid(), "argv": sys.argv}
    _record_event(event_path, served)
    return True


def _record_engine_start(event_path: pathlib.Path) -> None:
    """Record the listener PID, argv, and unified cgroup after binding."""
    try:
        cgroup = pathlib.Path("/proc/self/cgroup").read_text(encoding="ascii")
    except OSError:
        cgroup = ""
    start_event = {"event": "start", "pid": os.getpid(), "argv": sys.argv}
    start_event["cgroup"] = cgroup.strip()
    _record_event(event_path, start_event)


def _observe_source_changes(
    descriptor: int, directory: pathlib.Path, event_path: pathlib.Path
) -> None:
    """Record every kernel event read from an indexed source directory."""
    header = struct.Struct("iIII")
    while not _stopping.is_set():
        ready, _, _ = select.select([descriptor], [], [], 0.2)
        if ready and (events := os.read(descriptor, 4096)):
            offset = 0
            while offset < len(events):
                _watch, _mask, _cookie, name_length = header.unpack_from(events, offset)
                offset += header.size
                name = os.fsdecode(events[offset : offset + name_length].rstrip(b"\0"))
                offset += name_length
                record = {
                    "event": "source-change",
                    "workspace": str(directory),
                    "name": name,
                }
                _record_event(event_path, record)


def _hold_inotify_watch(
    event_path: pathlib.Path,
    directory: pathlib.Path = WATCHED_DIRECTORY,
) -> int | None:
    """Hold one real inotify watch as the engine's UID.

    An exhausted quota is recorded rather than fatal: the work is advisory.

    Returns
    -------
    int | None
        The retained descriptor, or None when the watch could not be installed.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    descriptor = libc.inotify_init1(0)
    watch = (
        libc.inotify_add_watch(descriptor, str(directory).encode(), IN_CREATE_OR_DELETE)
        if descriptor >= 0
        else -1
    )
    if watch < 0:
        error = ctypes.get_errno()
        if descriptor >= 0:
            os.close(descriptor)
        _record_event(event_path, {"event": "inotify-unavailable", "errno": error})
        return None
    _inotify_descriptors.append(descriptor)
    return descriptor


def _start_source_observer(
    descriptor: int, directory: pathlib.Path, event_path: pathlib.Path
) -> None:
    """Start observing an installed source watch for later changes."""
    threading.Thread(
        target=_observe_source_changes,
        args=(descriptor, directory, event_path),
        daemon=True,
    ).start()


def _bind_listener(
    socket_path: pathlib.Path, event_path: pathlib.Path
) -> socket.socket:
    """Bind the fixture listener and record ownership once it is ready.

    Returns
    -------
    socket.socket
        Listening Unix-domain socket.

    Raises
    ------
    OSError
        If socket creation or binding fails.
    """
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        # The unit's `UMask=0007` is what must make the socket reachable by the
        # `lody` group, and the verifier checks that, so leave the mode to umask.
        listener.bind(str(socket_path))
        listener.listen(64)
        listener.settimeout(0.2)
        _hold_inotify_watch(event_path)
        _record_engine_start(event_path)
    except OSError:
        listener.close()
        raise
    return listener


def _accept_clients(
    listener: socket.socket,
    event_path: pathlib.Path,
    *,
    close_on_connect: bool,
    close_after_attach: bool,
) -> None:
    """Accept clients until a signal asks the stand-in to stop.

    Raises
    ------
    OSError
        If accepting a connection fails before shutdown was requested.
    """
    while not _stopping.is_set():
        try:
            connection, _address = listener.accept()
        except TimeoutError:
            continue
        except OSError:
            if _stopping.is_set():
                return
            raise
        accepted = {"event": ENGINE_CONNECTION_EVENT, "pid": os.getpid()}
        _record_event(event_path, accepted)
        thread = threading.Thread(
            target=_handle_client,
            args=(connection, event_path),
            kwargs={
                "close_on_connect": close_on_connect,
                "close_after_attach": close_after_attach,
            },
            daemon=True,
        )
        thread.start()


def _serve(
    socket_path: pathlib.Path,
    event_path: pathlib.Path,
    *,
    close_on_connect: bool,
    close_after_attach: bool,
) -> int:
    """Bind one engine socket and serve fixture clients until stopped.

    Returns
    -------
    int
        Zero on shutdown or when another listener owns the socket, else one.
    """
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    if _socket_is_already_served(socket_path, event_path):
        return 0

    listener: socket.socket | None = None
    try:
        listener = _bind_listener(socket_path, event_path)
        _accept_clients(
            listener,
            event_path,
            close_on_connect=close_on_connect,
            close_after_attach=close_after_attach,
        )
    except OSError as error:
        print(f"fixture engine could not bind {socket_path}: {error}", file=sys.stderr)
        return 1
    finally:
        if listener is not None:
            listener.close()
        with contextlib.suppress(FileNotFoundError):
            socket_path.unlink()
    return 0


def main() -> int:
    """Run the stand-in engine used by launcher and Molecule tests.

    Returns
    -------
    int
        Zero after a requested shutdown or when another listener already owns
        the socket; one when the fixture cannot bind its socket.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--socket", type=pathlib.Path, required=True)
    # Recorded in argv only; ADR-008 measured the real exclusions and watches.
    parser.add_argument("--exclude", action="append", default=[], metavar="DIR")
    default_events = pathlib.Path(
        os.environ.get("CODEGRAPH_FIXTURE_EVENTS", DEFAULT_EVENTS)
    )
    parser.add_argument("--events", type=pathlib.Path, default=default_events)
    parser.add_argument("--close-on-connect", action="store_true")
    parser.add_argument("--close-after-attach", action="store_true")
    arguments = parser.parse_args()
    if not arguments.serve:
        parser.error("--serve is required")

    def stop(_signum: int, _frame: object) -> None:
        """Ask the fixture server loop to stop cleanly."""
        _stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    return _serve(
        arguments.socket,
        arguments.events,
        close_on_connect=arguments.close_on_connect,
        close_after_attach=arguments.close_after_attach,
    )


if __name__ == "__main__":
    raise SystemExit(main())
