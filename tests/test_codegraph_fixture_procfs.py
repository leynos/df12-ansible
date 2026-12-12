"""Unit tests for the CodeGraph fixture's procfs parsing and read-only queries.

``process_start_ticks`` and ``engine_uids`` read a temporary procfs tree, so the
awkward shapes a live kernel produces (a command name holding spaces and ``)``)
are covered without a real process. The system readers are checked to turn
procfs failures into values and to issue only read commands.

Run with::

    uv run pytest tests/test_codegraph_fixture_procfs.py
"""

from __future__ import annotations

import pathlib
import subprocess

import pytest
from codegraph_fixture_world import ENGINE_PID, Script, load_scenario_module

START_TICKS = 123456
# Fields 3..52 of stat follow the command name; field 22 is index 19 of them.
STAT_TAIL = ["S"] + ["0"] * 18 + [str(START_TICKS)] + ["0"] * 30


def _write_stat(root: pathlib.Path, comm: str) -> None:
    """Write a stat file whose command name is *comm*."""
    entry = root / str(ENGINE_PID)
    entry.mkdir(parents=True, exist_ok=True)
    (entry / "stat").write_text(f"{ENGINE_PID} ({comm}) {' '.join(STAT_TAIL)}\n")


@pytest.mark.parametrize(
    "comm",
    ["codegraph", "has space", "closing) paren", "evil) S 1 2 3 (x", "((nested))"],
)
def test_start_ticks_are_field_22_whatever_the_command_name(
    tmp_path: pathlib.Path, comm: str
) -> None:
    """The command name may hold spaces and ``)``; field 22 must still be found."""
    procfs = load_scenario_module("codegraph_fixture_procfs")
    _write_stat(tmp_path, comm)

    ticks = procfs.process_start_ticks(ENGINE_PID, tmp_path)

    assert ticks == START_TICKS, f"comm {comm!r}: got {ticks!r}"


def test_a_missing_process_has_no_start_ticks(tmp_path: pathlib.Path) -> None:
    """A vanished PID is ``None``, distinct from an unreadable entry."""
    procfs = load_scenario_module("codegraph_fixture_procfs")

    assert procfs.process_start_ticks(ENGINE_PID, tmp_path) is None, "must be gone"


def test_a_truncated_stat_line_raises_rather_than_guessing(
    tmp_path: pathlib.Path,
) -> None:
    """A short stat line is malformed data, not a start time."""
    procfs = load_scenario_module("codegraph_fixture_procfs")
    entry = tmp_path / str(ENGINE_PID)
    entry.mkdir()
    (entry / "stat").write_text(f"{ENGINE_PID} (x) S 1 2\n")

    with pytest.raises(IndexError):
        procfs.process_start_ticks(ENGINE_PID, tmp_path)


def test_every_uid_field_is_collected(tmp_path: pathlib.Path) -> None:
    """Real, effective, saved and filesystem UIDs are all reported."""
    procfs = load_scenario_module("codegraph_fixture_procfs")
    entry = tmp_path / str(ENGINE_PID)
    entry.mkdir()
    (entry / "status").write_text(
        "Name:\tcodegraph\nUid:\t991\t992\t993\t994\nGid:\t1\t1\t1\t1\n"
    )

    uids = procfs.engine_uids(ENGINE_PID, tmp_path)

    assert uids == {"991", "992", "993", "994"}, f"got {uids!r}"


def test_the_system_reader_turns_procfs_failures_into_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gone and unreadable are values the policy can tell apart."""
    queries = load_scenario_module("codegraph_fixture_queries")
    probe = queries.Probe

    monkeypatch.setattr(queries, "process_start_ticks", Script(None))
    assert queries.system_readers().start_ticks(ENGINE_PID) is probe.GONE, "gone"

    monkeypatch.setattr(queries, "process_start_ticks", Script(PermissionError("x")))
    assert queries.system_readers().start_ticks(ENGINE_PID) is probe.UNREADABLE, "stat"

    monkeypatch.setattr(queries, "cgroup_for", Script(PermissionError("x")))
    assert queries.system_readers().cgroup(ENGINE_PID) is probe.UNREADABLE, "cgroup"

    monkeypatch.setattr(queries, "engine_uids", Script(OSError("x")))
    assert queries.system_readers().uids(ENGINE_PID) is probe.UNREADABLE, "uids"


def test_the_system_unit_reader_demands_an_active_nonzero_main_pid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An inactive unit, a zero MainPID and junk all read as no MainPID."""
    queries = load_scenario_module("codegraph_fixture_queries")
    readers = queries.system_readers()
    cases = [
        ({"ActiveState": "active", "MainPID": "77", "ControlGroup": "/a"}, 77),
        ({"ActiveState": "activating", "MainPID": "77"}, None),
        ({"ActiveState": "active", "MainPID": "0"}, None),
        ({"ActiveState": "active", "MainPID": "x"}, None),
        ({}, None),
    ]
    for properties, expected in cases:
        monkeypatch.setattr(queries, "unit_properties", Script(properties))
        assert readers.unit().main_pid == expected, f"{properties!r}"


def test_the_query_path_issues_only_read_commands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Taking a snapshot must never start, stop or alter a unit."""
    queries = load_scenario_module("codegraph_fixture_queries")
    systemd = load_scenario_module("codegraph_fixture_systemd")
    argvs: list[list[str]] = []

    def record(
        argv: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        """Record an invocation and answer with an active engine."""
        argvs.append(list(argv))
        out = f"ActiveState=active\nMainPID={ENGINE_PID}\nControlGroup=/x\n"
        return subprocess.CompletedProcess(argv, 0, out.encode(), b"")

    monkeypatch.setattr(systemd, "run_command", record)
    monkeypatch.setattr(queries, "unit_properties", systemd.unit_properties)
    monkeypatch.setattr(queries, "read_events", Script([]))
    monkeypatch.setattr(queries, "engine_processes", Script(set()))
    monkeypatch.setattr(queries, "process_start_ticks", Script(1))
    monkeypatch.setattr(queries, "cgroup_for", Script("/x"))
    monkeypatch.setattr(queries, "engine_uids", Script(frozenset({"1"})))
    identity = queries.EngineIdentity(ENGINE_PID, 1)

    queries.take_snapshot(queries.system_readers(), identity)

    assert argvs, "the unit must have been read"
    verbs = {argv[argv.index("systemctl") + 2] for argv in argvs if "systemctl" in argv}
    assert verbs == {"show"}, f"only `systemctl show` may run; got {argvs!r}"
