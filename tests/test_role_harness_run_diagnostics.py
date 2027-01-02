"""A run that fails says what it was doing when it stopped.

A run can end without a failed task, and the task counts then say nothing
about why. The harness reports the exit status, the runner's state, the last
task started and the end of Ansible's output and standard error.
"""

from __future__ import annotations

import typing as typ

import pytest
import yaml
from role_harness import (
    FailedRoleResult,
    RoleHarness,
    RoleHarnessConfig,
    RunDiagnostics,
)
from role_harness.runner_support import _parse_role_result, _RunnerLike
from role_harness_stop_doubles import StoppedRunner, events

if typ.TYPE_CHECKING:
    from pathlib import Path

HIDDEN = "a-value-never-to-be-shown"
ROLE = "dev_env_rocky_tests.role_harness.stops"


def _diagnostics(result: object) -> RunDiagnostics:
    """Return the diagnostics of a result that must have failed."""
    assert isinstance(result, FailedRoleResult), result
    assert result.diagnostics is not None, result
    return result.diagnostics


@pytest.mark.parametrize("complete", [True, False], ids=["stats", "no-stats"])
def test_a_run_that_stops_without_a_failed_task_says_where(complete: bool) -> None:
    """The last task and both streams survive into the assertion message."""
    runner = StoppedRunner(events=events(complete=complete))

    result = _parse_role_result(typ.cast("_RunnerLike", runner))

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

    found = _diagnostics(_parse_role_result(typ.cast("_RunnerLike", runner)))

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

    tail = getattr(
        _diagnostics(_parse_role_result(typ.cast("_RunnerLike", runner))), stream
    )

    assert tail.count("\n") < 30, tail
    assert len(tail) <= 4000, len(tail)
    assert tail.endswith("the end"), tail[-100:]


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

    assert found.exit_status == 127, found
    assert found.last_task is None, found
    assert "ansible-playbook" in found.output_tail + found.error_tail, found


def test_a_role_that_does_not_exist_reports_what_ansible_said(
    tmp_path: Path,
) -> None:
    """No task ran, so the output is all there is."""
    harness = _harness(tmp_path, [], "dev_env_rocky_tests.role_harness.absent")

    found = _diagnostics(harness.converge({}))

    assert found.exit_status != 0, found
    assert found.last_task is None, found
    assert "absent" in found.output_tail + found.error_tail, found


def test_an_ordinary_failed_task_is_named(tmp_path: Path) -> None:
    """Its result shows that the name may be shown."""
    tasks: list[dict[str, object]] = [
        {"name": "Fail plainly", "ansible.builtin.command": "/bin/false"}
    ]

    found = _diagnostics(_harness(tmp_path, tasks).converge({}))

    assert found.last_task == "Fail plainly", found
    assert "fatal" in found.output_tail, found


def test_a_hidden_value_in_a_result_stays_hidden(tmp_path: Path) -> None:
    """Ansible censors the result of a ``no_log`` task."""
    tasks: list[dict[str, object]] = [
        {"ansible.builtin.command": f"/bin/false {HIDDEN}", "no_log": True}
    ]

    result = _harness(tmp_path, tasks).converge({})

    assert "censored" in _diagnostics(result).output_tail, result
    assert HIDDEN not in str(result), "a hidden value must stay hidden"


def test_the_name_of_a_no_log_task_is_withheld_from_the_last_task(
    tmp_path: Path,
) -> None:
    """Ansible still prints the name, which the guide warns about."""
    tasks: list[dict[str, object]] = [
        {
            "name": "Use {{ hidden_value }}",
            "ansible.builtin.command": "/bin/false",
            "no_log": True,
        }
    ]

    found = _diagnostics(_harness(tmp_path, tasks).converge({"hidden_value": HIDDEN}))

    assert found.last_task is not None, found
    assert HIDDEN not in found.last_task, found
    assert "tasks/main.yml:1" in str(found.last_task_at), found
    # The limit of the redaction: the task banner in the output is Ansible's.
    assert HIDDEN in found.output_tail, found


def test_a_successful_run_keeps_no_output(tmp_path: Path) -> None:
    """Only a failure needs the report."""
    tasks: list[dict[str, object]] = [{"ansible.builtin.meta": "noop"}]

    result = _harness(tmp_path, tasks).converge({})

    assert result.is_successful(), result
    assert "output_tail" not in str(result), result
