"""Cover bounded context and tail reporting for a failing Molecule run.

The summary prints failure-centred context and the retained final tail for the
first failing scenario. Fetching the retained log is a filesystem read that can
fail: the file may never have been created, may have been replaced by a
directory, or may have lost its permissions before the summary runs. None of
those change what happened to the scenario, so none of them may change the run
outcome.

Each case drives the real reporting path through the injected runtime in
:mod:`molecule_scheduler_simulation`, so the assertions are on what an operator
 sees: the scenario's own status, the whole summary, and bounded diagnostics
 where context or tail output would otherwise appear.
"""

import pytest
from molecule_scheduler_contract import FAIL, scenario_targets
from molecule_scheduler_fakes import ScenarioSpec
from molecule_scheduler_output import summary_rows
from molecule_scheduler_simulation import Simulation

# Exit status the failing scenario reports. Distinct from the statuses the
# scheduler reserves for an unstartable scenario and for an interruption, so a
# run that reported either of those instead would fail the assertion below.
SCENARIO_EXIT_STATUS = 7

# The three ways a retained log becomes unreadable, each a distinct OSError
# subclass. ``strerror`` is carried deliberately: the assertions below check
# that the diagnostic names the failure kind and not the exception's message.
LOG_FAILURES = [
    pytest.param(
        FileNotFoundError(2, "No such file or directory"),
        "FileNotFoundError",
        id="missing",
    ),
    pytest.param(
        IsADirectoryError(21, "Is a directory"), "IsADirectoryError", id="directory"
    ),
    pytest.param(
        PermissionError(13, "Permission denied"), "PermissionError", id="permission"
    ),
]


def _failing_run(count: int, error: OSError) -> Simulation:
    """Return a run whose first scenario fails and whose log cannot be read.

    Returns
    -------
    Simulation
        Scripted run, ready to execute.
    """
    targets = scenario_targets(count)
    return Simulation(
        targets,
        [ScenarioSpec(duration=1, exit_code=SCENARIO_EXIT_STATUS, output_lines=2)]
        + [ScenarioSpec(duration=1) for _ in targets[1:]],
        log_failures={targets[0]: error},
    )


@pytest.mark.parametrize(("error", "expected_kind"), LOG_FAILURES)
def test_unreadable_log_keeps_the_scenario_status(
    error: OSError, expected_kind: str
) -> None:
    """A log that cannot be read never replaces the scenario's own status."""
    simulation = _failing_run(1, error)
    target = scenario_targets(1)[0]

    status = simulation.run()

    assert status == SCENARIO_EXIT_STATUS, (
        "the failing scenario, not the unreadable log, decides the exit status"
    )
    assert summary_rows(simulation)[target] == FAIL, (
        "the summary must still report the scenario as failed"
    )
    reported = "\n".join(simulation.report.lines)
    assert f"unavailable ({expected_kind})" in reported, (
        "the context and tail must use a bounded diagnostic naming the failure kind"
    )
    assert f"Last 20 lines from {simulation.log_path_for(target)}:" in reported, (
        "the final-tail heading must remain available when the log cannot be read"
    )
    assert str(error.strerror) not in reported, (
        "the diagnostic must name the failure kind, not quote the exception"
    )


def test_unreadable_log_keeps_the_remaining_summary_rows() -> None:
    """Reporting continues past the failed read, with no traceback escaping."""
    targets = scenario_targets(3)
    simulation = _failing_run(3, FileNotFoundError(2, "No such file or directory"))

    status = simulation.run()

    assert status == SCENARIO_EXIT_STATUS, "the run still reports its failure"
    assert set(summary_rows(simulation)) == set(targets), (
        "every scheduled target must still appear in the summary"
    )
    assert "Traceback" not in "\n".join(simulation.report.lines), (
        "a failed read must be reported, not raised"
    )


def test_failure_context_reports_marker_before_successful_destroy_output() -> None:
    """Failure context must retain the task marker that teardown would hide."""
    target = scenario_targets(1)[0]
    failure_marker = "fatal: [rocky10]: FAILED! => changed=false"
    destroy_lines = tuple(
        f"Destroy completed successfully: resource {index}" for index in range(25)
    )
    simulation = Simulation(
        [target],
        [
            ScenarioSpec(
                duration=1,
                exit_code=SCENARIO_EXIT_STATUS,
                log_lines=(
                    "TASK [Apply the role]",
                    failure_marker,
                    "TASK [Collect diagnostics]",
                    *destroy_lines,
                ),
            )
        ],
    )

    status = simulation.run()

    reported = "\n".join(simulation.report.lines)
    context_header = (
        f"Failure context around line 2 from {simulation.log_path_for(target)}:"
    )
    tail_header = f"Last 20 lines from {simulation.log_path_for(target)}:"
    context_report, tail_report = reported.split(tail_header, maxsplit=1)
    assert status == SCENARIO_EXIT_STATUS, "the scenario must retain its failed status"
    assert context_header in reported, "the failure marker must anchor the context"
    assert failure_marker in context_report, (
        "the task failure must be reported before teardown"
    )
    assert failure_marker not in tail_report, (
        "the final tail must remain teardown-only after a long successful destroy"
    )
    assert destroy_lines[-1] in tail_report, (
        "the retained final tail must still include destroy output"
    )
    assert simulation.logs.read_paths == [simulation.log_path_for(target)], (
        "context and final tail must share one retained-log read"
    )


def test_failure_context_prefers_critical_over_a_later_make_error() -> None:
    """Retain Molecule's failure over a wrapper error emitted before cleanup.

    The report anchors its bounded context on the high-value Molecule
    diagnostic rather than the later generic Make error.
    """
    target = scenario_targets(1)[0]
    critical = "CRITICAL Idempotence test failed because of the following tasks:"
    make_error = (
        "make[2]: *** [Makefile:433: molecule-scenario-mcp-cli-rocky10] Error 1"
    )
    simulation = Simulation(
        [target],
        [
            ScenarioSpec(
                duration=1,
                exit_code=SCENARIO_EXIT_STATUS,
                log_lines=(
                    "TASK [Run idempotence]",
                    critical,
                    "* => rust_crates : Remove legacy Cargo agent-browser installation",
                    make_error,
                    "Explicit cleanup: molecule destroy",
                    "INFO Destroy completed successfully",
                ),
            )
        ],
    )

    status = simulation.run()

    reported = "\n".join(simulation.report.lines)
    context_header = (
        f"Failure context around line 2 from {simulation.log_path_for(target)}:"
    )
    assert status == SCENARIO_EXIT_STATUS, "the scenario must retain its failure"
    assert context_header in reported, (
        "the higher-value Molecule CRITICAL marker must select the context"
    )
    assert critical in reported, "the selected context must retain the critical error"


def test_failure_context_prefers_a_task_failure_over_the_later_recap() -> None:
    """The task that failed anchors the context, not the recap restating it."""
    target = scenario_targets(1)[0]
    task_failure = (
        "fatal: [admission-rocky10]: FAILED! => changed=false msg=Timeout when "
        "waiting for file /run/user/1000/bus"
    )
    recap = (
        "admission-rocky10 : ok=19 changed=15 unreachable=0 failed=1 skipped=0 "
        "rescued=0"
    )
    simulation = Simulation(
        [target],
        [
            ScenarioSpec(
                duration=1,
                exit_code=SCENARIO_EXIT_STATUS,
                log_lines=(
                    "TASK [Wait for the owner's user manager]",
                    task_failure,
                    "PLAY RECAP",
                    recap,
                    "CRITICAL Ansible return code was 2, command was: prepare.yml",
                ),
            )
        ],
    )

    status = simulation.run()

    reported = "\n".join(simulation.report.lines)
    context_header = (
        f"Failure context around line 2 from {simulation.log_path_for(target)}:"
    )
    assert status == SCENARIO_EXIT_STATUS, "the scenario must retain its failure"
    assert context_header in reported, (
        "the task failure must select the context over the later recap"
    )
    assert task_failure in reported, "the context must retain the task failure"


def test_failure_context_falls_back_to_the_final_tail_without_a_marker() -> None:
    """Unrecognised failures must retain a bounded diagnostic and final tail."""
    target = scenario_targets(1)[0]
    simulation = Simulation(
        [target],
        [
            ScenarioSpec(
                duration=1,
                exit_code=SCENARIO_EXIT_STATUS,
                log_lines=("role output ended unexpectedly", "Destroy completed"),
            )
        ],
    )

    status = simulation.run()

    reported = "\n".join(simulation.report.lines)
    assert status == SCENARIO_EXIT_STATUS, "the scenario must retain its failed status"
    assert (
        f"No recognised failure marker in {simulation.log_path_for(target)}" in reported
    ), "the report must explain why failure-centred context is unavailable"
    assert "Destroy completed" in reported, "the final tail must remain available"
    assert simulation.logs.read_paths == [simulation.log_path_for(target)], (
        "fallback context and final tail must share one retained-log read"
    )


_TASK_FATAL = (
    "fatal: [codegraph-rocky10]: FAILED! => "
    '{"changed": false, "msg": "Unable to start service user@0.service"}'
)
_UNREACHABLE_FATAL = (
    "fatal: [codegraph-rocky10]: UNREACHABLE! => "
    '{"changed": false, "msg": "Connection timed out", "unreachable": true}'
)
_FAILED_RECAP = (
    "codegraph-rocky10 : ok=3 changed=1 unreachable=0 failed=1 "
    "skipped=0 rescued=0 ignored=0"
)
_UNREACHABLE_RECAP = (
    "codegraph-rocky10 : ok=3 changed=1 unreachable=1 failed=0 "
    "skipped=0 rescued=0 ignored=0"
)
_STAGE_CRITICAL = "CRITICAL Ansible return code was 2, command was: ansible-playbook"
_MAKE_ERROR = (
    "make[2]: *** [Makefile:433: molecule-scenario-agent-tools-rocky10-"
    "codegraph-daemon] Error 1"
)


def _reported_run(*log_lines: str) -> tuple[int, str, Simulation, str]:
    """Run one failing scenario that wrote *log_lines*.

    Returns
    -------
    tuple[int, str, Simulation, str]
        The run status, the whole operator report, the simulation, and the
        scenario target.
    """
    target = scenario_targets(1)[0]
    simulation = Simulation(
        [target],
        [ScenarioSpec(duration=1, exit_code=SCENARIO_EXIT_STATUS, log_lines=log_lines)],
    )
    status = simulation.run()
    return status, "\n".join(simulation.report.lines), simulation, target


@pytest.mark.parametrize(
    ("task_error", "recap"),
    [
        pytest.param(_TASK_FATAL, _FAILED_RECAP, id="failed-task"),
        pytest.param(_UNREACHABLE_FATAL, _UNREACHABLE_RECAP, id="unreachable-task"),
    ],
)
def test_failure_context_keeps_the_original_task_error(
    task_error: str, recap: str
) -> None:
    """Anchor on the Ansible task error, not the later recap and stage summary.

    The recap, the Molecule stage failure, a successful teardown, Make's
    error, and the scheduler's explicit cleanup all follow the task error in
    the retained log. None of them says why the task failed.
    """
    status, reported, simulation, target = _reported_run(
        "TASK [Start the root user manager]",
        task_error,
        "PLAY RECAP *********************************************************",
        recap,
        _STAGE_CRITICAL,
        "INFO     Destroy completed successfully",
        _MAKE_ERROR,
        "Explicit cleanup: molecule destroy",
        "CRITICAL cleanup noise that must not be selected",
    )

    context_header = (
        f"Failure context around line 2 from {simulation.log_path_for(target)}:"
    )
    assert status == SCENARIO_EXIT_STATUS, "the original exit status must survive"
    assert context_header in reported, (
        "the context must anchor on the first-cause task error"
    )
    assert task_error in reported.split("Last 20 lines from", maxsplit=1)[0], (
        "the original task error must appear in the failure context"
    )
    assert simulation.logs.read_paths == [simulation.log_path_for(target)], (
        "context and final tail must share one retained-log read"
    )


def test_failure_context_reports_a_molecule_only_failure() -> None:
    """A failure Ansible never logged still selects Molecule's own summary."""
    status, reported, simulation, target = _reported_run(
        "INFO     Running default > syntax",
        "CRITICAL Failed to validate scenario: unknown driver",
        _MAKE_ERROR,
        "Explicit cleanup: molecule destroy",
    )

    assert status == SCENARIO_EXIT_STATUS, "the original exit status must survive"
    assert (
        f"Failure context around line 2 from {simulation.log_path_for(target)}:"
        in reported
    ), "a Molecule-only failure must anchor on the CRITICAL summary"


def test_failure_context_stays_bounded_around_the_task_error() -> None:
    """Long recap and teardown output must not widen the failure context."""
    noise = tuple(f"INFO     teardown step {index}" for index in range(60))
    status, reported, simulation, target = _reported_run(
        *(f"filler {index}" for index in range(30)),
        _TASK_FATAL,
        _FAILED_RECAP,
        _STAGE_CRITICAL,
        *noise,
        _MAKE_ERROR,
    )

    context_report = reported.split("Last 20 lines from", maxsplit=1)[0]
    assert status == SCENARIO_EXIT_STATUS, "the original exit status must survive"
    assert f"around line 31 from {simulation.log_path_for(target)}" in context_report, (
        "the context must anchor on the task error"
    )
    assert "filler 0" not in context_report, "context before the marker is bounded"
    assert "teardown step 20" not in context_report, "context after it is bounded"
