"""Tests for what the journald flush recovery script does about the state it finds."""

from __future__ import annotations

import pytest
from journald_flush_recovery_support import GIB, MIB, FakeHost, Result, load_script

SCRIPT = load_script()
POLICY = SCRIPT.Policy(max_runtime=512 * MIB, oversize="refuse", backoff=3600.0)
SHED = SCRIPT.Policy(max_runtime=512 * MIB, oversize="shed", backoff=3600.0)
INFO, NOTICE, ERROR = 6, 5, 3


@pytest.fixture
def host(tmp_path: object) -> FakeHost:
    """Return a host in the memory-only state with room to flush."""
    fake = FakeHost(root=tmp_path)  # type: ignore[arg-type]
    fake.stick()
    return fake


def _run(host: FakeHost, policy: object = POLICY) -> int:
    """Run the script against *host* and return its exit status."""
    return SCRIPT.run(host.environment(SCRIPT), policy)


def test_a_healthy_host_costs_nothing_and_says_nothing(host: FakeHost) -> None:
    """With the flag present, the script runs no command and logs nothing."""
    host.flag.parent.mkdir(parents=True, exist_ok=True)
    host.flag.touch()

    assert _run(host) == 0, "a healthy host is a success"
    assert host.calls == [], "no tool may be run when the flag is present"
    assert host.lines == [], "a healthy host must log nothing"


def test_a_volatile_host_is_left_alone(host: FakeHost) -> None:
    """Without persistent storage there is nothing to return to."""
    host.config = "[Journal]\nStorage=volatile\n"

    assert _run(host) == 0, "volatile storage is a success"
    assert host.calls_to("journalctl", "--flush") == [], "it must not flush"
    assert host.lines == [], "it must say nothing"


def test_the_flush_is_run_and_logged_for_a_person_to_find(host: FakeHost) -> None:
    """Acting leaves one line that names the tool and what it did."""
    assert _run(host) == 0, "a successful flush exits 0"

    assert host.calls_to("journalctl", "--flush") == [["journalctl", "--flush"]], (
        "the flush is the supported journalctl command"
    )
    lines = host.messages(INFO)
    assert len(lines) == 1, f"one line of record expected, got {lines}"
    assert lines[0].startswith("flushed "), lines[0]
    assert "memory only" in lines[0], "the line says why it acted"


def test_a_flush_that_fails_is_logged_apart_and_backs_off(host: FakeHost) -> None:
    """A failure is a distinct error line, and the next run waits."""
    host.flush = lambda _host: Result(returncode=1, stderr="Connection reset")

    assert _run(host) == 1, "a failed flush is a failure"
    errors = host.messages(ERROR)
    assert len(errors) == 1, f"one error line expected, got {errors}"
    assert errors[0].startswith("FAILED"), errors[0]
    assert "Connection reset" in errors[0], "the tool's complaint is kept"

    host.flush = lambda _host: pytest.fail("the back-off must stop a second flush")
    host.now += 60
    host.lines.clear()
    assert _run(host) == 0, "inside the back-off the run is a quiet success"
    assert host.lines == [], "and says nothing"

    host.flush = lambda h: h.complete_flush()
    host.now += 3600
    assert _run(host) == 0, "after the back-off it tries again"
    assert host.messages(INFO), "and the success is logged"
    assert not (host.state / "failed").exists(), "success forgets the failure"


def test_a_journald_restart_during_the_flush_is_reported(host: FakeHost) -> None:
    """The watchdog kills journald; the script says that is what happened."""
    host.invocations = ["before", "after"]
    host.flush = lambda _host: Result(returncode=1)

    assert _run(host) == 1, "a flush that restarted journald fails"
    assert "restarted" in host.messages(ERROR)[0], "the error names the restart"
    assert "watchdog" in host.messages(ERROR)[0], "and its likely cause"


def test_a_flush_that_leaves_the_runtime_journal_is_a_failure(host: FakeHost) -> None:
    """An exit status of 0 is not enough: the memory journal must be gone."""
    host.flush = lambda _host: Result()

    assert _run(host) == 1, "a flush that changed nothing is a failure"
    assert "still" in host.messages(ERROR)[0], "the error says the state remains"


def test_waiting_for_room_is_noted_once(host: FakeHost) -> None:
    """The first waiting run says what it needs; later ones are silent."""
    host.free = 10 * GIB

    assert _run(host) == 0, "waiting is not a failure"
    notes = host.messages(NOTICE)
    assert len(notes) == 1, f"one note expected, got {notes}"
    assert "waiting" in notes[0], notes[0]
    assert "SystemKeepFree" in notes[0], "the note explains the threshold"
    assert host.calls_to("journalctl", "--flush") == [], "no flush without room"

    host.lines.clear()
    assert _run(host) == 0, "still waiting"
    assert host.lines == [], "the second wait is quiet"

    host.free = 500 * GIB
    assert _run(host) == 0, "room appears"
    assert host.messages(INFO), "the flush happens once there is room"
    assert not (host.state / "waiting").exists(), "the note is forgotten"


def test_an_oversize_journal_is_refused_loudly_and_not_flushed(host: FakeHost) -> None:
    """Flushing more than the watchdog allows would get journald killed."""
    host.stick(runtime_bytes=GIB)

    assert _run(host) == 1, "a refusal is a failure so the unit shows as failed"
    assert "exceeds" in host.messages(ERROR)[0], "the error says why"
    assert "watchdog" in host.messages(ERROR)[0], "and what limit it protects"
    assert host.calls_to("journalctl", "--flush") == [], "it must not flush"


def test_shedding_vacuums_only_the_runtime_journal_and_logs_the_loss(
    host: FakeHost,
) -> None:
    """Shed drops the oldest archived runtime files, scoped to /run, then flushes."""
    host.stick(runtime_bytes=64 * MIB)
    for index in range(4):
        host.add_archived(f"system@0000-{index:016x}-0000.journal", 256 * MIB)

    assert _run(host, SHED) == 0, "shedding then flushing succeeds"

    vacuum = host.calls_to("journalctl", "--vacuum-size")
    assert len(vacuum) == 1, f"one vacuum expected, got {vacuum}"
    assert any(
        a == f"--directory={host.runtime / '0123456789abcdef'}" for a in vacuum[0]
    ), "the vacuum is scoped to the runtime journal, never the persistent one"
    notes = host.messages(NOTICE)
    assert any("discarded" in n for n in notes), f"the loss is logged: {notes}"
    assert host.messages(INFO), "the flush that followed is logged too"


def test_an_unreadable_journald_configuration_is_a_failure(host: FakeHost) -> None:
    """Without the effective settings the threshold is a guess; do not act."""
    host.runner = lambda argv, timeout: (  # type: ignore[method-assign]
        Result(returncode=1, stderr="no such file")
        if argv[0] == "systemd-analyze"
        else FakeHost.runner(host, argv, timeout)
    )

    assert _run(host) == 1, "the unknown configuration is a failure"
    assert "configuration" in host.messages(ERROR)[0], "the error names the cause"


def test_stale_stamps_are_forgotten_once_the_host_is_healthy(host: FakeHost) -> None:
    """A failure or wait from an earlier episode must not outlive it."""
    host.state.mkdir()
    (host.state / "failed").touch()
    (host.state / "waiting").touch()
    host.flag.parent.mkdir(parents=True, exist_ok=True)
    host.flag.touch()

    assert _run(host) == 0, "a healthy host is a success"
    assert not (host.state / "failed").exists(), "the failure stamp goes"
    assert not (host.state / "waiting").exists(), "the waiting stamp goes"


def test_the_command_line_builds_the_policy(tmp_path: object) -> None:
    """The unit passes its limits as options, with sizes in journald's grammar."""
    arguments = SCRIPT.parse_arguments([
        "--max-runtime-size",
        "256M",
        "--oversize",
        "shed",
        "--backoff-seconds",
        "900",
        "--state-dir",
        str(tmp_path),
    ])

    assert arguments.policy == SCRIPT.Policy(
        max_runtime=256 * MIB, oversize="shed", backoff=900.0
    ), "the options become the policy"
    assert str(arguments.paths.state_dir) == str(tmp_path), (
        "the state directory is kept"
    )
