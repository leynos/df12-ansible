"""Job and step records parsed from this repository's CI workflows.

A record keeps the distinctions a contract depends on. A condition is recorded
as key presence rather than as a value, because a reader that coerced ``if`` to
text would report the YAML boolean ``false`` as an empty string and call the
step unconditional. A step's ``run`` body is kept whole, because whole-value
equality is the only reading a wrapped command cannot satisfy.

Parsing primitives live in :mod:`ci_workflow_reader`, where a job runs is read
in :mod:`ci_workflow_placement`, and the judgements made about these records
live in :mod:`ci_workflow_judgements`. Nothing here touches the
filesystem or the YAML parser: every function takes parsed documents, which a
caller obtains from :func:`ci_workflow_reader.repository_documents` or builds
itself. A query that loaded the repository when its argument was omitted would
put a second, invisible route through the boundary the reader owns.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from ci_workflow_placement import RunnerPlacement, runner_placement
from ci_workflow_reader import (
    WorkflowShapeError,
    optional_text,
    sub_mapping,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

#: Shared reusable workflows whose runner is the callee's to choose. The one
#: listed only sleeps and posts a comment, on a GitHub-hosted runner it names
#: itself, so a caller carries no placement to judge. Any other reusable call
#: is still refused rather than guessed at.
CALLEE_PLACED_WORKFLOWS: typ.Final = (
    "leynos/shared-actions/.github/workflows/delayed-pr-comment.yml@",
)


def _is_callee_placed(job: cabc.Mapping[str, object]) -> bool:
    """Say whether *job* calls a shared workflow that owns its placement.

    Parameters
    ----------
    job
        The parsed job mapping.

    Returns
    -------
    bool
        ``True`` when its ``uses`` names a workflow in
        :data:`CALLEE_PLACED_WORKFLOWS`.
    """
    return str(job.get("uses", "")).startswith(CALLEE_PLACED_WORKFLOWS)


@dc.dataclass(frozen=True, slots=True)
class StepRecord:
    """One parsed workflow step.

    Attributes
    ----------
    index
        The step's position within its job, counted from zero. Contracts use
        it to assert ordering, such as a cache restore preceding its save.
    name
        The step's ``name``, or ``None`` when it declares none.
    identifier
        The step's ``id``, or ``None``. A cache save's guard refers to its
        restore step by this identifier.
    uses
        The step's ``uses`` coordinate and ref, or ``None`` for a ``run`` step.
    run
        The step's whole ``run`` body, or ``None`` for a ``uses`` step. It is
        kept whole because whole-value equality is the only reading a wrapped
        command cannot satisfy.
    has_condition
        Whether the step declares an ``if`` key at all. Presence, not value: a
        reading that coerced ``if`` to text would report the YAML boolean
        ``false`` as an empty string and call the step unconditional.
    has_continue_on_error
        Whether the step declares ``continue-on-error``, which discards the
        step's verdict rather than skipping it.
    condition
        The declared condition rendered as text, or ``None`` when absent. Used
        where a contract pins a legitimate condition verbatim.
    with_values
        The step's ``with`` mapping, empty when it declares none.
    env_values
        The step's ``env`` mapping, empty when it declares none. A step's
        environment reaches that step alone, so a contract that pins a variable
        an earlier step's command reads has to look here rather than at the
        job's environment.
    """

    index: int
    name: str | None
    identifier: str | None
    uses: str | None
    run: str | None
    has_condition: bool
    has_continue_on_error: bool
    condition: str | None
    with_values: cabc.Mapping[str, object]
    env_values: cabc.Mapping[str, object]


@dc.dataclass(frozen=True, slots=True)
class JobRecord:
    """One parsed workflow job, with its runner placement and steps.

    Attributes
    ----------
    workflow
        The workflow file name the job is declared in.
    job_id
        The job's identifier within that workflow.
    placement
        Where the job runs, parsed from ``runs-on``: the guard, when the
        placement is conditional, and the labels it chooses between.
    timeout_minutes
        The declared ceiling, left as the parsed value rather than narrowed,
        so a contract can tell an absent ceiling from a non-integer one.
    has_condition
        Whether the job declares an ``if`` key at all. A condition on the job
        disables every gate inside it while leaving each command untouched.
    has_continue_on_error
        Whether the job declares ``continue-on-error``.
    steps
        The job's steps, in declaration order.
    """

    workflow: str
    job_id: str
    placement: RunnerPlacement
    timeout_minutes: object
    has_condition: bool
    has_continue_on_error: bool
    steps: tuple[StepRecord, ...]

    @property
    def coordinate(self) -> tuple[str, str]:
        """The ``(workflow file, job id)`` pair naming this job."""
        return (self.workflow, self.job_id)

    @property
    def runner_labels(self) -> tuple[str, ...]:
        """Every label this job can run on.

        Returns
        -------
        tuple[str, ...]
            The placement's labels. Contracts that judge a label set, such as
            the ceiling and foreign-family rules, read this and so treat a
            conditional placement as the set of runners it can reach.
        """
        return self.placement.labels


def _step_record(
    index: int, step: cabc.Mapping[str, object], coordinate: str
) -> StepRecord:
    """Build one step record.

    Parameters
    ----------
    index
        The step's position within its job.
    step
        The parsed step mapping.
    coordinate
        ``workflow:job`` text used in any error raised.

    Returns
    -------
    StepRecord
        The parsed step.
    """
    condition = step.get("if")
    return StepRecord(
        index=index,
        name=optional_text(step.get("name"), coordinate),
        identifier=optional_text(step.get("id"), coordinate),
        uses=optional_text(step.get("uses"), coordinate),
        run=optional_text(step.get("run"), coordinate),
        has_condition="if" in step,
        has_continue_on_error="continue-on-error" in step,
        condition=None if condition is None else str(condition),
        with_values=sub_mapping(step.get("with"), coordinate),
        env_values=sub_mapping(step.get("env"), coordinate),
    )


def _job_record(
    workflow_name: str, job_id: str, job: cabc.Mapping[str, object]
) -> JobRecord:
    """Build one job record.

    Parameters
    ----------
    workflow_name
        The workflow file the job belongs to.
    job_id
        The job's identifier within that workflow.
    job
        The parsed job mapping.

    Returns
    -------
    JobRecord
        The parsed job.

    Raises
    ------
    WorkflowShapeError
        When the job calls a reusable workflow, whose runner placement lives in
        the called workflow, or when it declares no step list.
    """
    coordinate = f"{workflow_name}:{job_id}"
    if "uses" in job:
        message = f"{coordinate}: a reusable-workflow call is not modelled here"
        raise WorkflowShapeError(message)
    steps = job.get("steps")
    if not isinstance(steps, list):
        message = f"{coordinate}: job must declare steps"
        raise WorkflowShapeError(message)
    return JobRecord(
        workflow=workflow_name,
        job_id=job_id,
        placement=runner_placement(job, coordinate),
        timeout_minutes=job.get("timeout-minutes"),
        has_condition="if" in job,
        has_continue_on_error="continue-on-error" in job,
        steps=tuple(
            _step_record(index, sub_mapping(step, coordinate), coordinate)
            for index, step in enumerate(typ.cast("list[object]", steps))
        ),
    )


def job_records(
    documents: cabc.Mapping[str, cabc.Mapping[str, object]],
) -> tuple[JobRecord, ...]:
    """Parse every job in a set of workflow documents.

    Parameters
    ----------
    documents
        Parsed workflows keyed by file name. Required: this function reads
        nothing of its own, so a contract passes
        :func:`ci_workflow_reader.repository_documents` and a unit test passes
        the shape it wants to drive.

    Returns
    -------
    tuple[JobRecord, ...]
        Every job, in file order and then declaration order.

    Jobs that call a workflow in :data:`CALLEE_PLACED_WORKFLOWS` are left out:
    the callee owns their runner, so there is no placement to record.

    Raises
    ------
    WorkflowShapeError
        When a workflow declares no job mapping.
    """
    records: list[JobRecord] = []
    for name, workflow in documents.items():
        jobs = workflow.get("jobs")
        if not isinstance(jobs, dict):
            message = f"{name} must declare jobs"
            raise WorkflowShapeError(message)
        records.extend(
            _job_record(name, str(job_id), sub_mapping(job, f"{name}:{job_id}"))
            for job_id, job in typ.cast("dict[str, object]", jobs).items()
            if not _is_callee_placed(sub_mapping(job, f"{name}:{job_id}"))
        )
    return tuple(records)


def job_by_coordinate(
    workflow: str,
    job_id: str,
    documents: cabc.Mapping[str, cabc.Mapping[str, object]],
) -> JobRecord:
    """Select one job by its workflow file and identifier.

    Parameters
    ----------
    workflow
        The workflow file name.
    job_id
        The job identifier within that workflow.
    documents
        Parsed workflows to search. Required, for the reason given on
        :func:`job_records`.

    Returns
    -------
    JobRecord
        The matching job.

    Raises
    ------
    WorkflowShapeError
        When the coordinate does not name exactly one job.
    """
    matches = [
        record
        for record in job_records(documents)
        if record.coordinate == (workflow, job_id)
    ]
    if len(matches) != 1:
        message = f"expected exactly one {workflow}:{job_id} job, found {len(matches)}"
        raise WorkflowShapeError(message)
    return matches[0]
