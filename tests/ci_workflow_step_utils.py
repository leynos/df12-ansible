"""Shared lookups for reading a workflow step out of a parsed document.

Two shapes are needed by the CI contract tests. `ci_workflow_jobs` models the
fields a step is judged by — its name, its action, its ``run`` body, its
condition, the ``with`` inputs an action receives — and `step_named` reaches one
of those records by name. It does not model ``env``, which several contracts
also read (the lane's declared pins and the cache generations its summary
names), so `declared_step` returns the step's raw YAML instead. Both lookups
refuse a decoy or an absence rather than returning the first partial match, and
both take what they search as an argument, as `job_by_coordinate` does, so
neither reaches into the repository on its caller's behalf.

See docs/developers-guide.md, "Continuous integration".
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ci_workflow_jobs import JobRecord, StepRecord

__all__ = ["case_id", "declared_step", "step_named"]


def case_id(value: object) -> str:
    """Render one parametrized case identifier.

    Parameters
    ----------
    value
        One parametrized value, either a tuple of fields or a scalar.

    Returns
    -------
    str
        A tuple joined with dashes, or the value's own text.
    """
    if isinstance(value, tuple):
        return "-".join(str(item) for item in value)
    return str(value)


def step_named(job: JobRecord, name: str) -> StepRecord:
    """Return the one step with this name, refusing a decoy or an absence.

    Parameters
    ----------
    job
        The parsed job to search.
    name
        The step's declared ``name``.

    Returns
    -------
    StepRecord
        The single modelled step called *name*; the assertion names the job and
        the count when the job declares none or more than one.
    """
    matches = [step for step in job.steps if step.name == name]
    assert len(matches) == 1, (  # ruff: ignore[assert] - test helper assertion
        f"{job.workflow}:{job.job_id} must declare exactly one {name!r} step, "
        f"found {len(matches)}"
    )
    return matches[0]


def declared_step(
    name: str,
    coordinate: tuple[str, str],
    documents: cabc.Mapping[str, cabc.Mapping[str, object]],
) -> dict[str, typ.Any]:
    """Return one step's raw declaration, including the keys the model omits.

    Parameters
    ----------
    name
        The step's declared ``name``.
    coordinate
        The workflow file and job id to search, as ``job_by_coordinate`` takes
        them.
    documents
        Parsed workflows keyed by file name, usually
        ``ci_workflow_reader.repository_documents()``.

    Returns
    -------
    dict[str, Any]
        The step's YAML mapping.
    """
    workflow_name, job_id = coordinate
    workflow = typ.cast("dict[str, typ.Any]", documents[workflow_name])
    jobs = typ.cast("dict[str, typ.Any]", workflow["jobs"])
    job = typ.cast("dict[str, typ.Any]", jobs[job_id])
    steps = typ.cast("list[dict[str, typ.Any]]", job["steps"])
    matches = [step for step in steps if step.get("name") == name]
    assert len(matches) == 1, (  # ruff: ignore[assert] - test helper assertion
        f"{workflow_name}:{job_id} must declare exactly one {name!r} step, "
        f"found {len(matches)}"
    )
    return matches[0]
