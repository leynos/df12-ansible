"""The liveness check's systemd adapter and its composition root.

:class:`codegraph_liveness.systemd.SystemdEngine` is the only code that builds
``systemctl`` argument vectors or parses ``systemctl show`` output. These tests
pin that translation with a recording runner, and check that
:func:`codegraph_liveness.cli.system_boundaries` wires each port to the target
the command line names.

Run with::

    make test
"""

from __future__ import annotations

import pathlib
import subprocess
import typing as typ

import pytest
from codegraph_liveness_support import ENGINE_PID, liveness_module, show_output

if typ.TYPE_CHECKING:
    import collections.abc as cabc

budget = liveness_module("budget")
check = liveness_module("check")
cli = liveness_module("cli")
systemd = liveness_module("systemd")

UNIT = "codegraph-engine.service"
SHOW_ARGV = [
    "systemctl",
    "show",
    UNIT,
    "--property=ActiveState,MainPID,ActiveEnterTimestampMonotonic",
]
RESTART_ARGV = ["timeout", "300", "systemctl", "try-restart", UNIT]


class RecordingRunner:
    """Answers every command with one scripted result and records the argv."""

    def __init__(self, *, status: int = 0, stdout: str = "") -> None:
        """Script the result every command returns."""
        self.status = status
        self.stdout = stdout
        self.commands: list[list[str]] = []

    def __call__(self, argv: cabc.Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Record ``argv`` and return the scripted result.

        Returns
        -------
        subprocess.CompletedProcess[str]
            The scripted status and standard output.
        """
        self.commands.append(list(argv))
        return subprocess.CompletedProcess(list(argv), self.status, self.stdout, "")


def _missing_tool(argv: cabc.Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Fail as a runner does when the tool is not installed.

    Raises
    ------
    FileNotFoundError
        Always, naming the tool.
    """
    raise FileNotFoundError(argv[0])


class _Engine(typ.Protocol):
    """The adapter's surface the decision uses."""

    def state(self) -> object | None:
        """Return the unit's state."""

    def restart(self) -> bool:
        """Restart the unit."""


def _engine(runner: object) -> _Engine:
    """Build the adapter at monotonic time 10000.

    Returns
    -------
    _Engine
        A ``SystemdEngine`` for the managed unit.
    """
    return systemd.SystemdEngine(UNIT, runner, lambda: 10_000.0)


def test_the_unit_state_is_read_from_systemctl_show() -> None:
    """Activity, main PID and uptime come from one ``systemctl show``."""
    runner = RecordingRunner(stdout=show_output(uptime=1234.5))

    assert _engine(runner).state() == check.EngineState(True, ENGINE_PID, 1234.5), (
        "the adapter must translate the unit's properties"
    )
    assert runner.commands == [SHOW_ARGV], "only the three properties are read"


def test_an_inactive_unit_reads_as_inactive() -> None:
    """A unit that is not active, or has no main PID, cannot be judged."""
    runner = RecordingRunner(stdout=show_output(active=False))

    assert _engine(runner).state() == check.EngineState(False, 0, 3600.0), (
        "an inactive unit must read as inactive, with no main PID"
    )


@pytest.mark.parametrize(
    "runner",
    [
        RecordingRunner(status=1, stdout=show_output()),
        RecordingRunner(stdout="ActiveState=active\n"),
        RecordingRunner(stdout="MainPID=x\nActiveEnterTimestampMonotonic=1\n"),
        _missing_tool,
    ],
    ids=["failed-command", "missing-property", "malformed-property", "no-systemctl"],
)
def test_an_unreadable_unit_has_no_state(runner: object) -> None:
    """Every way ``systemctl show`` can fail reads as unknown, never as a guess."""
    assert _engine(runner).state() is None, "an unreadable unit must have no state"


def test_a_restart_only_restarts_a_running_unit_and_is_bounded() -> None:
    """``try-restart`` cannot start an engine an operator stopped meanwhile."""
    runner = RecordingRunner()

    assert _engine(runner).restart(), "a successful restart must report success"
    assert runner.commands == [RESTART_ARGV], (
        "the restart must be a bounded try-restart of the managed unit"
    )


@pytest.mark.parametrize(
    "runner", [RecordingRunner(status=124), _missing_tool], ids=["timed-out", "no-tool"]
)
def test_a_failed_restart_reports_failure(runner: object) -> None:
    """A restart that times out or cannot run is a failure, not an exception."""
    assert not _engine(runner).restart(), "a failed restart must report failure"


def test_the_journal_reporter_prints_one_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A oneshot's standard output is its journal stream."""
    systemd.journal("outcome=healthy attempt=1 elapsed_ms=3")

    assert capsys.readouterr().out == "outcome=healthy attempt=1 elapsed_ms=3\n", (
        "the reporter must print exactly the outcome line"
    )


def test_the_composition_root_wires_each_port_to_its_target() -> None:
    """The command line's unit, socket, workspace and state file reach the adapters."""
    options = cli.Options(
        check.Settings(60.0, 3, 30.0, 600.0, 3, 3600.0),
        UNIT,
        "/run/codegraph/cg-engine.sock",
        "/opt/codegraph/liveness-probe",
        pathlib.Path("/var/lib/codegraph-liveness/restarts.json"),
    )

    boundaries = cli.system_boundaries(options)

    assert boundaries.engine.unit == UNIT, "the engine port must watch the unit"
    assert boundaries.probe.args == (
        "/run/codegraph/cg-engine.sock",
        "/opt/codegraph/liveness-probe",
    ), "the probe must target the socket and probe workspace"
    assert boundaries.history.path == options.state_path, (
        "the history port must use the state file"
    )
