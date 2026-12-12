"""Judgements the CI contracts make about parsed workflow steps.

Two readings appear throughout and are not interchangeable. A requirement that
a command *runs* judges the whole invocation, because a contract that merely
finds the command is satisfied by ``if false; then <command>; fi`` and by
``<command> || true``. A prohibition matches the command's text, because a
neutered command leaves its text in place to be found.

The records these operate on come from :mod:`ci_workflow_jobs`.
"""

from __future__ import annotations

import re
import typing as typ

from ci_workflow_reader import WorkflowShapeError

# A Make target name continues with any of these, so `make test` must not match
# inside `make test-podman`: the two are different targets, and the shorter name
# is a prefix of the longer one in every lane that runs both.
_TARGET_CONTINUES = r"[\w.-]"

if typ.TYPE_CHECKING:
    from ci_workflow_jobs import JobRecord, StepRecord


def runs_exactly(step: StepRecord, command: str) -> bool:
    """Report whether a step's whole ``run`` value is ``command``.

    Parameters
    ----------
    step
        The parsed step under examination.
    command
        The command the step must run and nothing else.

    Returns
    -------
    bool
        ``True`` when the step's entire ``run`` body, stripped of surrounding
        whitespace, is exactly ``command``.
    """
    if step.run is None:
        return False
    return step.run.strip() == command


def unconditional_gate_steps(job: JobRecord, command: str) -> tuple[StepRecord, ...]:
    """Select the steps that run ``command`` as an unconditional gate.

    A step qualifies only when its whole ``run`` value is the command and it
    carries neither ``if`` nor ``continue-on-error``. ``continue-on-error``
    belongs beside ``if`` here because it discards the verdict rather than
    skipping the run, which a green check rollup cannot show.

    Parameters
    ----------
    job
        The parsed job under examination.
    command
        The gate command.

    Returns
    -------
    tuple[StepRecord, ...]
        Every qualifying step, in declaration order.
    """
    return tuple(
        step
        for step in job.steps
        if runs_exactly(step, command)
        and not step.has_condition
        and not step.has_continue_on_error
    )


def _mentions(body: str, command: str) -> bool:
    """Report whether `body` names `command` as a whole command.

    Returns
    -------
    bool
        ``True`` when the command appears with a non-target character, or the
        edge of the body, on both sides of it.
    """
    pattern = rf"(?<!{_TARGET_CONTINUES}){re.escape(command)}(?!{_TARGET_CONTINUES})"
    return re.search(pattern, body) is not None


def mentions_command(job: JobRecord, command: str) -> tuple[StepRecord, ...]:
    """Select every step whose ``run`` body names ``command`` anywhere.

    The match is on text rather than on the whole line, so a step that wraps or
    disables the command is still found. It stops at the command's edge in both
    directions, so ``make test`` does not match ``make test-podman`` or
    ``make test-molecule-profiling``: those are different targets, and reading a
    prefix as a mention would let a lane running one of them appear to run --
    or to shadow -- the other.

    Parameters
    ----------
    job
        The parsed job under examination.
    command
        The command text to look for.

    Returns
    -------
    tuple[StepRecord, ...]
        Every step mentioning the command, in declaration order.
    """
    return tuple(
        step for step in job.steps if step.run and _mentions(step.run, command)
    )


def action_coordinate(uses: str) -> tuple[str, str]:
    """Split a ``uses`` value into its action coordinate and its ref.

    The split is on the last ``@`` so that the coordinate is matched whole. A
    contract asserting that a ``uses`` value merely starts with an action's name
    accepts a neighbouring action whose name begins the same way.

    Parameters
    ----------
    uses
        A step's ``uses`` value.

    Returns
    -------
    tuple[str, str]
        The action coordinate and the ref it is pinned to.

    Raises
    ------
    WorkflowShapeError
        When the value pins no ref.
    """
    if "@" not in uses:
        message = f"{uses!r} must pin a ref with '@'"
        raise WorkflowShapeError(message)
    coordinate, _, ref = uses.rpartition("@")
    return coordinate, ref


def collapse_condition(condition: str | None) -> str:
    """Collapse a condition's whitespace so a folded scalar compares equal.

    Parameters
    ----------
    condition
        A step or job condition, or ``None`` when none is declared.

    Returns
    -------
    str
        The condition with runs of whitespace reduced to single spaces, or an
        empty string when no condition is declared.
    """
    return " ".join((condition or "").split())
