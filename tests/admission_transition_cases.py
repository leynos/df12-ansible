"""Named explicit and mutant cases for the admission transition suite.

The cases are data plus small anchored transforms. Keeping them apart from the
pytest module lets the suite stay a thin driver and lets the default-gate
wiring contract name the required nodes without importing Ansible.
"""

from __future__ import annotations

import dataclasses
import typing as typ

import pytest
from admission_transition_mismatch import MismatchKind
from admission_transition_model import (
    TASK_INSTALL,
    TASK_RESTART,
    TASK_VERIFY_HEALTHY,
    TransitionInput,
)
from admission_transition_oracle_events import (
    event_indexes,
    failed_task_names,
    succeeded_task_names,
)
from admission_transition_state import event_argv
from admission_transition_types import Mutation, require

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from admission_transition_harness import TransitionSnapshot

REVISION_A = "a" * 40
REVISION_B = "b" * 40

EXPLICIT_CASES = (
    pytest.param(
        (
            TransitionInput(REVISION_A, 2, activate=True, restart_fault=True),
            TransitionInput(REVISION_A, 2, activate=True),
        ),
        id="restart-failure-retry",
    ),
    pytest.param(
        (
            TransitionInput(
                REVISION_A, 2, activate=True, install_fault="after_receipt"
            ),
            TransitionInput(REVISION_A, 2, activate=True),
            TransitionInput(REVISION_A, 2, activate=True),
        ),
        id="interrupted-install-retry",
    ),
    pytest.param(
        (
            TransitionInput(REVISION_A, 2, activate=False),
            TransitionInput(REVISION_A, 3, activate=False),
            TransitionInput(REVISION_A, 3, activate=True),
        ),
        id="deferred-unit-change",
    ),
    pytest.param(
        (
            TransitionInput(REVISION_A, 2, activate=False),
            TransitionInput(REVISION_A, 2, activate=True, verification="unhealthy"),
            TransitionInput(REVISION_A, 2, activate=True),
        ),
        id="failed-verification-retry",
    ),
)


@dataclasses.dataclass(frozen=True, slots=True)
class MutantCase:
    """One anchored production mutation and the mismatch it must cause.

    Parameters
    ----------
    name
        Readable case name used as the pytest id.
    mutation
        Anchored copied-file change.
    transitions
        Requested runs, in order.
    expected
        Mismatch kind the oracle must raise.
    evidence
        Assertion that the intended task or fault actually ran.
    """

    name: str
    mutation: Mutation
    transitions: tuple[TransitionInput, ...]
    expected: MismatchKind
    evidence: cabc.Callable[[list[TransitionSnapshot]], None]


def _require_anchor(text: str, anchor: str) -> None:
    """Fail when a production anchor has drifted.

    Raises
    ------
    ValueError
        If the anchor is missing.
    """
    if anchor not in text:
        message = f"missing production anchor: {anchor!r}"
        raise ValueError(message)


def _move_to_end(text: str, anchor: str) -> str:
    """Move the anchored task to the end of the file.

    Returns
    -------
    str
        Changed file contents.
    """
    _require_anchor(text, anchor)
    return text.replace(anchor, "", 1).rstrip("\n") + "\n\n" + anchor


def _late_install_intent(text: str) -> str:
    """Move the install's restart-marker record after the package write.

    Returns
    -------
    str
        Changed file contents.
    """
    return _move_to_end(
        text,
        "- name: Record that the supervisor must be restarted\n"
        "  ansible.builtin.include_tasks: restart_pending.yml\n"
        "  when: not admission_install_is_current\n",
    )


def _early_marker_clear(text: str) -> str:
    """Move the handler's marker clear before the restart.

    Returns
    -------
    str
        Changed file contents.

    Raises
    ------
    ValueError
        If the handlers are not in the expected order.
    """
    restart = "- name: Restart the supervisor gracefully"
    clear = "- name: Clear the pending-restart marker"
    _require_anchor(text, restart)
    _require_anchor(text, clear)
    restart_index = text.index(restart)
    clear_index = text.index(clear)
    if clear_index < restart_index:
        message = "the clear handler already precedes the restart handler"
        raise ValueError(message)
    return (
        text[:restart_index]
        + text[clear_index:].rstrip("\n")
        + "\n\n"
        + text[restart_index:clear_index].strip("\n")
        + "\n"
    )


def _late_config_intent(text: str) -> str:
    """Move the unit render's restart-marker record after the config write.

    Returns
    -------
    str
        Changed file contents.
    """
    anchor = (
        "- name: Record that the supervisor must be restarted\n"
        "  ansible.builtin.include_tasks: restart_pending.yml\n"
        "  when: >-\n"
        "    admission_supervisor_config_dry_run.changed\n"
        "    or admission_units_dry_run.changed\n"
        "    or admission_sccache_unit_dry_run.changed\n"
    )
    insertion = "- name: Install the admission slice and supervisor units\n"
    _require_anchor(text, anchor)
    _require_anchor(text, insertion)
    return text.replace(anchor, "", 1).replace(insertion, anchor + insertion, 1)


def _retire_before_verify(text: str) -> str:
    """Move activation's verification after its retirement.

    Returns
    -------
    str
        Changed file contents.
    """
    return _move_to_end(
        text,
        "- name: Verify the supervisor\n"
        "  ansible.builtin.include_tasks: verify.yml\n"
        "  when: not ansible_check_mode\n",
    )


def _suppressed_adoption_notify(text: str) -> str:
    """Remove the adoption notify that queues a pending restart.

    Returns
    -------
    str
        Changed file contents.
    """
    anchor = (
        "- name: Check whether a supervisor restart is still pending\n"
        "  ansible.builtin.include_tasks: supervisor_adoption.yml\n"
        "  vars:\n"
        "    admission_adoption_mode: notify\n"
    )
    _require_anchor(text, anchor)
    return text.replace(anchor, "", 1)


def _install_events(snapshot: TransitionSnapshot) -> list[dict[str, object]]:
    """Return a snapshot's install events.

    Returns
    -------
    list[dict[str, object]]
        Install events in order.
    """
    return [event for event in snapshot.uv_events if event.get("kind") == "install"]


def _late_install_evidence(snapshots: list[TransitionSnapshot]) -> None:
    """Require the install to occur without intent and then fail."""
    installs = _install_events(snapshots[0])
    require(
        condition=bool(installs),
        message="the mutant must still run the package install",
    )
    require(
        condition=installs[0]["marker_before"] is False,
        message="the moved marker record must leave intent absent at the mutation",
    )
    require(
        condition=TASK_INSTALL in failed_task_names(snapshots[0]),
        message="the torn install must fail at the install task",
    )


def _early_clear_evidence(snapshots: list[TransitionSnapshot]) -> None:
    """Require the clear handler to run before the failed restart."""
    require(
        condition="Clear the pending-restart marker"
        in succeeded_task_names(snapshots[1]),
        message="the moved clear handler must run",
    )
    require(
        condition=TASK_RESTART in failed_task_names(snapshots[1]),
        message="the restart fault must fail the restart handler",
    )


def _retire_before_verify_evidence(snapshots: list[TransitionSnapshot]) -> None:
    """Require retirement to precede the failed verification."""
    snapshot = snapshots[0]
    require(
        condition="Remove the retired vendored-package paths"
        in succeeded_task_names(snapshot),
        message="the moved retirement task must run",
    )
    require(
        condition=TASK_VERIFY_HEALTHY in failed_task_names(snapshot),
        message="unhealthy verification must fail the health assertion",
    )
    require(
        condition=not snapshot.host.legacy_environment,
        message="the moved retirement must remove the legacy environment",
    )


def _late_config_evidence(snapshots: list[TransitionSnapshot]) -> None:
    """Require the config write to happen while the marker is absent."""
    snapshot = snapshots[1]
    require(
        condition="Write the supervisor configuration"
        in succeeded_task_names(snapshot, changed_only=True),
        message="the control must replace the configuration",
    )
    require(
        condition=snapshot.config_write_marker is False,
        message="the control must observe the marker absent at the write",
    )


def _retire_before_healthy_evidence(snapshots: list[TransitionSnapshot]) -> None:
    """Require retirement to precede a successful health verification."""
    snapshot = snapshots[0]
    ok_names = succeeded_task_names(snapshot)
    require(
        condition=TASK_VERIFY_HEALTHY in ok_names,
        message="healthy verification must succeed in the control",
    )
    require(
        condition="Remove the retired vendored-package paths" in ok_names,
        message="the moved retirement task must run",
    )
    retire = event_indexes(
        snapshot, "runner_on_ok", "Remove the retired vendored-package paths"
    )
    verify = event_indexes(snapshot, "runner_on_ok", TASK_VERIFY_HEALTHY)
    require(
        condition=bool(retire and verify and min(retire) < min(verify)),
        message="the control must retire before the health success",
    )


def _suppressed_notify_evidence(snapshots: list[TransitionSnapshot]) -> None:
    """Require no restart and the adoption requirement to fail."""
    snapshot = snapshots[1]
    require(
        condition=not [
            event
            for event in snapshot.systemctl_events
            if "restart" in event_argv(event)
        ],
        message="the suppressed adoption notify must perform no restart",
    )
    require(
        condition="Require a supervisor that was restarted onto the installed package"
        in failed_task_names(snapshot),
        message="the adoption requirement must reject the retained marker",
    )


MUTANTS = (
    MutantCase(
        name="late-install-intent",
        mutation=Mutation(("tasks/install.yml",), _late_install_intent),
        transitions=(
            TransitionInput(
                REVISION_A, 2, activate=True, install_fault="after_receipt"
            ),
        ),
        expected=MismatchKind.INTENT_MISSING_AT_MUTATION,
        evidence=_late_install_evidence,
    ),
    MutantCase(
        name="early-marker-clear",
        mutation=Mutation(("handlers/main.yml",), _early_marker_clear),
        transitions=(
            TransitionInput(REVISION_A, 2, activate=False),
            TransitionInput(REVISION_A, 2, activate=True, restart_fault=True),
        ),
        expected=MismatchKind.INTENT_CLEARED_EARLY,
        evidence=_early_clear_evidence,
    ),
    MutantCase(
        name="late-config-intent",
        mutation=Mutation(("tasks/units.yml",), _late_config_intent),
        transitions=(
            TransitionInput(REVISION_A, 2, activate=True),
            TransitionInput(REVISION_A, 3, activate=True),
        ),
        expected=MismatchKind.INTENT_MISSING_AT_MUTATION,
        evidence=_late_config_evidence,
    ),
    MutantCase(
        name="retire-before-verify",
        mutation=Mutation(("tasks/activate.yml",), _retire_before_verify),
        transitions=(
            TransitionInput(REVISION_A, 2, activate=True, verification="unhealthy"),
        ),
        expected=MismatchKind.PREMATURE_RETIREMENT,
        evidence=_retire_before_verify_evidence,
    ),
    MutantCase(
        name="retire-before-healthy-verify",
        mutation=Mutation(("tasks/activate.yml",), _retire_before_verify),
        transitions=(TransitionInput(REVISION_A, 2, activate=True),),
        expected=MismatchKind.PREMATURE_RETIREMENT,
        evidence=_retire_before_healthy_evidence,
    ),
    MutantCase(
        name="suppressed-adoption-notify",
        mutation=Mutation(("tasks/activate.yml",), _suppressed_adoption_notify),
        transitions=(
            TransitionInput(REVISION_A, 2, activate=False),
            TransitionInput(REVISION_A, 2, activate=True),
        ),
        expected=MismatchKind.MISSING_RESTART,
        evidence=_suppressed_notify_evidence,
    ),
)
