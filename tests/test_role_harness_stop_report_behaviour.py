"""What a developer reads when a run stops without a failed task."""

from __future__ import annotations

import typing as typ

from pytest_bdd import given, parsers, scenarios, then, when
from role_harness import (
    FailedRoleResult,
    RoleHarness,
    RoleHarnessConfig,
    RoleResult,
)
from role_harness.conftest import EXAMPLE_MARKER_ROLE
from role_harness_stop_doubles import StoppedRunner, events

if typ.TYPE_CHECKING:
    from pathlib import Path

scenarios("features/role_harness_run_diagnostics.feature")


@given(
    "a role test whose Ansible process is killed during a task",
    target_fixture="harness",
)
def killed_run(tmp_path: Path) -> RoleHarness:
    """Give the harness a runner whose process dies before a result.

    Parameters
    ----------
    tmp_path
        The test's temporary directory.

    Returns
    -------
    RoleHarness
        The harness under test.
    """
    runner = StoppedRunner(events=events(complete=False, result="none"))
    return RoleHarness(
        tmp_path,
        EXAMPLE_MARKER_ROLE,
        config=RoleHarnessConfig(runner_run=typ.cast("typ.Any", lambda **_: runner)),
    )


@when("the developer runs the role", target_fixture="result")
def run_the_role(harness: RoleHarness) -> RoleResult:
    """Converge the role.

    Parameters
    ----------
    harness
        The harness under test.

    Returns
    -------
    RoleResult
        What the developer's test receives.
    """
    return harness.converge({})


@then(parsers.parse("the assertion message gives the exit status {status:d}"))
def gives_the_status(result: RoleResult, status: int) -> None:
    """Check the status and the runner's word for the end.

    Parameters
    ----------
    result
        The failed result.
    status
        Expected exit status.
    """
    assert f"exit status: {status}; state: failed" in str(result), result


@then("the assertion message names the task file and line")
def names_the_place(result: RoleResult) -> None:
    """Check the place, shown even when the name is withheld.

    Parameters
    ----------
    result
        The failed result.
    """
    assert "/role/tasks/main.yml:1" in str(result), result
    assert "First task'" not in str(result).split("--- output", maxsplit=1)[0], result


@then("the assertion message ends with the output and standard error")
def ends_with_the_streams(result: RoleResult) -> None:
    """Check that both streams close the message.

    Parameters
    ----------
    result
        The failed result.
    """
    assert isinstance(result, FailedRoleResult), result
    assert str(result.diagnostics).endswith(
        "--- output (end) ---\n"
        "TASK [(name withheld: no result shows the task is not no_log)]\n"
        "ok: [localhost]\n"
        "--- standard error (end) ---\n"
        "something broke"
    ), result
