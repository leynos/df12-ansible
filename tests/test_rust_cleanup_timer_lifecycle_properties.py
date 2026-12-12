"""Property-test the rust-cleanup timer lifecycle task conditions."""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import functools

import jinja2
from conftest import REPO_ROOT
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks

RUST_CLEANUP_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/rust_cleanup/tasks/main.yml"
)
ENABLE_TASK = "Enable rust-cleanup timer"
RELOAD_TASK = "Reload user systemd for rust-cleanup units"
PROBE_TASK = "Check rust-cleanup timer runtime state"
RESTART_TASK = "Restart changed rust-cleanup timer"
START_TASK = "Start stopped rust-cleanup timer"
DOCUMENTED_PROBE_CODES = (0, 3, 4)

_ENVIRONMENT = jinja2.Environment(undefined=jinja2.StrictUndefined)


@dataclasses.dataclass(frozen=True, slots=True)
class TimerState:
    """One generated combination of timer provisioning inputs."""

    check_mode: bool
    service_changed: bool
    timer_changed: bool
    probe_rc: int


def _timer_states() -> st.SearchStrategy[TimerState]:
    """Return check-mode, unit-change, and probe-code combinations."""
    return st.builds(
        TimerState,
        check_mode=st.booleans(),
        service_changed=st.booleans(),
        timer_changed=st.booleans(),
        probe_rc=st.integers(min_value=-128, max_value=255),
    )


@functools.cache
def _tasks() -> list[YamlTask]:
    """Load the rust-cleanup role tasks once for generated examples."""
    return load_yaml_tasks(RUST_CLEANUP_TASKS)


def _conditions(task_name: str) -> tuple[str, ...]:
    """Return the named task's ``when`` clauses as a tuple."""
    when = find_yaml_task(_tasks(), task_name).get("when", [])
    if isinstance(when, str):
        return (when,)
    assert isinstance(when, list), f"{task_name} must use a when list"
    return tuple(str(clause) for clause in when)


def _state_variables(state: TimerState) -> dict[str, object]:
    """Build the Ansible values referenced by the lifecycle conditions."""
    return {
        "ansible_check_mode": state.check_mode,
        "rust_cleanup_service": {"changed": state.service_changed},
        "rust_cleanup_timer": {"changed": state.timer_changed},
        "rust_cleanup_timer_runtime_state": {"rc": state.probe_rc},
    }


@functools.cache
def _compile(expression: str) -> cabc.Callable[..., object]:
    """Compile a role expression for repeated Hypothesis examples."""
    return _ENVIRONMENT.compile_expression(expression, undefined_to_none=False)


def _evaluate(expression: str, state: TimerState) -> bool:
    """Evaluate one parsed role condition for a generated state."""
    return bool(_compile(expression)(**_state_variables(state)))


def _runs(task_name: str, state: TimerState) -> bool:
    """Return whether every condition for a named role task holds."""
    return all(_evaluate(condition, state) for condition in _conditions(task_name))


@given(state=_timer_states())
@settings(max_examples=200)
def test_timer_lifecycle_decisions_hold_for_generated_states(
    state: TimerState,
) -> None:
    """Keep timer enable, reload, probe, restart, and start decisions coherent.

    The generated state matrix includes check mode, independent changes to
    both rendered unit files, and documented or arbitrary probe return codes.
    The assertions evaluate the role's own Jinja ``when`` clauses so they
    detect behavioural drift as well as literal clause changes.
    """
    should_run = not state.check_mode
    definition_changed = state.service_changed or state.timer_changed
    should_restart = should_run and state.probe_rc == 0 and definition_changed
    should_start = should_run and state.probe_rc in {3, 4}

    assert _runs(ENABLE_TASK, state) is should_run, (
        f"timer enablement must be check-mode safe: {state!r}"
    )
    assert _runs(RELOAD_TASK, state) is (should_run and definition_changed), (
        f"reload must follow changed unit definitions: {state!r}"
    )
    assert _runs(PROBE_TASK, state), (
        f"the read-only runtime probe must not carry its own when guard: {state!r}"
    )
    assert _runs(RESTART_TASK, state) is should_restart, (
        f"only an active timer with changed units may restart: {state!r}"
    )
    assert _runs(START_TASK, state) is should_start, (
        f"only documented inactive or absent states may start: {state!r}"
    )
    assert not (_runs(RESTART_TASK, state) and _runs(START_TASK, state)), (
        f"start and restart must remain mutually exclusive: {state!r}"
    )

    probe = find_yaml_task(_tasks(), PROBE_TASK)
    failed = _evaluate(str(probe["failed_when"]), state)
    assert failed is (state.probe_rc not in DOCUMENTED_PROBE_CODES), (
        f"the probe must reject unexpected return codes: {state!r}"
    )
