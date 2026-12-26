"""Behaviour contracts for guildmaster verification evidence.

Each case runs the production `verify.yml` against scripted, read-only command
doubles. The doubles never mutate a service, so a run says only what the
verifier decided from the evidence it was given.
"""

from __future__ import annotations

import pytest
from guildmaster_command_doubles import MAIN_PID
from guildmaster_runner_events import (
    event_result,
    run_report,
    task_events,
    task_messages,
    terminal_failure,
)
from guildmaster_verify_role_fixtures import FAILED, Evidence, show, verification_case

# The verifier reads real processes; each test owns and reaps its own.
pytestmark = pytest.mark.usefixtures("guildmaster_stand_ins")

WAIT = "Wait for the daemon's capacity to be established"
ASSERT = "Require the configured capacity"
AGREE = "Require a retained journal line to agree with the command line"
NO_CAPACITY = "Fail when the argument vector establishes no capacity"
NO_INVOCATION = "Fail when the active unit reports no invocation"
UNSTABLE = "Fail when the invocation changed during verification"
NEVER_ACTIVE = "Fail when the unit never became active"
QUERY_ERROR = "Fail with the module's query error"

CAPACITY_3 = "token pool capacity 3\n"


def test_a_retained_matching_capacity_passes(tmp_path) -> None:
    """A start-up line that agrees with the command line is accepted."""
    case = verification_case(tmp_path, Evidence(journals={"a1b2c3d4": (CAPACITY_3,)}))
    result = case.run()
    assert result.is_successful(), result
    assert case.sentinel.exists(), "verification must continue past a passing check"
    assert not task_events(case.events, "runner_on_failed", WAIT), (
        "a passing wait must not report a failure"
    )
    journal = [call for call in case.commands() if call[0] == "journalctl"]
    assert len(journal) == 1, case.commands()
    assert "--system" in journal[0], "only the system journal is evidence"
    assert journal[0][-1] == "_SYSTEMD_INVOCATION_ID=a1b2c3d4", journal[0]


def test_a_rotated_journal_does_not_stop_a_long_running_pool(tmp_path) -> None:
    """A pool whose start-up line has rotated away is verified from its argv.

    This is the 5 December 2026 failure: the unit had been active for weeks,
    its journal held no capacity line, and every deploy stopped there. The
    process's own `--tokens=4` establishes the capacity instead.
    """
    case = verification_case(
        tmp_path,
        Evidence(
            journals={"a1b2c3d4": ("client 9 connected\n",)},
            daemon_argv=("--tokens=4",),
        ),
    )
    result = case.run(tokens=4, start_timeout=1)
    assert result.is_successful(), run_report(result, case.events)
    assert case.sentinel.exists(), "a rotated journal must not stop verification"
    assert not task_events(case.events, "runner_retry", WAIT), (
        "an absent start-up line must not be waited for"
    )


def test_a_configuration_mismatch_fails_at_the_capacity_assertion(tmp_path) -> None:
    """A process started with another capacity is rejected, whatever it logged."""
    case = verification_case(
        tmp_path,
        Evidence(
            journals={"a1b2c3d4": ("token pool capacity 2\n",)},
            daemon_argv=("--tokens=2",),
        ),
    )
    result = case.run()
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == ASSERT, f"the strict assertion must decide: {task}"
    for expected in (
        "started with capacity 2, not 3",
        "invocation a1b2c3d4",
        "--tokens=2",
    ):
        assert expected in message, f"{expected!r} missing from: {message}"
    assert not case.sentinel.exists(), "a mismatch must not continue"
    assert not task_events(case.events, "runner_retry", WAIT), (
        "a settled unit with a mismatch needs no retry"
    )


def test_a_journal_that_disagrees_with_the_command_line_fails(tmp_path) -> None:
    """A retained line that contradicts the argv leaves the capacity unproven."""
    case = verification_case(
        tmp_path,
        Evidence(journals={"a1b2c3d4": ("token pool capacity 2\n",)}),
    )
    result = case.run()
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == AGREE, f"the disagreement must be classified: {task}"
    assert "logged capacity 2" in message, message
    assert "names 3" in message, message
    assert not case.sentinel.exists(), "disagreeing evidence must not continue"


@pytest.mark.parametrize(
    "argv",
    [("--tokens=3",), ("--tokens", "3"), ("-f", "--tokens=9", "--tokens", "3")],
    ids=["equals", "separate", "last-wins"],
)
def test_every_accepted_argv_form_verifies_without_a_journal(tmp_path, argv) -> None:
    """The forms the daemon accepts all establish the capacity on their own."""
    case = verification_case(tmp_path, Evidence(daemon_argv=argv))
    result = case.run()
    assert result.is_successful(), run_report(result, case.events)
    assert case.sentinel.exists(), "an unrotated-journal-free pool must continue"


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        ((), "no --tokens option"),
        (("--tokens=0",), "outside 1.."),
        (("--tokens=0x3",), "not a plain positive decimal integer"),
        (("--tokens=+3",), "not a plain positive decimal integer"),
        (("--tokens",), "has no value"),
        (("--tokens3",), "unrecognized option form"),
        (("-o", "--tokens=3"), "changes how libfuse reads options"),
    ],
    ids=["absent", "zero", "hex", "sign", "dangling", "attached", "unmodelled"],
)
def test_an_argv_that_names_no_capacity_fails_closed(tmp_path, argv, expected) -> None:
    """Garbage or a missing option is never read as the configured capacity.

    The journal holds the configured line, so only the argument vector can
    reject these cases: a verifier that trusted the journal would pass.
    """
    case = verification_case(
        tmp_path,
        Evidence(journals={"a1b2c3d4": (CAPACITY_3,)}, daemon_argv=argv),
    )
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == NO_CAPACITY, f"an unreadable capacity must be classified: {task}"
    for text in (
        expected,
        "invocation a1b2c3d4",
        "configured, not observed",
        "start-up journal line is not required",
        "Do not restart while work or device holders remain",
    ):
        assert text in message, f"{text!r} missing from: {message}"
    assert not case.sentinel.exists(), "unproven capacity must not continue"


def test_a_main_process_that_cannot_be_read_fails_closed(tmp_path) -> None:
    """A MainPID with no process behind it establishes no capacity."""
    case = verification_case(
        tmp_path,
        Evidence(journals={"a1b2c3d4": (CAPACITY_3,)}, daemon_argv=None),
    )
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == NO_CAPACITY, f"an absent process must be classified: {task}"
    assert "cannot read" in message, message
    assert not case.sentinel.exists(), "an unreadable process must not continue"


def test_a_main_pid_that_changes_during_the_read_is_rejected(tmp_path) -> None:
    """The recheck must name the process whose command line was read.

    Both reads report one invocation, but the second names another process, so
    the vector cannot be attributed to the unit's main process.
    """
    case = verification_case(
        tmp_path,
        # Each of the two attempts reads the daemon, then sees another process.
        Evidence(shows=(show(main_pid=MAIN_PID), show(main_pid="1")) * 2),
    )
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == NO_CAPACITY, f"a pid race must be classified: {task}"
    assert "MainPID changed from" in message, message
    assert not case.sentinel.exists(), "a race must not continue"


def test_an_active_unit_without_an_invocation_is_reported(tmp_path) -> None:
    """No invocation means no capacity evidence can be attributed at all."""
    case = verification_case(tmp_path, Evidence(shows=(show(""),)))
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == NO_INVOCATION, f"the missing invocation must be classified: {task}"
    assert "reports no current" in message, message
    assert "InvocationID" in message, message
    assert not case.sentinel.exists(), "a missing invocation must not continue"


def test_a_replaced_invocation_never_supplies_the_capacity(tmp_path) -> None:
    """Evidence read from the replaced invocation is withheld, not reused.

    Invocation ``a1b2c3d4`` logs the wrong capacity and is replaced by
    ``9f2e7d6c``, which logs the configured one. A passing run proves the
    earlier journal was discarded; accepting it would fail the agreement check.
    """
    case = verification_case(
        tmp_path,
        Evidence(
            shows=(show("a1b2c3d4"), show("9f2e7d6c")),
            journals={
                "a1b2c3d4": ("token pool capacity 2\n",),
                "9f2e7d6c": (CAPACITY_3,),
            },
        ),
    )
    result = case.run(start_timeout=1)
    assert result.is_successful(), result
    assert len(task_events(case.events, "runner_retry", WAIT)) == 1, (
        "the changed invocation must force one retry"
    )
    ok = task_events(case.events, "runner_on_ok", WAIT)
    final = event_result(ok[-1])
    assert final["invocation_id"] == "9f2e7d6c", final
    assert final["logged_capacity"] == 3, final
    assert final["argv_capacity"] == 3, final
    assert final["invocation_changed"] is False, final


@pytest.mark.parametrize(
    ("state", "reported"),
    [(FAILED, "is failed"), ("inactive", "is inactive")],
    ids=["failed", "inactive"],
)
def test_a_stopped_unit_fails_at_the_capacity_assertion(
    tmp_path, state: str, reported: str
) -> None:
    """A unit that is not active is rejected whatever it logged."""
    # The journal holds the configured capacity, so only the state check can
    # reject this unit: removing it would let the case pass.
    case = verification_case(
        tmp_path,
        Evidence(
            shows=(show(active_state=state, main_pid="0"),),
            journals={"a1b2c3d4": (CAPACITY_3,)},
        ),
    )
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == ASSERT, f"the strict assertion must decide: {task}"
    assert reported in message, message
    assert not case.sentinel.exists(), "a stopped unit must not continue"


@pytest.mark.parametrize(
    ("evidence", "expected"),
    [
        (Evidence(show_rcs=(1,)), "systemctl show guildmaster.service failed:"),
        (
            Evidence(journal_rcs=(1,)),
            "journalctl for invocation a1b2c3d4 failed:",
        ),
        (
            Evidence(show_rcs=(0, 1), journals={"a1b2c3d4": (CAPACITY_3,)}),
            "failed after journal query:",
        ),
    ],
    ids=["unit-query", "journal-query", "recheck"],
)
def test_a_failed_query_keeps_its_own_message(tmp_path, evidence, expected) -> None:
    """A transport failure is neither retried nor reported as missing evidence."""
    case = verification_case(tmp_path, evidence)
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == QUERY_ERROR, f"the query error must pass through: {task}"
    assert expected in message, message
    assert not task_events(case.events, "runner_retry", WAIT), (
        "a failed query must surface at once"
    )
    assert not case.sentinel.exists(), "a failed query must not continue"
    assert not task_messages(case.events, NO_CAPACITY), (
        "no rescue branch may report an unreadable command line for a query failure"
    )


def test_repeated_invocation_changes_report_unstable_evidence(tmp_path) -> None:
    """Evidence that changes on every attempt is never accepted.

    Each attempt observes one invocation and then a different one, so the
    wait exhausts its budget without ever holding a capacity that belongs to
    the unit it last saw.
    """
    case = verification_case(
        tmp_path,
        Evidence(
            shows=(
                show("a1b2c3d4"),
                show("b2c3d4e5"),
                show("c3d4e5f6"),
                show("d4e5f607"),
            ),
            journals={
                "a1b2c3d4": (CAPACITY_3,),
                "b2c3d4e5": (CAPACITY_3,),
                "c3d4e5f6": (CAPACITY_3,),
                "d4e5f607": (CAPACITY_3,),
            },
        ),
    )
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == UNSTABLE, f"unstable evidence must be classified: {task}"
    assert "changed invocation during verification" in message, message
    assert "replacement invocation d4e5f607" in message, (
        f"the final invocation must be named as the replacement: {message}"
    )
    assert not case.sentinel.exists(), "unstable evidence must not continue"


def test_an_activating_unit_reports_its_state_not_missing_evidence(
    tmp_path,
) -> None:
    """A start that never settles is a state failure, not an unreadable argv.

    The retained capacity line is present, so a missing-evidence diagnostic
    would be false; the timeout must be attributed to the unit's state.
    """
    case = verification_case(
        tmp_path,
        Evidence(
            shows=(show(active_state="activating"),),
            journals={"a1b2c3d4": (CAPACITY_3,)},
        ),
    )
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == NEVER_ACTIVE, f"the observed state must be classified: {task}"
    assert "did not become active within 1s" in message, message
    assert "it is activating" in message, message
    assert "command line" not in message, (
        "a unit that never started has no command line to blame"
    )
    assert not case.sentinel.exists(), "a starting unit must not continue"


def test_a_zero_timeout_still_reports_the_classified_diagnostic(tmp_path) -> None:
    """The bounded retry floor keeps the classifier reachable at zero timeout."""
    case = verification_case(tmp_path, Evidence(daemon_argv=()))
    result = case.run(start_timeout=0)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == NO_CAPACITY, (
        f"a zero timeout must still classify the gap, not assert: {task}"
    )
    assert "no --tokens option" in message, message


def test_an_activating_unit_without_an_invocation_reports_the_stall(
    tmp_path,
) -> None:
    """A start with no invocation yet is a stalled start, not a missing unit.

    The no-invocation diagnostic describes an active unit, so a unit that is
    still activating must reach the stalled-activation branch instead.
    """
    case = verification_case(
        tmp_path,
        Evidence(shows=(show("", active_state="activating"),)),
    )
    result = case.run(start_timeout=1)
    assert result.has_failures(), result
    task, message = terminal_failure(case.events)
    assert task == NEVER_ACTIVE, (
        f"an activating unit without an invocation is stalled: {task}"
    )
    assert "did not become active within 1s" in message, message
    assert "it is activating" in message, message
    assert not case.sentinel.exists(), "a starting unit must not continue"
