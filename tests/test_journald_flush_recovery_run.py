"""Tests for what the journald flush recovery script does about the state it finds."""

from __future__ import annotations

import importlib
import typing as typ

import pytest
from journald_flush_recovery_support import GIB, MIB, FakeHost, Result, load_script

if typ.TYPE_CHECKING:
    from pathlib import Path

SCRIPT = load_script()
POLICY = SCRIPT.Policy(max_runtime=512 * MIB, oversize="refuse", backoff=3600.0)
INFO, NOTICE, ERROR = 6, 5, 3


@pytest.fixture
def host(tmp_path: Path) -> FakeHost:
    """Build a host in the memory-only state with room that has settled.

    Parameters
    ----------
    tmp_path : Path
        Disposable root standing in for ``/``.

    Returns
    -------
    FakeHost
        The host.
    """
    fake = FakeHost(root=tmp_path)
    fake.stick()
    fake.settle()
    return fake


def _run(host: FakeHost, policy: object = POLICY) -> int:
    """Run the script against *host*.

    Returns
    -------
    int
        The script's exit status.
    """
    return SCRIPT.run(host.environment(SCRIPT), policy)


class TestRecoveryRun:
    """What one run does, from the state it finds to the line it leaves."""

    def test_a_healthy_host_costs_nothing_and_says_nothing(
        self, host: FakeHost
    ) -> None:
        """With the flag present, the script runs no command and logs nothing.

        Parameters
        ----------
        host : FakeHost
            A host in the memory-only state, made healthy by the test.
        """
        host.flag.parent.mkdir(parents=True, exist_ok=True)
        host.flag.touch()

        assert _run(host) == 0, "a healthy host is a success"
        assert host.calls == [], "no tool may be run when the flag is present"
        assert host.lines == [], "a healthy host must log nothing"

    def test_a_volatile_host_is_left_alone(self, host: FakeHost) -> None:
        """Without persistent storage there is nothing to return to.

        Parameters
        ----------
        host : FakeHost
            A host whose configuration the test makes volatile.
        """
        host.config = "[Journal]\nStorage=volatile\n"

        assert _run(host) == 0, "volatile storage is a success"
        assert host.calls_to("journalctl", "--flush") == [], "it must not flush"
        assert host.lines == [], "it must say nothing"

    def test_the_flush_is_run_and_logged_for_a_person_to_find(
        self, host: FakeHost
    ) -> None:
        """Acting leaves one line that names the tool and what it did.

        Parameters
        ----------
        host : FakeHost
            A host in the memory-only state with room.
        """
        assert _run(host) == 0, "a successful flush exits 0"

        assert host.calls_to("journalctl", "--flush") == [["journalctl", "--flush"]], (
            "the flush is the supported journalctl command"
        )
        lines = host.messages(INFO)
        assert len(lines) == 1, f"one line of record expected, got {lines}"
        assert lines[0].startswith("flushed "), lines[0]
        assert "memory only" in lines[0], "the line says why it acted"

    def test_a_flush_that_fails_is_logged_apart_and_backs_off(
        self, host: FakeHost
    ) -> None:
        """A failure is a distinct error line, and the next run waits.

        Parameters
        ----------
        host : FakeHost
            A host whose flush the test makes fail.
        """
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

    def test_a_journald_restart_during_the_flush_is_reported(
        self, host: FakeHost
    ) -> None:
        """The watchdog kills journald; the script says that is what happened.

        Parameters
        ----------
        host : FakeHost
            A host whose journald changes invocation during the flush.
        """
        host.invocations = ["before", "after"]
        host.flush = lambda _host: Result(returncode=1)

        assert _run(host) == 1, "a flush that restarted journald fails"
        assert "restarted" in host.messages(ERROR)[0], "the error names the restart"
        assert "watchdog" in host.messages(ERROR)[0], "and its likely cause"

    def test_a_flush_that_leaves_the_runtime_journal_is_a_failure(
        self, host: FakeHost
    ) -> None:
        """An exit status of 0 is not enough: the memory journal must be gone.

        Parameters
        ----------
        host : FakeHost
            A host whose flush reports success and changes nothing.
        """
        host.flush = lambda _host: Result()

        assert _run(host) == 1, "a flush that changed nothing is a failure"
        assert "still" in host.messages(ERROR)[0], "the error says the state remains"

    def test_waiting_for_room_is_noted_once(self, host: FakeHost) -> None:
        """The first waiting run says what it needs; later ones are silent.

        Parameters
        ----------
        host : FakeHost
            A host with too little room, which the test then gives room.
        """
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
        assert _run(host) == 0, "room appears, and the wait for journald's cache starts"
        host.now += 31
        assert _run(host) == 0, "the room has outlasted the cache"
        assert host.messages(INFO), "the flush happens once the room has settled"
        assert not (host.state / "waiting").exists(), "the note is forgotten"

    def test_an_oversize_journal_is_refused_loudly_and_not_flushed(
        self, host: FakeHost
    ) -> None:
        """Flushing more than the watchdog allows would get journald killed.

        Parameters
        ----------
        host : FakeHost
            A host whose runtime journal the test makes larger than the limit.
        """
        host.stick(runtime_bytes=GIB)

        assert _run(host) == 1, "a refusal is a failure so the unit shows as failed"
        assert "exceeds" in host.messages(ERROR)[0], "the error says why"
        assert "watchdog" in host.messages(ERROR)[0], "and what limit it protects"
        assert host.calls_to("journalctl", "--flush") == [], "it must not flush"

    def test_an_unreadable_journald_configuration_is_a_failure(
        self, host: FakeHost
    ) -> None:
        """Without the effective settings the threshold is a guess; do not act.

        Parameters
        ----------
        host : FakeHost
            A host whose configuration cannot be read.
        """
        host.config_result = Result(returncode=1, stderr="no such file")

        assert _run(host) == 1, "the unknown configuration is a failure"
        assert "configuration" in host.messages(ERROR)[0], "the error names the cause"

    def test_stale_stamps_are_forgotten_once_the_host_is_healthy(
        self, host: FakeHost
    ) -> None:
        """A failure or wait from an earlier episode must not outlive it.

        Parameters
        ----------
        host : FakeHost
            A host with leftover stamps, made healthy by the test.
        """
        host.state.mkdir(exist_ok=True)
        (host.state / "failed").touch()
        (host.state / "waiting").touch()
        (host.state / "room").touch()
        host.flag.parent.mkdir(parents=True, exist_ok=True)
        host.flag.touch()

        assert _run(host) == 0, "a healthy host is a success"
        assert not (host.state / "failed").exists(), "the failure stamp goes"
        assert not (host.state / "waiting").exists(), "the waiting stamp goes"
        assert not (host.state / "room").exists(), "the room stamp goes"

    def test_the_command_line_builds_the_policy(self, tmp_path: Path) -> None:
        """The unit passes its limits as options, with sizes in journald's grammar.

        Parameters
        ----------
        tmp_path : Path
            Disposable directory used as the state directory.
        """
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
        assert arguments.paths.state_dir == tmp_path, "the state directory is kept"

    def test_a_malformed_size_option_is_a_usage_error(self) -> None:
        """A bad limit stops argument parsing with a message, not a traceback."""
        with pytest.raises(SystemExit) as stop:
            SCRIPT.parse_arguments(["--max-runtime-size", "plenty"])

        assert stop.value.code == 2, "argparse reports a usage error"


class TestFlushResult:
    """The flush reports a result value; the caller decides what to record."""

    def test_a_flush_that_worked_is_a_result_and_leaves_no_trace(
        self, host: FakeHost
    ) -> None:
        """Flushing logs nothing and writes no stamp.

        Parameters
        ----------
        host : FakeHost
            A host in the memory-only state with settled room.
        """
        apply = importlib.import_module("journald_flush_apply")

        result = apply.flush(host.environment(SCRIPT))

        assert result.worked, f"the flush worked: {result}"
        assert result.problem is None, "and has no problem"
        assert host.lines == [], "the caller logs, not the flush"
        assert not (host.state / "failed").exists(), "and records no failure"

    def test_a_flush_that_failed_names_its_problem_without_recording_it(
        self, host: FakeHost
    ) -> None:
        """The problem is data for the caller, which writes the line and the stamp.

        Parameters
        ----------
        host : FakeHost
            A host whose flush fails.
        """
        apply = importlib.import_module("journald_flush_apply")
        host.flush = lambda _host: Result(returncode=1, stderr="Connection reset")

        result = apply.flush(host.environment(SCRIPT))

        assert not result.worked, "the flush failed"
        assert "Connection reset" in (result.problem or ""), "the complaint is kept"
        assert host.lines == [], "the flush logs nothing"
        assert not (host.state / "failed").exists(), "and starts no back-off"
