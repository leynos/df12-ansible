"""Recorders and scripted collaborators for the catalogue-transition fixture.

The transition is a live container scenario. These helpers replace its managed
clients, owner commands, watch wait, permission checks and namespace probe with
recorders, so a test can assert the phase order, the shared evidence and the
collection order without a container.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import types
import typing as typ
from unittest import mock

from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import pathlib

    import pytest

SCENARIO_FILES = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/molecule/rocky10-codegraph-daemon/files"
)
CATALOGUE = SCENARIO_FILES / "codegraph_fixture_catalogue.py"
STORAGE_INODE = 4242


def load() -> types.ModuleType:
    """Load the catalogue fixture with its sibling modules importable.

    Returns
    -------
    types.ModuleType
        The executed scenario module.

    Raises
    ------
    AssertionError
        If the fixture path cannot produce an executable module spec.
    """
    added = str(SCENARIO_FILES) not in sys.path
    if added:
        sys.path.insert(0, str(SCENARIO_FILES))
    try:
        spec = importlib.util.spec_from_file_location(
            "codegraph_fixture_catalogue_under_test", CATALOGUE
        )
        assert spec is not None and spec.loader is not None, f"cannot load {CATALOGUE}"
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        if added:
            sys.path.remove(str(SCENARIO_FILES))
    return module


class Storage:
    """A shared storage root whose inode continuity is scripted."""

    def __init__(self, inode: int, *, replacement: int | None = None) -> None:
        """Report *inode* first and *replacement* on every later stat."""
        self.inode = inode
        self.replacement = replacement
        self.stats = 0

    def stat(self) -> types.SimpleNamespace:
        """Return the scripted inode and count the read.

        Returns
        -------
        types.SimpleNamespace
            A stat result carrying ``st_ino``.
        """
        self.stats += 1
        if self.stats > 1 and self.replacement is not None:
            return types.SimpleNamespace(st_ino=self.replacement)
        return types.SimpleNamespace(st_ino=self.inode)


class Recorder:
    """Scripted collaborators that record one scenario's calls."""

    def __init__(self) -> None:
        """Start with no actions and the passing request replies."""
        self.actions: list[tuple[object, ...]] = []
        self.replies: dict[int, dict[str, object]] = {
            1: {"indexed": "fixture"},
            2: {"matches": ["fixture"]},
            4: {"indexed": "fixture"},
            5: {"matches": ["fixture"]},
        }
        self.processes: dict[int, object] = {}
        self.requests: list[tuple[int, object]] = []
        self.collected: list[tuple[str, object]] = []
        self.fail_start: int | None = None
        self.fail_request: int | None = None
        self.fail_collect: set[str] = set()
        self.fail_namespace = False
        self.printed: list[str] = []

    def start(self, index: int, repository: pathlib.Path) -> tuple[str, object]:
        """Record one client start and script a failure when asked.

        Returns
        -------
        tuple[str, object]
            The transient unit name and the retained process stand-in.
        """
        self.actions.append(("start", index, repository))
        if self.fail_start == index:
            message = f"start {index} failed"
            raise RuntimeError(message)
        process = mock.Mock()
        self.processes[index] = process
        return f"unit-{index}", process

    def request(
        self, process: object, request_id: int, method: str, **_params: str
    ) -> dict[str, object]:
        """Record one request, its process and a scripted failure.

        Returns
        -------
        dict[str, object]
            The scripted JSON-RPC result for *request_id*.
        """
        self.actions.append(("request", request_id, method))
        self.requests.append((request_id, process))
        if self.fail_request == request_id:
            message = f"request {request_id} failed"
            raise RuntimeError(message)
        return self.replies[request_id]

    def send(self, _process: object, request_id: int) -> None:
        """Record one byte-exact request."""
        self.actions.append(("send", request_id))

    def owner_command(self, argv: list[str]) -> None:
        """Record one owner command."""
        self.actions.append(("owner", *argv))

    def watch(self, directory: pathlib.Path, marker: str, *, after: int) -> None:
        """Record one watch wait."""
        self.actions.append(("watch", directory, marker, after))

    def permissions(self, worktree: pathlib.Path) -> None:
        """Record one inherited-permission check."""
        self.actions.append(("permissions", worktree))

    def namespace(self, worktree: pathlib.Path) -> None:
        """Record one namespace probe, failing when scripted."""
        self.actions.append(("namespace", worktree))
        if self.fail_namespace:
            message = "namespace probe failed"
            raise RuntimeError(message)

    def collect(
        self,
        unit: str,
        process: object,
        *,
        expected_status: int,
        close_stdin: bool,
    ) -> tuple[bytes, bytes]:
        """Record one collection and the process handle it was given.

        Returns
        -------
        tuple[bytes, bytes]
            Empty captured stdout and stderr.
        """
        self.actions.append(("collect", unit))
        self.collected.append((unit, process))
        index = int(unit.removeprefix("unit-"))
        assert process is self.processes.get(index), (
            f"collection for {unit} received the wrong process handle"
        )
        assert expected_status == 0, expected_status
        assert close_stdin is True, close_stdin
        if unit in self.fail_collect:
            message = f"collecting {unit} failed"
            raise RuntimeError(message)
        return b"", b""

    def print_evidence(self, *args: object) -> None:
        """Record the evidence line in place of stdout."""
        self.actions.append(("evidence",))
        self.printed.append("".join(str(arg) for arg in args))


def install(
    monkeypatch: pytest.MonkeyPatch,
    catalogue: types.ModuleType,
    events: pathlib.Path,
) -> Recorder:
    """Replace the live collaborators and return their recorder.

    Returns
    -------
    Recorder
        The installed recorder.
    """
    recorder = Recorder()
    for name, replacement in {
        "start_client": recorder.start,
        "collect_client_result": recorder.collect,
        "_request": recorder.request,
        "send_request": recorder.send,
        "_owner_command": recorder.owner_command,
        "_watch_event": recorder.watch,
        "_require_shared_worktree": recorder.permissions,
        "_require_namespace_isolation": recorder.namespace,
        "print": recorder.print_evidence,
    }.items():
        monkeypatch.setattr(catalogue, name, replacement, raising=False)
    monkeypatch.setattr(catalogue, "STORAGE_ROOT", Storage(STORAGE_INODE))
    monkeypatch.setattr(catalogue, "EVENTS", events)
    monkeypatch.setattr(catalogue, "time", types.SimpleNamespace(time_ns=lambda: 1234))
    return recorder


def prepare(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> tuple[types.ModuleType, Recorder]:
    """Load the fixture, seed one event line and install the recorder.

    Returns
    -------
    tuple[types.ModuleType, Recorder]
        The scenario module and its installed recorder.
    """
    catalogue = load()
    events = tmp_path / "events.jsonl"
    events.write_text("seed\n", encoding="utf-8")
    return catalogue, install(monkeypatch, catalogue, events)


def expected_order(catalogue: types.ModuleType) -> list[tuple[object, ...]]:
    """Return the proven action order for one successful transition.

    Returns
    -------
    list[tuple[object, ...]]
        Every recorded action, in order.
    """
    pid = os.getpid()
    old_marker = f"catalogue-old-watch-{pid}-1234"
    worktree = catalogue.LODY_REPOS / "project one" / "worktrees" / f"catalogue-{pid}"
    bare = catalogue.LODY_REPOS / "project one" / "bare.git"
    return [
        ("start", pid, catalogue.FIRST_WORKTREE),
        ("request", 1, "fixture/index"),
        ("owner", "chmod", "2750", str(catalogue.CATALOGUE_ROOT)),
        ("owner", sys.executable, str(CATALOGUE), "--transition"),
        ("owner", "touch", f"{catalogue.FIRST_WORKTREE}/{old_marker}"),
        ("watch", catalogue.FIRST_WORKTREE, old_marker, 1),
        ("request", 2, "fixture/query"),
        ("send", 3),
        (
            "owner",
            "git",
            f"--git-dir={bare}",
            "worktree",
            "add",
            "--detach",
            str(worktree),
            "HEAD",
        ),
        ("permissions", worktree),
        ("start", pid + 1, worktree),
        ("request", 4, "fixture/index"),
        ("request", 5, "fixture/query"),
        ("owner", "touch", f"{worktree}/catalogue-new-watch"),
        ("watch", worktree, "catalogue-new-watch", 1),
        ("namespace", worktree),
        ("evidence",),
        ("collect", f"unit-{pid + 1}"),
        ("collect", f"unit-{pid}"),
    ]


def events_file(
    tmp_path: pathlib.Path, records: list[dict[str, object]]
) -> pathlib.Path:
    """Write one JSONL event file for the watch reader.

    Returns
    -------
    pathlib.Path
        The written event file.
    """
    path = tmp_path / "events.jsonl"
    path.write_text("".join(json_line(record) for record in records), encoding="utf-8")
    return path


def json_line(record: dict[str, object]) -> str:
    """Render one event record as a JSONL line.

    Returns
    -------
    str
        The record with a trailing newline.
    """
    return json.dumps(record) + "\n"


def fake_clock(values: list[float]) -> types.SimpleNamespace:
    """Return a time stand-in that yields the scripted monotonic values.

    Returns
    -------
    types.SimpleNamespace
        ``monotonic`` and ``sleep`` stand-ins.
    """
    remaining = iter(values)
    return types.SimpleNamespace(
        monotonic=lambda: next(remaining), sleep=lambda _seconds: None
    )
