"""Behaviour spec for the guarded owner user-manager restart.

``files/lody_manager_refresh.py`` is the named command behind the storage
role's restart task. It owns four things the old inline shell expressed only
as script text: the admission query, the verdict, the restart, and the bound.
These tests pin each boundary by injecting the process runner, so the command's
decisions are checked without a supervisor, a systemd manager or root.

The command's exit statuses are the role's contract: ``0`` restarted, ``3``
admission refused, ``124`` still stopping at the bound. The role's wiring is
pinned separately in :mod:`test_admission_guard_role`.

Run with::

    uv run pytest tests/test_lody_manager_refresh.py
"""

from __future__ import annotations

import collections.abc as cabc
import importlib.util
import subprocess
import typing as typ

import pytest
from admission_guard_fixtures import GUARD_PATH, document
from conftest import REPO_ROOT

COMMAND_PATH = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/files/lody_manager_refresh.py"
)
MANAGER = ("owner", "/run/user/1000", "1000")
UNIT = "user@1000.service"

# The expected argument vectors are named rather than inlined so each assertion
# reads as the contract it is: this whole vector, in order. An inline literal of
# this size obscures that and trips the DF12 `prefer-snapshot-assertion` rule,
# which a snapshot would satisfy only by hiding the argument order these tests
# exist to pin.
RESTART_ARGV = ["timeout", "300", "systemctl", "restart", UNIT]
PROBE_ARGV = [
    "runuser",
    "-u",
    "owner",
    "--",
    "env",
    "XDG_RUNTIME_DIR=/run/user/1000",
    "/probe",
    "--json",
]
GUARD_ARGV = ["python3", "-I", str(GUARD_PATH)]
LIVE_JOB_ARGV = ["systemctl", "list-jobs", "--no-pager", UNIT]


class Command(typ.Protocol):
    """The module surface these tests drive."""

    QUIET: int
    BUSY: int
    TIMED_OUT: int

    def main(self, argv: cabc.Sequence[str], *, runner: object) -> int:
        """Decide, then restart, through the supplied runner."""

    def parse(self, argv: cabc.Sequence[str]) -> tuple[tuple[str, ...], bool]:
        """Return the positional arguments and whether the guard is armed."""

    def admission_is_quiet(
        self,
        manager: object,
        probe_path: str,
        guard_path: str,
        *,
        runner: object,
    ) -> bool:
        """Return whether the owner's compile admission is quiet."""

    def restart(self, manager: object, *, runner: object) -> int:
        """Restart the owner's manager and return the shell status."""

    def Manager(self, *, user: str, runtime_dir: str, uid: str) -> object:  # ruff: ignore[invalid-function-name] - mirrors the module's class name.
        """Construct the identity the restart acts on."""


def _command() -> Command:
    """Load the installed command by path, as the role's task runs it.

    Returns
    -------
    Command
        The executed module.

    Raises
    ------
    AssertionError
        If the checked-in command cannot be loaded.
    """
    spec = importlib.util.spec_from_file_location("lody_manager_refresh", COMMAND_PATH)
    if spec is None or spec.loader is None:
        msg = f"expected {COMMAND_PATH} to be loadable as a Python module"
        raise AssertionError(msg)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return typ.cast("Command", module)


COMMAND = _command()


class Recorder:
    """A process boundary that answers from a scripted table.

    Every invocation is recorded, so a test can assert both the decision and
    *what was run*: the point of the named command is that a query never
    shares a process with the mutation.
    """

    def __init__(self, answers: dict[str, tuple[int, str]]) -> None:
        """Record answers keyed by the first argv element that matches."""
        self._answers = answers
        self.calls: list[list[str]] = []
        self.stdins: list[str | None] = []
        self.captured: list[bool] = []

    def __call__(
        self,
        argv: cabc.Sequence[str],
        *,
        stdin: str | None = None,
        capture_stdout: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """Answer one invocation with the scripted status and output."""
        self.calls.append(list(argv))
        self.stdins.append(stdin)
        self.captured.append(capture_stdout)
        status, output = self._answers.get(argv[0], (0, ""))
        return subprocess.CompletedProcess(list(argv), status, output, "")

    def argv(self, index: int) -> list[str]:
        """Return the recorded invocation at *index*."""
        return self.calls[index]


@pytest.mark.parametrize(
    ("answer", "guard_status", "expected_status"),
    [
        pytest.param((0, document()), 0, 0, id="quiet-restarts"),
        pytest.param((0, document()), 1, 3, id="guard-refuses-a-quiet-probe"),
        pytest.param((0, document(held=1)), 1, 3, id="guard-refuses-busy"),
        pytest.param((3, document(held=1)), 1, 3, id="busy-refuses"),
        pytest.param((1, ""), 1, 3, id="unreachable-supervisor-refuses"),
    ],
)
def test_a_gated_restart_decides_before_it_stops(
    answer: tuple[int, str], guard_status: int, expected_status: int
) -> None:
    """The guard's verdict decides the status, and only a quiet pool restarts.

    An unreachable supervisor leaves empty output, which is not a quiet
    document however the guard is asked, so the probe's own status is part of
    the verdict rather than a detail the guard could recover. The guard's
    status is supplied separately from the probe's because the in-process
    second check exists precisely for the case where the supervisor answered
    and the pool is still busy; deriving it from the probe would leave that
    path unexercised.
    """
    recorder = Recorder({
        "runuser": answer,
        "python3": (guard_status, ""),
        "timeout": (0, ""),
    })
    status = COMMAND.main(
        ["--gated", "/probe", str(GUARD_PATH), *MANAGER], runner=recorder
    )
    assert status == expected_status, (
        f"the guard's verdict must decide the run; got {status} for {answer!r}"
    )
    if expected_status == COMMAND.BUSY:
        assert RESTART_ARGV not in recorder.calls, (
            "a refused run must not stop the owner's manager"
        )
    else:
        assert recorder.calls[-1] == RESTART_ARGV, (
            "the restart must be bounded and must name the owner's own unit"
        )


def test_a_request_admitted_after_the_probe_is_still_stopped() -> None:
    """The quiet window is a snapshot, and the command must not claim to hold it.

    ``build_limits`` offers no operation that refuses a new admission, so the
    interval between the probe and the stop cannot be closed from this process.
    The residue is pinned as a property rather than left as an untested claim:
    the command runs the probe, the guard and the bounded restart and nothing
    else, so there is no admission-blocking call it could be making, and a
    request admitted after the probe is interrupted by a stop that re-checks
    nothing.
    """
    recorder = Recorder({
        "runuser": (0, document()),
        "python3": (0, ""),
        "timeout": (0, ""),
    })
    status = COMMAND.main(
        ["--gated", "/probe", str(GUARD_PATH), *MANAGER], runner=recorder
    )
    assert status == COMMAND.QUIET, "a quiet probe lets the restart proceed"
    assert [call[0] for call in recorder.calls] == ["runuser", "python3", "timeout"], (
        "no admission-blocking primitive is called between the probe and the "
        "stop, so the quiet window has to be arranged outside this command"
    )
    assert recorder.calls[-1] == RESTART_ARGV, (
        "the stop acts on the snapshot's verdict alone, so a request admitted "
        "after the probe is still interrupted"
    )


def test_an_ungated_host_skips_the_probe_entirely() -> None:
    """A host without compile admission must not run a probe it cannot serve.

    ``build-limits-status`` is absent there, so probing would report a failure
    and refuse a restart the operator deliberately opted into.
    """
    recorder = Recorder({"timeout": (0, "")})
    status = COMMAND.main(
        [
            "--ungated",
            "/probe",
            str(GUARD_PATH),
            *MANAGER,
        ],
        runner=recorder,
    )
    assert status == COMMAND.QUIET, "an opted-out host reports a completed restart"
    assert recorder.calls == [RESTART_ARGV], (
        "the ungated path runs the restart and nothing else"
    )


def test_the_probe_runs_as_the_owner_with_that_owners_runtime_directory() -> None:
    """The status socket is owner-only, so the query must carry the owner's UID.

    ``runuser -u`` and an explicit ``XDG_RUNTIME_DIR`` are what address that
    manager's bus; inheriting root's environment would query root's manager,
    which has no supervisor.
    """
    recorder = Recorder({"runuser": (0, document()), "python3": (0, "")})
    COMMAND.admission_is_quiet(
        COMMAND.Manager(user=MANAGER[0], runtime_dir=MANAGER[1], uid=MANAGER[2]),
        "/probe",
        str(GUARD_PATH),
        runner=recorder,
    )
    assert recorder.argv(0) == PROBE_ARGV, (
        "the probe must run as the owner, against the owner's own manager"
    )


def test_the_guard_reads_the_probes_document_from_standard_input() -> None:
    """One predicate decides the document; nothing re-parses it in transit.

    The guard is run as ``python3 -I``, so neither the caller's import path nor
    the script's directory can stand in for it, and its document arrives on
    stdin as the probe printed it.
    """
    quiet = document()
    recorder = Recorder({"runuser": (0, quiet), "python3": (0, "")})
    assert COMMAND.admission_is_quiet(
        COMMAND.Manager(user=MANAGER[0], runtime_dir=MANAGER[1], uid=MANAGER[2]),
        "/probe",
        str(GUARD_PATH),
        runner=recorder,
    ), "the installed guard must accept the probe's quiet document"
    assert recorder.argv(1) == GUARD_ARGV, (
        "the guard must run isolated, as a script, with no import path of ours"
    )
    assert recorder.stdins[1] == quiet, "the guard decides the document unparsed"


def test_a_timed_out_restart_is_reported_and_still_fails_the_run() -> None:
    """A drain still running at the bound must not read as a completed restart.

    ``timeout`` kills only the client; systemd keeps the queued job. The
    command reports that and exits 124, which the role treats as a failure, so
    an operator is told to wait rather than issuing a second restart over a
    live job.
    """
    recorder = Recorder({"timeout": (COMMAND.TIMED_OUT, ""), "systemctl": (0, "")})
    status = COMMAND.restart(
        COMMAND.Manager(user=MANAGER[0], runtime_dir=MANAGER[1], uid=MANAGER[2]),
        runner=recorder,
    )
    assert status == COMMAND.TIMED_OUT, "a bounded-out restart must fail the run"
    assert recorder.argv(0)[:2] == ["timeout", "300"], (
        "the supervisor's stop is unbounded, so the client must be bounded"
    )
    assert recorder.argv(1) == LIVE_JOB_ARGV, (
        "a timed-out restart must show the systemd job it left running"
    )


def test_the_restart_and_the_job_listing_reach_the_task_result() -> None:
    """``systemctl``'s own diagnostic must not be captured and discarded.

    A failed restart explains itself on stderr -- a missing unit, a bus error,
    a unit already stopping -- and the Ansible task result is where an operator
    reads it. Capturing the streams here would leave a bare exit status, and
    the timed-out path's job listing would print to nobody.
    """
    recorder = Recorder({"timeout": (COMMAND.TIMED_OUT, ""), "systemctl": (0, "")})
    COMMAND.restart(
        COMMAND.Manager(user=MANAGER[0], runtime_dir=MANAGER[1], uid=MANAGER[2]),
        runner=recorder,
    )
    assert recorder.captured == [False, False], (
        "the restart and its job listing must inherit the task's streams"
    )


def test_the_guard_is_read_from_its_status_with_its_streams_inherited() -> None:
    """The guard reports its verdict by exit status, not by printing.

    ``admission_guard`` writes no diagnostic output; its ``__main__`` block
    exits with the verdict and nothing else. The status is therefore the only
    result read here, and the streams stay inherited rather than captured so
    that a guard which could not start at all still explains itself in the
    task result.
    """
    recorder = Recorder({"python3": (1, "")})
    assert (
        COMMAND.admission_is_quiet(
            COMMAND.Manager(user=MANAGER[0], runtime_dir=MANAGER[1], uid=MANAGER[2]),
            "/probe",
            str(GUARD_PATH),
            runner=recorder,
        )
        is False
    ), "a refusing guard is not a quiet pool"
    assert recorder.captured[1] is False, (
        "the guard must inherit the task's streams so a guard that cannot start "
        "still explains itself"
    )


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["--gated", "/probe", str(GUARD_PATH), *MANAGER], id="gated"),
        pytest.param(["--ungated", "/probe", str(GUARD_PATH), *MANAGER], id="ungated"),
    ],
)
def test_the_gate_is_a_required_argument(argv: list[str]) -> None:
    """The gate must be stated, not inferred from an argument's truthiness.

    A template that rendered an empty string in the old shell made ``$1``
    neither ``true`` nor anything else, so the branch was skipped silently. A
    missing flag here is a usage error instead of an unguarded restart.
    """
    _, is_gated = COMMAND.parse(argv)
    assert is_gated is (argv[0] == "--gated"), (
        "only the explicit flag may arm the guard"
    )


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["/probe", str(GUARD_PATH), *MANAGER], id="no-gate-flag"),
        pytest.param(
            ["--gated", "--ungated", "/probe", str(GUARD_PATH), *MANAGER],
            id="both-gate-flags",
        ),
        pytest.param(["--gated", "/probe", str(GUARD_PATH)], id="short-argv"),
    ],
)
def test_a_malformed_command_line_is_refused(argv: list[str]) -> None:
    """An ambiguous command line must stop the run rather than guess a branch."""
    with pytest.raises(SystemExit):
        COMMAND.parse(argv)
