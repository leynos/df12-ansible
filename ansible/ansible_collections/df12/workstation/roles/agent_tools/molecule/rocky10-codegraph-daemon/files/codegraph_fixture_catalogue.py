#!/usr/bin/python3
"""Exercise a Lody catalogue permission transition against managed clients.

This fixture writes the upstream empty-catalogue shape and applies its real
directory chmod as the owner. It does not execute Lody's bundled JavaScript;
the transition's source is pinned in ADR 016. The rest of the check uses real
Git worktrees, the installed launcher, the engine's mount namespace, and
kernel inotify events inside the disposable Molecule container.
"""

from __future__ import annotations

import grp
import json
import os
import pathlib
import select
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixture commands use fixed tools and argv vectors.
import sys
import time
import typing as typ

from codegraph_fixture_clients import (
    collect_client_result,
    send_request,
    start_client,
)
from codegraph_fixture_repositories import FIRST_WORKTREE, LODY_REPOS
from codegraph_fixture_systemd import (
    CLIENT_TIMEOUT_SECONDS,
    OWNER_HOME,
    SERVICE,
    owner_argv,
    run_command,
    unit_properties,
)

CATALOGUE_ROOT = OWNER_HOME / ".lody"
STORAGE_ROOT = pathlib.Path("/data/shared-lody")
EVENTS = pathlib.Path("/var/lib/codegraph/fixture-events.jsonl")
EMPTY_CATALOGUE = {
    "version": 1,
    "identity": None,
    "machine": None,
    "workspaces": [],
    "sessions": [],
}
PRIVATE_CATALOGUE_MODE = 0o700
GROUP_READ_SEARCH = stat.S_IRGRP | stat.S_IXGRP


def _fail(message: str) -> typ.NoReturn:
    """Raise a diagnostic fixture failure.

    Raises
    ------
    RuntimeError
        Always, with the supplied failure detail.
    """
    raise RuntimeError(message)


def _request(
    process: subprocess.Popen[bytes], request_id: int, method: str, **params: str
) -> dict[str, object]:
    """Exchange one bounded fixture JSON-RPC request through the managed client.

    Returns
    -------
    dict[str, object]
        The matching JSON-RPC result object.
    """
    if process.stdin is None or process.stdout is None:
        _fail("managed client has no MCP stdio")
    payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    process.stdin.write(json.dumps(payload).encode() + b"\n")
    process.stdin.flush()
    ready, _, _ = select.select([process.stdout], [], [], CLIENT_TIMEOUT_SECONDS)
    if not ready:
        _fail(f"{method} received no MCP response")
    response = json.loads(process.stdout.readline())
    if response.get("id") != request_id or not isinstance(response.get("result"), dict):
        _fail(f"{method} returned an invalid response: {response!r}")
    return typ.cast("dict[str, object]", response["result"])


def _transition_catalogue_as_owner() -> None:
    """Write the upstream empty-catalogue shape, then chmod its parent 0700."""
    if not CATALOGUE_ROOT.samefile(STORAGE_ROOT):
        _fail("catalogue parent and storage root are not the same inode")
    catalogue = CATALOGUE_ROOT / "workspace-catalog.json"
    catalogue.write_text(json.dumps(EMPTY_CATALOGUE) + "\n", encoding="utf-8")
    CATALOGUE_ROOT.chmod(PRIVATE_CATALOGUE_MODE)
    if stat.S_IMODE(STORAGE_ROOT.stat().st_mode) != PRIVATE_CATALOGUE_MODE:
        _fail("catalogue chmod did not reach the bound storage inode")


def _owner_command(argv: list[str]) -> None:
    """Run an owner operation without a shell or inherited root privileges."""
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit fixture argv.
        owner_argv(argv),
        capture_output=True,
        check=False,
        timeout=30,
        shell=False,
    )
    if result.returncode:
        _fail(f"owner command {argv!r} failed: {result.stderr!r}")


def _require_shared_worktree(worktree: pathlib.Path) -> None:
    """Check the new path and source inherited the engine's read-only group."""
    shared_gid = grp.getgrnam("lody").gr_gid
    for path in (LODY_REPOS, *reversed(worktree.parents[0:-1]), worktree):
        if not path.is_relative_to(LODY_REPOS):
            continue
        _require_read_only_group(
            path,
            shared_gid,
            GROUP_READ_SEARCH,
            (
                "new worktree ancestor lacks shared read/search",
                "new worktree ancestor grants engine group write",
            ),
        )
    _require_read_only_group(
        worktree / "tracked.txt",
        shared_gid,
        stat.S_IRGRP,
        (
            "new source did not inherit read-only shared access",
            "new source grants engine group write",
        ),
    )


def _require_read_only_group(
    path: pathlib.Path,
    shared_gid: int,
    required_bits: int,
    messages: tuple[str, str],
) -> None:
    """Require the engine's shared group and deny its write bit on one path."""
    metadata = path.stat()
    if (
        metadata.st_gid != shared_gid
        or metadata.st_mode & required_bits != required_bits
    ):
        _fail(f"{messages[0]}: {path}")
    if metadata.st_mode & stat.S_IWGRP:
        _fail(f"{messages[1]}: {path}")


def _matches_source_event(
    record: dict[str, object], directory: pathlib.Path, marker: str
) -> bool:
    """Compare the exact event, indexed directory and created filename.

    Returns
    -------
    bool
        Whether the record proves the requested kernel source event.
    """
    observed = (record.get("event"), record.get("workspace"), record.get("name"))
    return observed == ("source-change", str(directory), marker)


def _watch_event(directory: pathlib.Path, marker: str, *, after: int) -> None:
    """Wait for the engine to record a real kernel event for one source file."""
    deadline = time.monotonic() + CLIENT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        records = [
            json.loads(line) for line in EVENTS.read_text(encoding="utf-8").splitlines()
        ]
        if any(
            _matches_source_event(row, directory, marker) for row in records[after:]
        ):
            return
        time.sleep(0.05)
    _fail(f"engine did not receive a source watch event for {marker}")


def _touch_and_observe(directory: pathlib.Path, marker: str) -> None:
    """Create one source file as the owner and require its engine watch event."""
    before = len(EVENTS.read_text(encoding="utf-8").splitlines())
    _owner_command(["touch", str(directory / marker)])
    _watch_event(directory, marker, after=before)


def _require_namespace_isolation(worktree: pathlib.Path) -> None:
    """Check the engine can read sources but cannot write or see owner files."""
    pid = unit_properties(SERVICE).get("MainPID", "")
    if not pid.isdigit() or pid == "0":
        _fail("managed engine has no main process")
    prefix = [
        "nsenter",
        f"--target={pid}",
        "--mount",
        "--",
        "runuser",
        "-u",
        "codegraph",
        "--",
    ]
    if (
        run_command([*prefix, "cat", str(worktree / "tracked.txt")]).stdout.strip()
        != b"fixture"
    ):
        _fail("engine could not read new worktree source")
    for forbidden in (
        ["touch", str(worktree / "engine-write-probe")],
        ["cat", str(OWNER_HOME / "outside repo" / "tracked.txt")],
    ):
        if run_command(prefix + forbidden, check=False).returncode == 0:
            _fail(f"engine namespace exposed forbidden path: {forbidden!r}")


def _index_existing_client(client: subprocess.Popen[bytes]) -> None:
    """Require the existing client to index before the catalogue changes."""
    if _request(client, 1, "fixture/index") != {"indexed": "fixture"}:
        _fail("existing client could not index before catalogue write")


def _transition_owner_catalogue() -> None:
    """Apply the owner transition without replacing the shared storage root."""
    root_inode = STORAGE_ROOT.stat().st_ino
    _owner_command(["chmod", "2750", str(CATALOGUE_ROOT)])
    _owner_command([sys.executable, str(pathlib.Path(__file__)), "--transition"])
    if STORAGE_ROOT.stat().st_ino != root_inode:
        _fail("catalogue write replaced the shared storage root")


def _confirm_existing_client(client: subprocess.Popen[bytes]) -> None:
    """Keep the existing client watching and querying after the chmod."""
    _touch_and_observe(
        FIRST_WORKTREE, f"catalogue-old-watch-{os.getpid()}-{time.time_ns()}"
    )
    if _request(client, 2, "fixture/query", term="fixture") != {"matches": ["fixture"]}:
        _fail("existing client lost its index after catalogue chmod")
    send_request(client, 3)


def _start_new_session() -> tuple[str, subprocess.Popen[bytes], pathlib.Path]:
    """Create a new worktree and start the second managed client on it.

    Returns
    -------
    tuple[str, subprocess.Popen[bytes], pathlib.Path]
        The new client's unit and process, and the worktree it serves.
    """
    worktree = LODY_REPOS / "project one" / "worktrees" / f"catalogue-{os.getpid()}"
    bare = LODY_REPOS / "project one" / "bare.git"
    _owner_command([
        "git",
        f"--git-dir={bare}",
        "worktree",
        "add",
        "--detach",
        str(worktree),
        "HEAD",
    ])
    _require_shared_worktree(worktree)
    unit, client = start_client(os.getpid() + 1, worktree)
    return unit, client, worktree


def _probe_new_session(client: subprocess.Popen[bytes], worktree: pathlib.Path) -> None:
    """Index, query, watch and namespace-probe the new client."""
    if _request(client, 4, "fixture/index") != {"indexed": "fixture"}:
        _fail("new managed client could not index after catalogue chmod")
    if _request(client, 5, "fixture/query", term="fixture") != {"matches": ["fixture"]}:
        _fail("new managed client could not query its index")
    _touch_and_observe(worktree, "catalogue-new-watch")
    _require_namespace_isolation(worktree)


def _report_transition(worktree: pathlib.Path) -> None:
    """Publish the completed scenario's evidence as one JSON line."""
    print(
        json.dumps(
            {
                "catalogue_root_mode": "0700",
                "new_worktree": str(worktree),
                "existing_client": "query and watch confirmed",
                "new_client": "index, query and watch confirmed",
            },
            sort_keys=True,
        )
    )


def _collect_client(unit: str, process: subprocess.Popen[bytes]) -> Exception | None:
    """Collect one client's exit, returning rather than raising a failure.

    Returns
    -------
    Exception | None
        The collection failure, or ``None`` when the client exited cleanly.
    """
    try:
        collect_client_result(unit, process, expected_status=0, close_stdin=True)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        return error
    return None


def _collect_clients(
    clients: tuple[tuple[str, subprocess.Popen[bytes] | None], ...],
) -> None:
    """Collect every live client, then re-raise the first failure.

    Raises
    ------
    OSError
        If a client's output pipe cannot be read.
    RuntimeError
        If a client exits unexpectedly.
    subprocess.TimeoutExpired
        If a client does not exit before the bounded timeout.
    """  # ruff: ignore[docstring-extraneous-exception] - the retained error is re-raised.
    failure: Exception | None = None
    for unit, process in clients:
        if process is None:
            continue
        error = _collect_client(unit, process)
        if failure is None:
            failure = error
    if failure is not None:
        raise failure


def _verify_transition() -> None:
    """Keep one client alive while a catalogue write and new session occur."""
    old_unit, old_client = start_client(os.getpid(), FIRST_WORKTREE)
    new_client: subprocess.Popen[bytes] | None = None
    new_unit = ""
    try:
        _index_existing_client(old_client)
        _transition_owner_catalogue()
        _confirm_existing_client(old_client)
        new_unit, new_client, worktree = _start_new_session()
        _probe_new_session(new_client, worktree)
        _report_transition(worktree)
    finally:
        _collect_clients(((new_unit, new_client), (old_unit, old_client)))


def _main() -> None:
    """Run the owner transition or the whole managed-client verification."""
    if sys.argv[1:] == ["--transition"]:
        _transition_catalogue_as_owner()
    elif not sys.argv[1:]:
        _verify_transition()
    else:
        sys.exit("usage: codegraph_fixture_catalogue.py [--transition]")


if __name__ == "__main__":
    _main()
