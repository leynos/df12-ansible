"""Property tests for the CodeGraph engine lifecycle decision split.

The suite generates combinations of engine management state — the role switch,
check mode, the runtime probe return code, unit, drop-in, and staged-binary
change flags, and the presence of an existing system unit file — and evaluates
the role's own ``when:`` clauses against each combination. It asserts effect-level invariants:
no mutation in check mode, reload only after a unit or drop-in change, restart
only for a changed active engine, start only for the documented inactive or
absent return codes, a released service when the role stops managing it, and no
lifecycle action when the probe itself fails.
"""

import collections.abc as cabc
import dataclasses
import functools

import jinja2
from conftest import REPO_ROOT
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import YamlTask, find_yaml_task, load_yaml_tasks

CODEGRAPH_DAEMON_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/codegraph_engine.yml"
)
RESTART_TASK = "Restart changed CodeGraph engine service"
START_TASK = "Start stopped CodeGraph engine service"
RELOAD_TASK = "Reload system units for the CodeGraph engine"
ENABLE_TASK = "Enable CodeGraph engine service"
DISABLE_TASK = "Stop and disable the CodeGraph engine service"
PROBE_TASK = "Check CodeGraph engine runtime state"
DOCUMENTED_RUNTIME_CODES = (0, 3, 4)

_ENVIRONMENT = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)
_ENVIRONMENT.filters["bool"] = bool


@dataclasses.dataclass(frozen=True, slots=True)
class EngineState:
    """One generated combination of CodeGraph engine lifecycle inputs.

    Parameters
    ----------
    manage : bool
        Value of the ``agent_tools_manage_codegraph_daemon`` role switch.
    check_mode : bool
        Whether the play runs in Ansible check mode.
    runtime_rc : int
        Return code reported by the runtime probe.
    unit_changed : bool
        Whether the unit install task reported a change.
    resources_changed : bool
        Whether the resource-control drop-in task reported a change.
    binary_changed : bool
        Whether staging copied a changed engine binary or version marker.
    service_file_exists : bool
        Whether a managed system unit file exists on the host.
    """

    manage: bool
    check_mode: bool
    runtime_rc: int
    unit_changed: bool
    resources_changed: bool
    binary_changed: bool
    service_file_exists: bool


def _runtime_codes() -> st.SearchStrategy[int]:
    """Return probe return codes mixing documented and arbitrary values."""
    return st.one_of(
        st.sampled_from((*DOCUMENTED_RUNTIME_CODES, 1, 127, 2)),
        st.integers(min_value=-128, max_value=255),
    )


def _engine_states() -> st.SearchStrategy[EngineState]:
    """Return generated lifecycle input combinations."""
    return st.builds(
        EngineState,
        manage=st.booleans(),
        check_mode=st.booleans(),
        runtime_rc=_runtime_codes(),
        unit_changed=st.booleans(),
        resources_changed=st.booleans(),
        binary_changed=st.booleans(),
        service_file_exists=st.booleans(),
    )


@functools.cache
def _tasks() -> list[YamlTask]:
    """Return the CodeGraph engine lifecycle tasks, parsed on first use."""
    return load_yaml_tasks(CODEGRAPH_DAEMON_TASKS)


def _conditions(task_name: str) -> tuple[str, ...]:
    """Return the role's ``when:`` clauses for *task_name*.

    Parameters
    ----------
    task_name : str
        Exact task name in the role task file.

    Returns
    -------
    tuple[str, ...]
        One clause per entry, normalizing a bare string to a one-item tuple.
    """
    task = find_yaml_task(_tasks(), task_name)
    when = task.get("when", [])
    if isinstance(when, str):
        return (when,)
    assert isinstance(when, list), f"{task_name} must declare a when list: {when!r}"
    return tuple(str(clause) for clause in when)


def _state_variables(state: EngineState) -> dict[str, object]:
    """Return the Ansible variables the lifecycle clauses reference."""
    return {
        "agent_tools_manage_codegraph_daemon": state.manage,
        "ansible_check_mode": state.check_mode,
        "agent_tools_codegraph_engine_runtime_state": {"rc": state.runtime_rc},
        "agent_tools_codegraph_engine_unit_write": {"changed": state.unit_changed},
        "agent_tools_codegraph_engine_resources": {"changed": state.resources_changed},
        "agent_tools_codegraph_engine_staged": {"changed": state.binary_changed},
        "agent_tools_codegraph_engine_unit_file": {
            "stat": {"exists": state.service_file_exists}
        },
    }


@functools.cache
def _compile(expression: str) -> cabc.Callable[..., object]:
    """Compile one role expression into a callable."""
    return _ENVIRONMENT.compile_expression(expression, undefined_to_none=False)


def _evaluate(expression: str, state: EngineState) -> bool:
    """Return whether *expression* holds for *state*."""
    return bool(_compile(expression)(**_state_variables(state)))


def _runs(task_name: str, state: EngineState) -> bool:
    """Return whether the named task runs for *state*."""
    return all(_evaluate(clause, state) for clause in _conditions(task_name))


@given(state=_engine_states())
@settings(max_examples=200)
def test_check_mode_never_mutates_engine_state(state: EngineState) -> None:
    """Check mode must select no lifecycle action for any input combination.

    Every mutating task — reload, enable, restart, start, and disable — is
    gated on ``not ansible_check_mode``, so a dry run must never touch the
    service. The property passes when no action runs whenever check mode is on.

    """
    actions = (
        _runs(RELOAD_TASK, state),
        _runs(ENABLE_TASK, state),
        _runs(RESTART_TASK, state),
        _runs(START_TASK, state),
        _runs(DISABLE_TASK, state),
    )
    assert not state.check_mode or not any(actions), (
        f"check mode must not mutate the engine: {state!r}"
    )


@given(state=_engine_states())
@settings(max_examples=200)
def test_restart_requires_an_active_changed_engine(state: EngineState) -> None:
    """Restart must stay limited to a changed, active, managed engine.

    The restart clause requires the management switch, a real run, an active
    runtime probe result, and a changed staged binary, unit, or resource-control
    drop-in. The property passes when every restart implies all four inputs.

    """
    restarts = _runs(RESTART_TASK, state)
    changed = state.binary_changed or state.unit_changed or state.resources_changed
    assert not restarts or state.manage, (
        f"an unmanaged engine must not restart: {state!r}"
    )
    assert not restarts or not state.check_mode, (
        f"check mode must not restart: {state!r}"
    )
    assert not restarts or state.runtime_rc == 0, (
        f"an inactive engine must not restart: {state!r}"
    )
    assert not restarts or changed, (
        f"a restart requires a binary, unit, or drop-in change: {state!r}"
    )


@given(state=_engine_states())
@settings(max_examples=200)
def test_reload_follows_definition_changes(state: EngineState) -> None:
    """The system manager must reload exactly when a managed definition changes.

    A changed unit or resource-control drop-in must reach systemd through a
    reload on a real, managed run, and nothing else may trigger one. The
    property passes when the reload decision equals that conjunction.

    """
    definition_changed = state.unit_changed or state.resources_changed
    expected = state.manage and not state.check_mode and definition_changed
    assert _runs(RELOAD_TASK, state) is expected, (
        f"reload must track unit and drop-in changes: {state!r}"
    )


@given(state=_engine_states())
@settings(max_examples=200)
def test_start_requires_a_documented_stopped_state(state: EngineState) -> None:
    """Start must stay limited to the documented inactive or absent codes.

    The start clause requires the management switch, a real run, and a probe
    result of 3 (loaded but inactive or failed) or 4 (unit unknown). The
    property passes when every start implies those inputs, so a probe error can
    never be read as a stopped engine.

    """
    starts = _runs(START_TASK, state)
    assert not starts or state.manage, f"an unmanaged engine must not start: {state!r}"
    assert not starts or not state.check_mode, f"check mode must not start: {state!r}"
    assert not starts or state.runtime_rc in {3, 4}, (
        f"only a documented stopped state may start: {state!r}"
    )


@given(state=_engine_states())
@settings(max_examples=200)
def test_lifecycle_selects_at_most_one_state_change(state: EngineState) -> None:
    """Start and restart must never be requested together.

    The role either restarts an active engine after a change or starts a
    stopped one, so the two state changes are mutually exclusive for every
    input combination. The property passes when no state selects both.

    """
    assert not (_runs(RESTART_TASK, state) and _runs(START_TASK, state)), (
        f"start and restart must be mutually exclusive: {state!r}"
    )


@given(state=_engine_states())
@settings(max_examples=200)
def test_released_ownership_runs_no_lifecycle_action(state: EngineState) -> None:
    """A released engine must only be handed off, never started or reloaded.

    When the role does not manage the engine it must leave reload, enable,
    start, and restart to whichever owner takes over, and only stop and disable
    an existing unit file. The property passes when no other action runs.

    """
    actions = (
        _runs(RELOAD_TASK, state),
        _runs(ENABLE_TASK, state),
        _runs(RESTART_TASK, state),
        _runs(START_TASK, state),
    )
    assert state.manage or not any(actions), (
        f"a released engine must not be managed: {state!r}"
    )


@given(state=_engine_states())
@settings(max_examples=200)
def test_probe_failure_blocks_every_lifecycle_action(state: EngineState) -> None:
    """An unusable runtime probe must not be read as a stopped engine.

    Return codes outside the documented set mean the probe could not determine
    the state, so the role must fail instead of starting or restarting. The
    property passes when no lifecycle action runs for an undocumented code.

    """
    actions = (
        _runs(RESTART_TASK, state),
        _runs(START_TASK, state),
    )
    assert state.runtime_rc in DOCUMENTED_RUNTIME_CODES or not any(actions), (
        f"a failed probe must not select an action: {state!r}"
    )


@given(runtime_rc=st.integers(min_value=-128, max_value=255))
def test_probe_failure_condition_matches_documented_codes(runtime_rc: int) -> None:
    """The probe must fail exactly on undocumented return codes.

    The runtime probe treats 0, 3, and 4 as documented states and fails for
    every other code, surfacing command-not-found, user-manager, and permission
    errors. The property passes when the failure condition matches the
    documented set for every integer return code.

    """
    state = EngineState(
        manage=True,
        check_mode=False,
        runtime_rc=runtime_rc,
        unit_changed=False,
        resources_changed=False,
        binary_changed=False,
        service_file_exists=False,
    )
    probe = find_yaml_task(_tasks(), PROBE_TASK)
    failed = _evaluate(str(probe["failed_when"]), state)
    assert failed is (runtime_rc not in DOCUMENTED_RUNTIME_CODES), (
        f"probe failure must track the documented codes: rc={runtime_rc}"
    )


def test_default_managed_state_starts_the_stopped_engine() -> None:
    """A first managed converge must enable and start without a restart.

    The default managed state — no check mode, an inactive runtime probe, an
    unchanged binary, and no existing unit — must select enablement and start
    only. The example passes when enable and start run and restart and disable
    do not.

    """
    state = EngineState(
        manage=True,
        check_mode=False,
        runtime_rc=3,
        unit_changed=False,
        resources_changed=False,
        binary_changed=False,
        service_file_exists=False,
    )
    assert _runs(ENABLE_TASK, state), "a managed engine must be enabled"
    assert _runs(START_TASK, state), "a stopped engine must be started"
    assert not _runs(RESTART_TASK, state), "a stopped engine must not be restarted"
    assert not _runs(DISABLE_TASK, state), "a managed engine must not be released"


def test_idle_active_engine_without_changes_is_left_alone() -> None:
    """An unchanged, active, managed engine must receive no action.

    The example passes when reload, enable, restart, and start all stay off for
    an active engine whose unit and binary are unchanged.

    """
    state = EngineState(
        manage=True,
        check_mode=False,
        runtime_rc=0,
        unit_changed=False,
        resources_changed=False,
        binary_changed=False,
        service_file_exists=True,
    )
    assert not _runs(RESTART_TASK, state), "an unchanged engine must not restart"
    assert not _runs(START_TASK, state), "an active engine must not be started"
    assert not _runs(RELOAD_TASK, state), "an unchanged unit must not be reloaded"
