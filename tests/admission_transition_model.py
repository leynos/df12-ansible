"""An independent model of admission restart intent and legacy retirement.

The model states the contract that the generated transition suite compares the
production Ansible tasks against. It is derived from the role's documented
invariants, not from the order of the production task files, and it imports no
Ansible code and reads no production YAML. That separation is what makes a
disagreement between the model and the role informative.

The rule table is the whole contract:

| Rule | Statement |
| --- | --- |
| Install need | An install is needed when the revision differs or a link is invalid. |
| Intent first | A needed install records intent before mutating the package. |
| Changed render | A changed slot value records intent before the render. |
| Torn install | A fault after the receipt leaves invalid links to repair. |
| Deferred run | Deferring activation keeps intent, legacy paths and restarts nothing. |
| Restart | Pending intent attempts one restart; failure keeps it and stops. |
| Verification | Unhealthy verification keeps legacy; healthy retires both. |
| Finality | A retired legacy path is never recreated. |

The model covers a finite input space: two revisions, two slot values, a
three-valued install fault, a boolean restart fault, and a two-valued
verification outcome across at most three transitions per generated example.
It is a specification aid, not a formal proof and not an exhaustive
enumeration.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from admission_transition_types import (
    TASK_INSTALL,
    TASK_RESTART,
    TASK_VERIFY_HEALTHY,
    BoundaryProbes,
)

type InstallFault = typ.Literal["none", "before_mutation", "after_receipt"]
type VerificationOutcome = typ.Literal["healthy", "unhealthy"]

SUPERVISOR_UNIT = "buildlimits-supervisor.service"
SCCACHE_UNIT = "buildlimits-sccache.service"


@dataclasses.dataclass(frozen=True, slots=True)
class TransitionState:
    """The modelled state between two role runs.

    Parameters
    ----------
    installed_revision
        Revision named by the installed receipt, or ``None`` when absent.
    links_valid
        Whether all seven console-script links are current and executable.
    rendered_slots
        Slot value in the rendered supervisor configuration, or ``None``.
    restart_pending
        Whether the pending-restart marker exists.
    legacy_environment
        Whether the vendored uv tool environment still exists.
    legacy_source
        Whether the vendored source directory still exists.
    install_calls
        Cumulative number of ``uv tool install`` invocations.
    built
        Revisions with a complete release installed, which a switch reuses.
    sccache_enabled
        Whether the managed sccache unit is enabled in the user manager.
    supervisor_enabled
        Whether the supervisor unit is enabled in the user manager.
    supervisor_active
        Whether the supervisor unit is active in the user manager.
    """

    installed_revision: str | None = None
    links_valid: bool = False
    rendered_slots: int | None = None
    restart_pending: bool = False
    legacy_environment: bool = True
    legacy_source: bool = True
    install_calls: int = 0
    built: frozenset[str] = frozenset()
    sccache_enabled: bool = False
    supervisor_enabled: bool = False
    supervisor_active: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class TransitionInput:
    """One requested role run.

    Parameters
    ----------
    revision
        Full commit the run asks for.
    slots
        Slot count the run renders.
    activate
        Whether activation, verification and retirement are enabled.
    install_fault
        Package fault to inject, if any.
    restart_fault
        Whether the supervisor restart fails.
    verification
        Whether the supervisor reports healthy status.
    """

    revision: str
    slots: int
    activate: bool
    install_fault: InstallFault = "none"
    restart_fault: bool = False
    verification: VerificationOutcome = "healthy"


@dataclasses.dataclass(frozen=True, slots=True)
class TransitionObservation:
    """What one production run must do, derived from the rules.

    Parameters
    ----------
    run_failed
        Whether the run fails.
    failing_task
        Production task expected to fail, or ``None`` on success.
    intent_after
        Whether the marker exists after the run.
    legacy_environment_after
        Whether the vendored tool environment exists after the run.
    legacy_source_after
        Whether the vendored source directory exists after the run.
    installed_revision_after
        Receipt revision after the run, or ``None``.
    links_valid_after
        Whether all console-script links are valid after the run.
    rendered_slots_after
        Rendered slot value after the run, or ``None``.
    install_calls
        ``uv tool install`` invocations made by this run.
    restart_attempts
        Supervisor restart invocations made by this run.
    restart_succeeded
        Whether an attempted restart completed successfully.
    status_attempts
        Supervisor status queries made by this run.
    verification_reached
        Whether production verification started.
    retirement_attempted
        Whether production retirement ran.
    probes
        Boundary observations the run must produce.
    service_operations
        User-manager operations the run must invoke.
    service_units
        Unit-scoped mutating operations as ``(operation, unit)`` pairs.
    """

    run_failed: bool
    failing_task: str | None
    intent_after: bool
    legacy_environment_after: bool
    legacy_source_after: bool
    installed_revision_after: str | None
    links_valid_after: bool
    rendered_slots_after: int | None
    install_calls: int
    restart_attempts: int
    restart_succeeded: bool
    status_attempts: int
    verification_reached: bool
    retirement_attempted: bool
    probes: BoundaryProbes
    service_operations: frozenset[str]
    service_units: frozenset[tuple[str, str]]


@dataclasses.dataclass(slots=True)
class _Progress:
    """Mutable working state for one modelled transition."""

    intent: bool
    legacy_environment: bool
    legacy_source: bool
    installed_revision: str | None
    links_valid: bool
    rendered_slots: int | None
    sccache_enabled: bool
    supervisor_enabled: bool
    supervisor_active: bool
    install_calls: int = 0
    built: frozenset[str] = frozenset()
    restart_attempts: int = 0
    restart_succeeded: bool = False
    status_attempts: int = 0
    verification_reached: bool = False
    retirement_attempted: bool = False
    run_failed: bool = False
    failing_task: str | None = None
    units_changed: bool = False
    marker_at_config_write: bool | None = None
    marker_at_install: list[bool] = dataclasses.field(default_factory=list)
    marker_at_restart: list[bool] = dataclasses.field(default_factory=list)
    legacy_at_restart: list[tuple[bool, bool]] = dataclasses.field(default_factory=list)
    service_operations: set[str] = dataclasses.field(default_factory=set)
    service_units: set[tuple[str, str]] = dataclasses.field(default_factory=set)


def step(
    state: TransitionState, request: TransitionInput
) -> tuple[TransitionState, TransitionObservation]:
    """Apply one requested role run to ``state``.

    Parameters
    ----------
    state
        State before the run.
    request
        Requested run inputs.

    Returns
    -------
    tuple[TransitionState, TransitionObservation]
        The state after the run and the observations the run must produce.
    """
    progress = _Progress(
        intent=state.restart_pending,
        legacy_environment=state.legacy_environment,
        legacy_source=state.legacy_source,
        installed_revision=state.installed_revision,
        links_valid=state.links_valid,
        rendered_slots=state.rendered_slots,
        install_calls=state.install_calls,
        built=state.built,
        sccache_enabled=state.sccache_enabled,
        supervisor_enabled=state.supervisor_enabled,
        supervisor_active=state.supervisor_active,
    )
    _install_phase(progress, request)
    if not progress.run_failed:
        _render_phase(progress, request)
    if not progress.run_failed and request.activate:
        _activation_phase(progress, request)
    return _next_state(progress), _observation(progress)


def _install_phase(progress: _Progress, request: TransitionInput) -> None:
    """Build a missing release beside the active one, then switch to it."""
    previous_revision = progress.installed_revision
    if previous_revision == request.revision and progress.links_valid:
        return
    progress.intent = True
    # A release already installed is switched to without running uv; a failed
    # build leaves the active release and its links as they were.
    if request.revision not in progress.built or not progress.links_valid:
        progress.install_calls += 1
        progress.marker_at_install.append(progress.intent)
        if request.install_fault != "none":
            progress.run_failed = True
            progress.failing_task = TASK_INSTALL
            return
        progress.built |= {request.revision}
    progress.installed_revision = request.revision
    progress.links_valid = True
    progress.units_changed = (
        progress.rendered_slots is None or previous_revision != request.revision
    )


def _render_phase(progress: _Progress, request: TransitionInput) -> None:
    """Apply the configuration-render rule."""
    if progress.rendered_slots is None:
        progress.units_changed = True
    if progress.rendered_slots != request.slots:
        progress.intent = True
        progress.marker_at_config_write = True
    progress.rendered_slots = request.slots


def _activation_phase(progress: _Progress, request: TransitionInput) -> None:
    """Apply the restart, verification and retirement rules."""
    progress.service_operations.add("is-active")
    if progress.units_changed:
        progress.service_operations.add("daemon-reload")
    if progress.intent:
        _restart_phase(progress, request)
        if progress.run_failed:
            return
    progress.service_operations.update({"is-enabled", "show"})
    if not progress.sccache_enabled:
        progress.service_operations.add("enable")
        progress.service_units.add(("enable", SCCACHE_UNIT))
        progress.sccache_enabled = True
    if not progress.supervisor_enabled:
        progress.service_operations.add("enable")
        progress.service_units.add(("enable", SUPERVISOR_UNIT))
        progress.supervisor_enabled = True
    if not progress.supervisor_active:
        progress.service_operations.add("start")
        progress.service_units.add(("start", SUPERVISOR_UNIT))
        progress.supervisor_active = True
    _verification_phase(progress, request)


def _restart_phase(progress: _Progress, request: TransitionInput) -> None:
    """Apply the restart rule for a pending obligation."""
    progress.service_operations.update({"daemon-reload", "restart"})
    progress.service_units.add(("restart", SUPERVISOR_UNIT))
    progress.restart_attempts = 1
    progress.marker_at_restart.append(progress.intent)
    progress.legacy_at_restart.append((
        progress.legacy_environment,
        progress.legacy_source,
    ))
    if request.restart_fault:
        progress.run_failed = True
        progress.failing_task = TASK_RESTART
        return
    progress.intent = False
    progress.restart_succeeded = True
    progress.supervisor_active = True


def _verification_phase(progress: _Progress, request: TransitionInput) -> None:
    """Apply the verification and retirement rules."""
    progress.verification_reached = True
    progress.status_attempts = 1
    if request.verification == "unhealthy":
        progress.run_failed = True
        progress.failing_task = TASK_VERIFY_HEALTHY
        return
    progress.retirement_attempted = True
    progress.legacy_environment = False
    progress.legacy_source = False


def _next_state(progress: _Progress) -> TransitionState:
    """Build the state after a transition, failed or not.

    Returns
    -------
    TransitionState
        The modelled state after this run.
    """
    return TransitionState(
        installed_revision=progress.installed_revision,
        links_valid=progress.links_valid,
        rendered_slots=progress.rendered_slots,
        restart_pending=progress.intent,
        legacy_environment=progress.legacy_environment,
        legacy_source=progress.legacy_source,
        install_calls=progress.install_calls,
        built=progress.built,
        sccache_enabled=progress.sccache_enabled,
        supervisor_enabled=progress.supervisor_enabled,
        supervisor_active=progress.supervisor_active,
    )


def _observation(progress: _Progress) -> TransitionObservation:
    """Build the observation for a completed transition.

    Returns
    -------
    TransitionObservation
        What the production run must demonstrate.
    """
    return TransitionObservation(
        run_failed=progress.run_failed,
        failing_task=progress.failing_task,
        intent_after=progress.intent,
        legacy_environment_after=progress.legacy_environment,
        legacy_source_after=progress.legacy_source,
        installed_revision_after=progress.installed_revision,
        links_valid_after=progress.links_valid,
        rendered_slots_after=progress.rendered_slots,
        install_calls=len(progress.marker_at_install),
        restart_attempts=progress.restart_attempts,
        restart_succeeded=progress.restart_succeeded,
        status_attempts=progress.status_attempts,
        verification_reached=progress.verification_reached,
        retirement_attempted=progress.retirement_attempted,
        probes=BoundaryProbes(
            marker_at_install=tuple(progress.marker_at_install),
            marker_at_config_write=progress.marker_at_config_write,
            marker_at_restart=tuple(progress.marker_at_restart),
            legacy_at_restart=tuple(progress.legacy_at_restart),
        ),
        service_operations=frozenset(progress.service_operations),
        service_units=frozenset(progress.service_units),
    )
