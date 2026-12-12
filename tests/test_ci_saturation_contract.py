"""Contract tests for the Molecule lane's saturation measurement.

The lane explicitly uses four workers rather than the scheduler's CPU-scaled
default. These contracts preserve that policy and the resource measurement
needed to assess its effects, without treating the policy as a benchmark result.

See docs/developers-guide.md, "Continuous integration".
"""

from __future__ import annotations

import typing as typ

import pytest
from ci_workflow_jobs import JobRecord, StepRecord, job_by_coordinate
from ci_workflow_reader import repository_documents, triggers

MOLECULE_COORDINATE: typ.Final = ("molecule.yml", "rocky10-podman")
MOLECULE_GATE_STEP: typ.Final = "Run Molecule scenarios"

# The saturation measurement. The sampler brackets the scenarios because the
# figure that decides the worker bound is the processor share while they run,
# and a reading taken either side of them shows only the end state.
SAMPLER_START_STEP: typ.Final = "Start the resource sampler"
SAMPLER_STOP_STEP: typ.Final = "Stop the resource sampler"
SAMPLER_COMMANDS: typ.Final = {
    SAMPLER_START_STEP: "python3 scripts/ci_resource_sampler.py start",
    SAMPLER_STOP_STEP: "python3 scripts/ci_resource_sampler.py stop",
}
SAMPLER_ENVIRONMENT: typ.Final = (
    "CI_SAMPLER_SAMPLES",
    "CI_SAMPLER_PID_FILE",
    "CI_SAMPLER_INTERVAL",
)
# The worker bound CI uses by policy. The literal is what
# every event other than a sizing dispatch resolves to.
MOLECULE_JOBS_EXPRESSION: typ.Final = "${{ inputs.molecule_jobs || '4' }}"
MOLECULE_JOBS_INPUT: typ.Final = "molecule_jobs"


def _case_id(value: object) -> str:
    """Render one parametrized case identifier."""
    if isinstance(value, tuple):
        return "-".join(str(item) for item in value)
    return str(value)


def _step_named(job: JobRecord, name: str) -> StepRecord:
    """Return the one step with this name, refusing a decoy or an absence."""
    matches = [step for step in job.steps if step.name == name]
    assert len(matches) == 1, (
        f"{job.workflow}:{job.job_id} must declare exactly one {name!r} step, "
        f"found {len(matches)}"
    )
    return matches[0]


@pytest.mark.parametrize(
    ("step_name", "command"), sorted(SAMPLER_COMMANDS.items()), ids=_case_id
)
def test_the_sampler_brackets_the_scenarios(step_name: str, command: str) -> None:
    """The sampler starts before the gate and stops after it.

    Each step's whole run value is the command, so a sampler wrapped in a
    guard, or one whose invocation grew a second command, is not mistaken for
    a working measurement.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    step = _step_named(job, step_name)
    assert (step.run or "").strip() == command, (
        f"{step_name!r} must run {command!r}, got {(step.run or '').strip()!r}"
    )
    gate_index = _step_named(job, MOLECULE_GATE_STEP).index
    if step_name == SAMPLER_START_STEP:
        assert step.index < gate_index, "the sampler must start before the gate"
        assert not step.has_condition, "the sampler start must be unconditional"
    else:
        assert step.index > gate_index, "the sampler must stop after the gate"
        assert step.condition == "always()", (
            "the sampler must stop even when the scenarios failed, or a failed "
            f"run leaves no measurement; got {step.condition!r}"
        )


@pytest.mark.parametrize("variable", SAMPLER_ENVIRONMENT, ids=_case_id)
def test_the_sampler_is_configured_at_job_level(variable: str) -> None:
    """Both sampler steps read one configuration declared once.

    The samples file sits inside the uploaded log directory, so the
    measurement travels with the logs it explains.
    """
    jobs = typ.cast(
        "dict[str, dict[str, object]]", repository_documents()["molecule.yml"]["jobs"]
    )
    environment = typ.cast("dict[str, object]", jobs["rocky10-podman"]["env"])
    assert variable in environment, f"the Molecule job must declare {variable}"


def test_the_sampler_output_is_uploaded_with_the_logs() -> None:
    """The samples file is written inside the directory the artefact keeps.

    A measurement nobody can retrieve answers nothing.
    """
    jobs = typ.cast(
        "dict[str, dict[str, object]]", repository_documents()["molecule.yml"]["jobs"]
    )
    job = jobs["rocky10-podman"]
    environment = typ.cast("dict[str, str]", job["env"])
    upload = _step_named(
        job_by_coordinate(*MOLECULE_COORDINATE, repository_documents()),
        "Upload Molecule scenario logs",
    )
    artefact_path = upload.with_values.get("path")
    assert isinstance(artefact_path, str), "the upload must declare a path"
    assert environment["CI_SAMPLER_SAMPLES"].startswith(artefact_path), (
        "the samples file must sit inside the uploaded log directory; "
        f"{environment['CI_SAMPLER_SAMPLES']!r} is not under {artefact_path!r}"
    )


def test_the_worker_bound_is_pinned_and_overridable_only_by_dispatch() -> None:
    """CI names its own worker bound, and only a dispatch may change it.

    The scheduler's own formula yields two workers on every runner shape in
    use. CI explicitly uses four, and a sizing dispatch is the only way to run
    the lane with another bound.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    gate = _step_named(job, MOLECULE_GATE_STEP)
    jobs = typ.cast(
        "dict[str, dict[str, object]]", repository_documents()["molecule.yml"]["jobs"]
    )
    step_environment = typ.cast(
        "dict[str, str]",
        typ.cast("list[dict[str, object]]", jobs["rocky10-podman"]["steps"])[
            gate.index
        ]["env"],
    )
    assert step_environment.get("MOLECULE_JOBS") == MOLECULE_JOBS_EXPRESSION, (
        f"the gate must set MOLECULE_JOBS to {MOLECULE_JOBS_EXPRESSION!r}, got "
        f"{step_environment.get('MOLECULE_JOBS')!r}"
    )


def test_the_sizing_dispatch_exists_without_filtering_the_gate() -> None:
    """The dispatch trigger is present and the gating triggers stay unfiltered.

    A `branches` or `paths` filter on the pull-request trigger would be worse
    than a removed one for being selective, so the dispatch must not arrive at
    the cost of the gate.
    """
    declared = triggers(repository_documents()["molecule.yml"])
    dispatch = declared.get("workflow_dispatch")
    assert isinstance(dispatch, dict), "the sizing dispatch trigger must exist"
    inputs = typ.cast("dict[str, object]", dispatch["inputs"])
    assert MOLECULE_JOBS_INPUT in inputs, (
        f"the dispatch must accept a {MOLECULE_JOBS_INPUT} input"
    )
    assert declared["pull_request"] is None, (
        "the pull-request trigger must stay unfiltered"
    )
