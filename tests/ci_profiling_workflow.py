"""The scenario lane's structure, as the profiling contracts read it.

The evidence for issue #287 comes from one workflow,
``.github/workflows/molecule.yml``, and its ``rocky10-podman`` lane. Several of
that lane's properties have to be asserted from different directions -- the
step that publishes the evidence, the gate it must not become, the runner and
trigger policy the baseline depends on -- and each would otherwise navigate the
same parsed workflow by hand. A workflow reshaped once would then have to be
re-navigated wherever a contract happened to look, in readings that could
disagree.

The names the tests refer to live here so that one edit moves them everywhere.
They are constants rather than parameters because they describe one workflow:
a second lane's profiling step is a different lane, not a variation of this
one, and would declare its own.

Nothing here judges what it finds. A contract module that imported a judging
helper would report its failure at the helper's line rather than at the
contract's, and the reader would be sent to the wrong file. Every function
returns what it found and lets the caller say what that means, with two
exceptions. The lookups every assertion in a contract depends on refuse a
shape this module does not model instead of returning ``None``, because a
``None`` reaching an assertion fails for a reason that names the wrong defect.
See :func:`reporting_step` and :func:`upload_index`.

This module reads the workflow. What the profiling scripts themselves read is a
different file and a different question, and lives in
:mod:`ci_profiling_sources`.
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import yaml
from ci_workflow_jobs import job_by_coordinate
from ci_workflow_reader import WorkflowShapeError, repository_documents

if typ.TYPE_CHECKING:
    from ci_workflow_jobs import JobRecord, StepRecord

__all__ = [
    "FINGERPRINT_TARGET",
    "FORBIDDEN_TRIGGER",
    "GATE_COMMAND",
    "INSTANCE_SUFFIX_VARIABLE",
    "LOG_DIRECTORY_VARIABLE",
    "MOLECULE_COORDINATE",
    "PROFILE_TARGET",
    "REPORTING_COMMANDS",
    "REPORTING_STEP_NAME",
    "REQUIRED_CONDITION",
    "RUNNER_PLACEMENT",
    "SETUP_COMMANDS",
    "UPLOAD_COORDINATE",
    "WORKER_BOUND_VARIABLE",
    "declared_environment",
    "declared_scenario_images",
    "lane_job",
    "raw_gate_step",
    "raw_step_named",
    "raw_steps",
    "reporting_step",
    "reporting_step_environment",
    "upload_index",
    "upload_path",
    "worker_bound",
]

MOLECULE_COORDINATE: typ.Final = ("molecule.yml", "rocky10-podman")
# The step that publishes the run's evidence and the two Make targets it
# invokes. Both are reporting commands: neither runs a scenario, and neither
# may decide the step's verdict by standing in for the gate.
REPORTING_STEP_NAME: typ.Final = "Summarize Molecule profiling"
PROFILE_TARGET: typ.Final = "make molecule-profile"
FINGERPRINT_TARGET: typ.Final = "make molecule-fingerprint"
REPORTING_COMMANDS: typ.Final = (PROFILE_TARGET, FINGERPRINT_TARGET)
# The gate, whose invocation the reporting step must never contain. A substring
# reading is the safe direction for a prohibition: a step that wrapped the gate
# in a condition would leave the text there to be found.
GATE_COMMAND: typ.Final = "make test-podman"
# The lane's preflight, which resolves the locked toolchain before the gate so
# a drifted lock fails in seconds. The gate reaches the same target
# transitively; tests/test_ci_gate_step_contract.py reviews it as a gate-lane
# command, and this lane is the only one allowed to run it.
SETUP_COMMANDS: typ.Final = ("make molecule-dependencies",)
# The action that collects the log directory. Anything the reporting step
# writes into that directory has to be written before this step runs.
UPLOAD_COORDINATE: typ.Final = "actions/upload-artifact"
# The trigger a measurement lane must not acquire. A schedule spends runner
# minutes on measurement that no change requested, which the issue forbids;
# the evidence comes from the ordinary required runs.
FORBIDDEN_TRIGGER: typ.Final = "schedule"
# The condition the reporting step must collapse to. Anything else -- a
# reference to an earlier step's outcome, say -- could skip the step on exactly
# the runs whose evidence matters.
REQUIRED_CONDITION: typ.Final = "always()"
# The runner placement the lane keeps. A larger runner would change the very
# cost a baseline records, and the public lane takes the GitHub-hosted label.
RUNNER_PLACEMENT: typ.Final = "ubuntu-latest"
# The variable that carries the worker bound into the gate. Every step that
# sets it must agree with the gate, or the fingerprint describes a run other
# than the one that happened. The gate's own value is pinned by
# tests/test_ci_saturation_contract.py, which owns the CI worker policy.
WORKER_BOUND_VARIABLE: typ.Final = "MOLECULE_JOBS"
# The directory the reporting step writes into and the upload collects. The
# two must name one directory: the summary resolves its inputs from this
# variable, so a step reading a different value reports on logs nobody kept.
LOG_DIRECTORY_VARIABLE: typ.Final = "MOLECULE_LOG_DIRECTORY"
# The variable the gate carries its run identity in, which is also the last
# component of the directory it writes to.
INSTANCE_SUFFIX_VARIABLE: typ.Final = "MOLECULE_INSTANCE_SUFFIX"


def lane_job() -> JobRecord:
    """Return the scenario lane's parsed job.

    Returns
    -------
    JobRecord
        The ``rocky10-podman`` job of ``molecule.yml``.
    """
    return job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())


def raw_steps() -> list[dict[str, object]]:
    """Return the scenario lane's steps as parsed, before narrowing.

    Contracts that need a field the parsed
    :class:`~ci_workflow_jobs.StepRecord` does not carry -- the environment a
    step declares, say -- read the raw step rather than a narrowed record.

    Returns
    -------
    list[dict[str, object]]
        The lane's steps as the YAML parser produced them, in declaration
        order.
    """
    workflow = repository_documents()[MOLECULE_COORDINATE[0]]
    jobs = typ.cast("dict[str, dict[str, object]]", workflow["jobs"])
    return typ.cast("list[dict[str, object]]", jobs[MOLECULE_COORDINATE[1]]["steps"])


def reporting_step_environment() -> dict[str, object]:
    """Return the environment the reporting step is actually run with.

    The step's own ``env`` wins over the job's for any variable both declare,
    which is what a step-level override is for. The fingerprint these two
    commands publish is read under the merged mapping, so that -- and not
    either mapping alone -- is what a contract about the fingerprint's facts
    has to compare against.

    Returns
    -------
    dict[str, object]
        The job-level environment with the reporting step's own entries
        layered over it.

    Raises
    ------
    WorkflowShapeError
        When the lane declares no reporting step, since there is then no
        environment to read.
    """
    step = raw_step_named(REPORTING_STEP_NAME)
    if step is None:
        message = (
            f"{MOLECULE_COORDINATE[0]}: no {REPORTING_STEP_NAME!r} step to read "
            "an environment from"
        )
        raise WorkflowShapeError(message)
    return _declared_job_environment() | declared_environment(step)


def _declared_job_environment() -> dict[str, object]:
    """Return the lane's job-level ``env``, or an empty mapping.

    Returns
    -------
    dict[str, object]
        The environment every step in the lane inherits unless it sets the
        variable itself.
    """
    workflow = repository_documents()[MOLECULE_COORDINATE[0]]
    jobs = typ.cast("dict[str, dict[str, object]]", workflow["jobs"])
    environment = jobs[MOLECULE_COORDINATE[1]].get("env")
    if not isinstance(environment, dict):
        return {}
    return typ.cast("dict[str, object]", environment)


def declared_environment(step: dict[str, object]) -> dict[str, object]:
    """Return the environment a raw step declares, or an empty mapping.

    Parameters
    ----------
    step
        A step as :func:`raw_steps` returns it.

    Returns
    -------
    dict[str, object]
        The step's ``env`` mapping, or an empty mapping when it declares none.
    """
    environment = step.get("env")
    if not isinstance(environment, dict):
        return {}
    return typ.cast("dict[str, object]", environment)


def worker_bound(step: dict[str, object]) -> object:
    """Return the worker bound a raw step declares, or ``None``.

    Parameters
    ----------
    step
        A step as :func:`raw_steps` returns it.

    Returns
    -------
    object
        The step's ``MOLECULE_JOBS`` value, or ``None`` when the step declares
        no environment or no such variable.
    """
    return declared_environment(step).get(WORKER_BOUND_VARIABLE)


def raw_step_named(name: str) -> dict[str, object] | None:
    """Return the raw step with *name*, or ``None`` when the lane has none.

    Parameters
    ----------
    name
        The step's ``name`` as the workflow declares it.

    Returns
    -------
    dict[str, object] | None
        The first step declaring that name, or ``None``.
    """
    return next((step for step in raw_steps() if step.get("name") == name), None)


def raw_gate_step() -> dict[str, object] | None:
    """Return the raw step that runs the gate, or ``None``.

    Matched on the step's whole ``run`` value rather than on its name, because
    the property under test is that one step runs the gate, and the gate's
    name is not what makes it one.

    Returns
    -------
    dict[str, object] | None
        The step whose whole ``run`` value is :data:`GATE_COMMAND`, or ``None``
        when the lane declares none.
    """
    return next((step for step in raw_steps() if step.get("run") == GATE_COMMAND), None)


def reporting_step() -> StepRecord:
    """Return the step that publishes the run's timing evidence.

    A missing or doubled step is asserted here rather than left to the caller.
    Every other assertion the profiling contracts make is about this step, so
    returning ``None`` would fail them with an ``AttributeError`` naming
    whichever test happened to run first, instead of naming the workflow
    defect.

    Returns
    -------
    StepRecord
        The lane's single ``Summarize Molecule profiling`` step.

    Raises
    ------
    WorkflowShapeError
        When the lane declares no such step, or declares more than one.
    """
    matches = [step for step in lane_job().steps if step.name == REPORTING_STEP_NAME]
    if len(matches) != 1:
        message = (
            f"{MOLECULE_COORDINATE[0]}: expected exactly one "
            f"{REPORTING_STEP_NAME!r} step, found {len(matches)}"
        )
        raise WorkflowShapeError(message)
    return matches[0]


def _upload_step() -> dict[str, object] | None:
    """Return the raw step that collects the retained logs, or ``None``.

    Returns
    -------
    dict[str, object] | None
        The first step using :data:`UPLOAD_COORDINATE`, or ``None``.
    """
    return next(
        (
            step
            for step in raw_steps()
            if isinstance(step.get("uses"), str)
            and typ.cast("str", step["uses"]).startswith(f"{UPLOAD_COORDINATE}@")
        ),
        None,
    )


def upload_path() -> str | None:
    """Return the path the upload collects, which is authoritative.

    Read from the workflow rather than restated, so the directory the
    reporting step must read cannot drift from the one the run retains.

    Returns
    -------
    str | None
        The upload step's ``with.path``, or ``None`` when the step is absent
        or declares no path.
    """
    step = _upload_step()
    if step is None:
        return None
    options = step.get("with")
    if not isinstance(options, dict):
        return None
    path = typ.cast("dict[str, object]", options).get("path")
    return path if isinstance(path, str) else None


def upload_index() -> int:
    """Return the index of the step that uploads the retained logs.

    Matched by the action it uses rather than by its name, because the caller
    is checking where the upload sits among its neighbours and a renamed step
    must still be found. A missing or doubled upload is asserted rather than
    returned as ``None``: an ordering comparison against ``None`` would fail for
    a reason that names the wrong defect.

    Returns
    -------
    int
        The upload step's position within the lane, counted from zero.

    Raises
    ------
    WorkflowShapeError
        When the lane declares no upload step, or declares more than one.
    """
    matches = [
        step
        for step in lane_job().steps
        if step.uses is not None and step.uses.startswith(f"{UPLOAD_COORDINATE}@")
    ]
    if len(matches) != 1:
        message = (
            f"{MOLECULE_COORDINATE[0]}: expected exactly one step using "
            f"{UPLOAD_COORDINATE}, found {len(matches)}"
        )
        raise WorkflowShapeError(message)
    return matches[0].index


def declared_scenario_images() -> list[str]:
    """Return the image references the tracked scenarios declare, sorted.

    The expectation is parsed here rather than asked of the production image
    reader, so the producer and the assertion cannot change together.

    Returns
    -------
    list[str]
        The distinct ``platforms[].image`` values across ``molecule.yml`` files
        under ``ansible/``, skipping hidden directories such as uv's caches.
    """
    root = Path(__file__).resolve().parents[1] / "ansible"
    scenarios = (
        path
        for path in root.rglob("molecule.yml")
        if not any(part.startswith(".") for part in path.relative_to(root).parts)
    )
    return sorted({
        platform["image"]
        for path in scenarios
        for platform in yaml.safe_load(path.read_text(encoding="utf-8")).get(
            "platforms", []
        )
        if "image" in platform
    })
