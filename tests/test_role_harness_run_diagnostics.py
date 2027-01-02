"""A run that fails says what it was doing when it stopped.

A run can end without a failed task, and the task counts then say nothing
about why. The harness reports the exit status, the runner's state, the last
task started and the end of Ansible's output and standard error.
"""

from __future__ import annotations

import io
import os
import shutil
import signal
import threading
import time
import typing as typ

import pytest
import yaml
from ansible_runner.exceptions import AnsibleRunnerException
from role_harness import (
    FailedRoleResult,
    RoleFailure,
    RoleFailureKind,
    RoleHarness,
    RoleHarnessConfig,
    RoleResult,
    RunDiagnostics,
)
from role_harness.run_report import StreamUnreadable
from role_harness.runner_streams import read_windows
from role_harness.runner_support import _parse_role_result, _RunnerLike
from role_harness_stop_doubles import StoppedRunner, events, task_events

if typ.TYPE_CHECKING:
    from pathlib import Path

HIDDEN = "a-value-never-to-be-shown"
ROLE = "dev_env_rocky_tests.role_harness.stops"


def _parsed(runner: StoppedRunner) -> RoleResult:
    """Read the double's streams and parse it, as the harness does."""
    return _parse_role_result(typ.cast("_RunnerLike", runner), read_windows(runner))


def _diagnostics(result: object) -> RunDiagnostics:
    """Return the diagnostics of a result that must have failed."""
    assert isinstance(result, FailedRoleResult), result
    assert result.diagnostics is not None, result
    return result.diagnostics


@pytest.mark.parametrize("complete", [True, False], ids=["stats", "no-stats"])
def test_a_run_that_stops_without_a_failed_task_says_where(complete: bool) -> None:
    """The last task and both streams survive into the assertion message."""
    runner = StoppedRunner(events=events(complete=complete))

    result = _parsed(runner)

    found = _diagnostics(result)
    assert (found.exit_status, found.state) == (-9, "failed"), found
    assert found.last_task == "First task", found
    for fragment in (
        "-9",
        "First task",
        "tasks/main.yml:1",
        "ok: [localhost]",
        "something broke",
    ):
        assert fragment in str(result), result


@pytest.mark.parametrize("seen", ["none", "censored"])
def test_a_name_is_withheld_unless_a_result_shows_it_may_be_shown(seen: str) -> None:
    """A run can stop before any result says whether the task is ``no_log``."""
    runner = StoppedRunner(events=events(result=seen, name=HIDDEN))

    found = _diagnostics(_parsed(runner))

    assert found.last_task is not None, found
    assert HIDDEN not in found.last_task, found
    assert "withheld" in found.last_task, found
    assert found.last_task_at is not None, found
    assert "tasks/main.yml:1" in found.last_task_at, found


@pytest.mark.parametrize("stream", ["output_tail", "error_tail"])
@pytest.mark.parametrize(
    "text",
    [
        "".join(f"line {number}\n" for number in range(100_000)) + "the end\n",
        "x" * 1_000_000 + "the end",
    ],
    ids=["many-lines", "one-long-line"],
)
def test_each_stream_is_bounded_and_keeps_the_end(stream: str, text: str) -> None:
    """At most thirty lines and four thousand characters, from the end."""
    runner = StoppedRunner(events=events(), output=text, errors=text)

    tail = str(getattr(_diagnostics(_parsed(runner)), stream))

    assert tail.count("\n") < 30, tail
    assert len(tail) <= 4000, len(tail)
    assert tail.endswith("the end"), tail[-100:]


def _both(found: RunDiagnostics) -> str:
    """Return both tails as one text."""
    return f"{found.output_tail}\n{found.error_tail}"


def _harness(
    tmp_path: Path,
    tasks: list[dict[str, object]],
    role: str = ROLE,
    extra_envvars: dict[str, str] | None = None,
) -> RoleHarness:
    """Build a role of the given tasks and return a harness that runs *role*."""
    directory = (
        tmp_path / "ansible_collections/dev_env_rocky_tests/role_harness/roles/stops"
    )
    (directory / "tasks").mkdir(parents=True)
    (directory / "tasks/main.yml").write_text(yaml.safe_dump(tasks), encoding="utf-8")
    return RoleHarness(
        tmp_path / "runner",
        role,
        config=RoleHarnessConfig(
            collections_path=tmp_path,
            repo_root=tmp_path,
            extra_envvars=extra_envvars,
        ),
    )


def test_a_process_that_cannot_start_reports_why(tmp_path: Path) -> None:
    """``ansible-playbook`` is not on the path, so no process runs."""
    harness = _harness(tmp_path, [], extra_envvars={"PATH": str(tmp_path / "nowhere")})

    found = _diagnostics(harness.converge({}))

    # ansible-runner's word for a command it could not run in this mode.
    assert found.exit_status == 254, found
    assert found.last_task is None, found
    assert "ansible-playbook" in _both(found), found


def test_a_role_that_does_not_exist_reports_what_ansible_said(
    tmp_path: Path,
) -> None:
    """No task ran, so the output is all there is."""
    harness = _harness(tmp_path, [], "dev_env_rocky_tests.role_harness.absent")

    found = _diagnostics(harness.converge({}))

    assert found.exit_status != 0, found
    assert found.last_task is None, found
    assert "absent" in _both(found), found


def test_an_ordinary_failed_task_is_named(tmp_path: Path) -> None:
    """Its result shows that the name may be shown."""
    tasks: list[dict[str, object]] = [
        {"name": "Fail plainly", "ansible.builtin.command": "/bin/false"}
    ]

    found = _diagnostics(_harness(tmp_path, tasks).converge({}))

    assert found.last_task == "Fail plainly", found
    assert "fatal" in str(found.output_tail), found


def test_a_hidden_value_in_a_result_stays_hidden(tmp_path: Path) -> None:
    """Ansible censors the result of a ``no_log`` task."""
    tasks: list[dict[str, object]] = [
        {"ansible.builtin.command": f"/bin/false {HIDDEN}", "no_log": True}
    ]

    result = _harness(tmp_path, tasks).converge({})

    assert "censored" in str(_diagnostics(result).output_tail), result
    assert HIDDEN not in str(result), "a hidden value must stay hidden"


def test_the_name_of_a_no_log_task_appears_nowhere_in_the_report(
    tmp_path: Path,
) -> None:
    """Ansible prints the name, and the report takes it out of its tails."""
    tasks: list[dict[str, object]] = [
        {
            "name": "Use {{ hidden_value }}",
            "ansible.builtin.command": "/bin/false",
            "no_log": True,
        }
    ]

    result = _harness(tmp_path, tasks).converge({"hidden_value": HIDDEN})

    found = _diagnostics(result)
    assert HIDDEN not in str(result), result
    assert "withheld" in str(found.last_task), found
    assert "tasks/main.yml:1" in str(found.last_task_at), found
    # The banner is still there, with the name replaced.
    assert "withheld" in str(found.output_tail), found


def test_the_process_that_a_signal_stops_reports_the_signal(tmp_path: Path) -> None:
    """A real ``ansible-playbook``, killed by the PID it recorded itself."""
    shim = tmp_path / "shim/ansible-playbook"
    shim.parent.mkdir()
    pid_file, waiting = tmp_path / "pid", tmp_path / "waiting"
    real = shutil.which("ansible-playbook")
    assert real is not None, "the tests run with ansible installed"
    # exec keeps the PID, so the file names the Ansible process itself.
    shim.write_text(
        f'#!/bin/sh\necho $$ > "{pid_file}"\nexec "{real}" "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    tasks: list[dict[str, object]] = [
        {
            "name": "Wait to be killed",
            "ansible.builtin.shell": f"touch '{waiting}' && sleep 5",
        }
    ]
    harness = _harness(
        tmp_path,
        tasks,
        extra_envvars={"PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}"},
    )

    def kill_once_the_task_runs() -> None:
        """Kill the recorded process when its task has started."""
        deadline = time.monotonic() + 120
        while not waiting.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        if waiting.exists():
            os.kill(int(pid_file.read_text(encoding="ascii")), signal.SIGKILL)

    killer = threading.Thread(target=kill_once_the_task_runs)
    killer.start()
    try:
        result = harness.converge({})
    finally:
        killer.join()

    found = _diagnostics(result)
    assert found.exit_status == -signal.SIGKILL, result
    assert "withheld" in str(found.last_task), "no result came"
    assert "tasks/main.yml:1" in str(found.last_task_at), result
    assert "PLAY [" in str(found.output_tail), result


def test_standard_error_is_kept_apart_from_the_output(tmp_path: Path) -> None:
    """A warning goes to its own tail, where later output cannot displace it."""
    tasks: list[dict[str, object]] = [
        # Ansible warns about a templated condition, on standard error.
        {"ansible.builtin.debug": {"msg": "a line of output"}, "when": "{{ true }}"},
        {"name": "Fail plainly", "ansible.builtin.command": "/bin/false"},
    ]

    found = _diagnostics(_harness(tmp_path, tasks).converge({}))

    assert "[WARNING]" in str(found.error_tail), found
    assert "[WARNING]" not in str(found.output_tail), found
    assert "a line of output" in str(found.output_tail), found


def test_the_last_task_started_is_the_one_reported() -> None:
    """Not the first: a run has many."""
    started = [
        *task_events("one", name="First task"),
        *task_events("two", name="Second task", line=9),
    ]

    found = _diagnostics(_parsed(StoppedRunner(events=started)))

    assert found.last_task == "Second task", found
    assert "tasks/main.yml:9" in str(found.last_task_at), found


@pytest.mark.parametrize(
    ("first", "last", "named"),
    [("censored", "shown", True), ("shown", "censored", False)],
    ids=["earlier-no-log", "last-no-log"],
)
def test_each_task_is_judged_by_its_own_result(
    first: str, last: str, *, named: bool
) -> None:
    """Another task's result says nothing about this one."""
    started = [
        *task_events("one", name="First task", result=first),
        *task_events("two", name="Second task", result=last),
    ]

    found = _diagnostics(_parsed(StoppedRunner(events=started)))

    assert (found.last_task == "Second task") is named, found


@pytest.mark.parametrize(
    "start", ["playbook_on_task_start", "playbook_on_handler_task_start"]
)
def test_a_name_that_may_not_be_shown_leaves_both_tails(start: str) -> None:
    """Every task without a loggable result, handlers too, and no other."""
    printed = f"TASK [role : Use {HIDDEN}]\nTASK [Show this]\nRETRYING: Use {HIDDEN}\n"
    started = [
        *task_events("one", name=f"Use {HIDDEN}", result="censored"),
        *task_events("two", name="Show this"),
    ]
    typ.cast("dict[str, object]", started[0])["event"] = start
    runner = StoppedRunner(events=started, output=printed, errors=printed)

    result = _parsed(runner)

    found = _diagnostics(result)
    assert HIDDEN not in str(result), result
    assert "Show this" in str(found.output_tail), found
    assert "Show this" in str(found.error_tail), found


def test_results_that_differ_only_in_diagnostics_are_equal() -> None:
    """The report is for reading, not for comparison."""
    reasons = (RoleFailure(RoleFailureKind.EXECUTION, "did not complete"),)
    one, other = (
        FailedRoleResult(
            changed_count=0,
            ok_count=0,
            failed_count=0,
            argument_errors=(),
            failure_reasons=reasons,
            diagnostics=RunDiagnostics(status, "failed", None, None, "", ""),
        )
        for status in (1, 2)
    )

    assert one == other, (one, other)
    assert one.diagnostics is not None, one
    assert one.diagnostics.exit_status == 1, one


class _NoStreams(StoppedRunner):
    """A run whose output files are gone."""

    @property
    def stdout(self) -> io.TextIOWrapper:
        """Raise as ansible-runner does for a missing file."""
        msg = "stdout missing"
        raise AnsibleRunnerException(msg)

    @property
    def stderr(self) -> io.TextIOWrapper:
        """Raise as the file system does."""
        msg = "no such file"
        raise OSError(msg)


def test_a_stream_that_cannot_be_read_is_typed_and_said() -> None:
    """The failure is not passed off as output."""
    found = _diagnostics(_parsed(_NoStreams(events=events())))

    assert found.output_tail == StreamUnreadable("stdout", "stdout missing"), found
    assert found.error_tail == StreamUnreadable("stderr", "no such file"), found
    assert "stdout could not be read: stdout missing" in repr(found), found


def test_the_streams_read_are_left_whole_for_the_next_reader() -> None:
    """Each access is a new handle; the reader closes only its own."""
    handles: list[io.TextIOWrapper] = []

    class Recording(StoppedRunner):
        """A run whose every handle on the output is recorded."""

        @property
        def stdout(self) -> io.TextIOWrapper:
            """Open and record a new handle."""
            handles.append(io.TextIOWrapper(io.BytesIO(b"kept\n"), encoding="utf-8"))
            return handles[-1]

    runner = Recording(events=events())

    assert read_windows(runner) == read_windows(runner), "the same text twice"
    assert [handle.closed for handle in handles] == [True, True], handles


def test_a_successful_run_keeps_no_output(tmp_path: Path) -> None:
    """Only a failure needs the report."""
    tasks: list[dict[str, object]] = [{"ansible.builtin.meta": "noop"}]

    result = _harness(tmp_path, tasks).converge({})

    assert result.is_successful(), result
    assert "output_tail" not in str(result), result
