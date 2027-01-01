"""A run that fails says what it was doing when it stopped.

A run can end without a failed task, and the task counts then say nothing
about why. The harness reports the exit status, the runner's state, the last
task started and the end of Ansible's output and standard error.
"""

from __future__ import annotations

import dataclasses
import io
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

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

HIDDEN = "a-value-never-to-be-shown"
ROLE = "dev_env_rocky_tests.role_harness.stops"
STATS = {"changed": {}, "ok": {"localhost": 1}, "failures": {}}


@dataclasses.dataclass(slots=True)
class _StoppedRunner:
    """Runner double for a run that ended without a failed task."""

    events: cabc.Iterable[object]
    stats: object = dataclasses.field(default_factory=lambda: STATS)
    output: str = "TASK [First task]\nok: [localhost]\n"
    errors: str = "something broke\n"
    rc: int = -9
    status: str = "failed"

    @property
    def stdout(self) -> io.StringIO:
        """A fresh handle on the run's output.

        Returns
        -------
        io.StringIO
            The output.
        """
        return io.StringIO(self.output)

    @property
    def stderr(self) -> io.StringIO:
        """A fresh handle on the run's standard error.

        Returns
        -------
        io.StringIO
            The errors.
        """
        return io.StringIO(self.errors)


def _events(*, complete: bool = True) -> list[object]:
    """Return a task start, followed by the statistics when complete."""
    started: list[object] = [
        {"event": "playbook_on_task_start", "event_data": {"task": "First task"}}
    ]
    return [*started, {"event": "playbook_on_stats"}] if complete else started


def _diagnostics(result: object) -> RunDiagnostics:
    """Return the diagnostics of a result that must have failed."""
    assert isinstance(result, FailedRoleResult), result
    assert result.diagnostics is not None, result
    return result.diagnostics


@pytest.mark.parametrize("complete", [True, False], ids=["stats", "no-stats"])
def test_a_run_that_stops_without_a_failed_task_says_where(complete: bool) -> None:
    """The last task and both streams survive into the assertion message."""
    runner = _StoppedRunner(events=_events(complete=complete))

    result = _parse_role_result(typ.cast("_RunnerLike", runner))

    found = _diagnostics(result)
    assert (found.exit_status, found.state) == (-9, "failed"), found
    assert found.last_task == "First task", found
    for fragment in ("-9", "First task", "ok: [localhost]", "something broke"):
        assert fragment in str(result), result


def test_the_reported_output_is_bounded_and_keeps_the_end() -> None:
    """Neither many lines nor one long line makes the report grow."""
    runner = _StoppedRunner(
        events=_events(),
        output="".join(f"line {number}\n" for number in range(100_000)),
        errors="x" * 1_000_000 + "the end",
    )

    found = _diagnostics(_parse_role_result(typ.cast("_RunnerLike", runner)))

    assert found.output_tail.endswith("line 99999"), found.output_tail[-100:]
    assert "line 1\n" not in found.output_tail, "the start must be dropped"
    assert found.error_tail.endswith("the end"), found.error_tail[-100:]
    assert len(str(found)) < 12_000, "the report must stay small"


def _harness(tmp_path: Path, tasks: list[dict[str, object]], role: str) -> RoleHarness:
    """Build a role of the given tasks and return a harness that runs *role*."""
    directory = (
        tmp_path / "ansible_collections/dev_env_rocky_tests/role_harness/roles/stops"
    )
    (directory / "tasks").mkdir(parents=True)
    (directory / "tasks/main.yml").write_text(yaml.safe_dump(tasks), encoding="utf-8")
    return RoleHarness(
        tmp_path / "runner",
        role,
        config=RoleHarnessConfig(collections_path=tmp_path, repo_root=tmp_path),
    )


def test_a_run_that_cannot_start_reports_what_ansible_said(tmp_path: Path) -> None:
    """No task ran, so the output is all there is."""
    harness = _harness(tmp_path, [], "dev_env_rocky_tests.role_harness.absent")

    result = harness.converge({})

    found = _diagnostics(result)
    assert found.exit_status != 0, found
    assert found.last_task is None, found
    assert "absent" in found.output_tail + found.error_tail, found


def test_an_ordinary_failed_task_is_named_and_hidden_values_stay_hidden(
    tmp_path: Path,
) -> None:
    """A value a task marks ``no_log`` never reaches the report."""
    tasks: list[dict[str, object]] = [
        {
            "name": "Fail while holding a hidden value",
            "ansible.builtin.command": f"/bin/false {HIDDEN}",
            "no_log": True,
        }
    ]

    result = _harness(tmp_path, tasks, ROLE).converge({})

    found = _diagnostics(result)
    assert found.exit_status != 0, found
    assert found.last_task is not None, found
    assert "Fail while holding a hidden value" in found.last_task, found
    assert "fatal" in found.output_tail, found
    assert HIDDEN not in str(result), "a hidden value must stay hidden"


def test_a_successful_run_keeps_no_output(tmp_path: Path) -> None:
    """Only a failure needs the report."""
    tasks: list[dict[str, object]] = [{"ansible.builtin.meta": "noop"}]

    result = _harness(tmp_path, tasks, ROLE).converge({})

    assert result.is_successful(), result
    assert "output_tail" not in str(result), result
