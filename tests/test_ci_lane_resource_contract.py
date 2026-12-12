"""Contract tests for the resource readings and wall-clock stamps in the lane.

These are the measurements the Molecule lane publishes around its scenarios:
disk and memory before and after, the epoch stamps that bracket the gate, and
the observation step that renders both into the job summary. They are split
from `test_ci_lane_setup_contract.py`, which judges the steps the gate runs
through, because each module is a coherent subject rather than a line count.

See docs/developers-guide.md, "Continuous integration".
"""

from __future__ import annotations

import typing as typ

import pytest
from ci_workflow_jobs import job_by_coordinate
from ci_workflow_reader import repository_documents
from ci_workflow_step_utils import case_id, declared_step, step_named

MOLECULE_COORDINATE: typ.Final = ("molecule.yml", "rocky10-podman")
MOLECULE_GATE_STEP: typ.Final = "Run Molecule scenarios"

# Disk, not memory, is the constraint on this shape, and the failure mode when
# the volume fills is a silent death, so both readings bracket the scenarios.
RESOURCE_STEPS: typ.Final = (
    "Record resources before the scenarios",
    "Record resources after the scenarios",
)
RESOURCE_COMMANDS: typ.Final = ("df -h /", "free -m")

# The stamps that bracket the gate, each in a step of its own. Issue #286 asks
# for the full gate duration from an ordinary required run, which is a figure
# only the lane can produce; without the pair, "before and after" collapses to
# the job duration, which also carries the runner setup, the image pull and the
# artifact upload.
#
# The stamps are separate steps rather than lines in the resource steps, which
# is what makes the interval the gate's own. A start stamp written before the
# sampler starts, or a finish stamp written after the artifact upload, reports
# a delay in this lane's own reporting as though the gate had grown slower —
# and the artifact upload is the step most likely to stall. The gate step's
# `run` value has to stay `make test-podman` alone for the gate contracts, so
# neither stamp can live in its body; a step at each end is the tightest
# bracket available.
GATE_START_STEP: typ.Final = "Start the gate clock"
GATE_FINISH_STEP: typ.Final = "Stop the gate clock"
GATE_INTERVAL_STAMPS: typ.Final = {
    GATE_START_STEP: "GATE_STARTED",
    GATE_FINISH_STEP: "GATE_FINISHED",
}
# The steps that must sit outside the interval, because each is reporting or
# measuring rather than executing the gate. Ordering alone is not enough: a
# stamp in the wrong step still reads as a stamp, so the containment is
# asserted against these by name.
OUTSIDE_THE_GATE_INTERVAL: typ.Final = (
    "Start the resource sampler",
    "Stop the resource sampler",
    "Upload Molecule scenario logs",
    "Record resources before the scenarios",
    "Record resources after the scenarios",
)
# The step that publishes the interval and names the cache generation each
# restore landed on. `cache-hit` is true only for an exact key match, so a
# partial restore needs the matched key to be legible at all.
OBSERVATION_STEP: typ.Final = "Record cache observations"
OBSERVATION_OUTPUTS: typ.Final = (
    "steps.ansible-tools-cache.outputs.cache-matched-key",
    "steps.gate-uv-cache.outputs.cache-matched-key",
)
OBSERVATION_LABELS: typ.Final = (
    "- ansible tooling restore:",
    "- gate uv store restore:",
    "- gate uv store size:",
    "- locked toolchain setup:",
    "- test-podman gate:",
)


@pytest.mark.parametrize("step_name", RESOURCE_STEPS, ids=case_id)
def test_molecule_lane_records_resources_around_the_scenarios(
    step_name: str,
) -> None:
    """Disk and memory are read on both sides of the scenario run.

    When the volume fills, the job dies without a diagnostic, so the reading
    taken afterwards is the only evidence of what was left.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    step = step_named(job, step_name)
    lines = {line.strip() for line in (step.run or "").splitlines()}
    missing = [command for command in RESOURCE_COMMANDS if command not in lines]
    assert not missing, f"{step_name!r} must run each of {missing}"
    gate_index = step_named(job, MOLECULE_GATE_STEP).index
    if step_name.endswith("before the scenarios"):
        assert step.index < gate_index, "the first reading must precede the gate"
    else:
        assert step.index > gate_index, "the second reading must follow the gate"


def test_the_post_scenario_reading_survives_a_failed_gate() -> None:
    """The reading taken after the scenarios runs even when they fail.

    A reading that only happens on success cannot explain the run that needed
    explaining.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    step = step_named(job, "Record resources after the scenarios")
    assert step.condition == "always()", (
        "the post-scenario reading must be conditioned on always(), got "
        f"{step.condition!r}"
    )


@pytest.mark.parametrize(
    ("step_name", "variable"), sorted(GATE_INTERVAL_STAMPS.items()), ids=case_id
)
def test_each_gate_stamp_is_a_step_that_only_takes_a_reading(
    step_name: str, variable: str
) -> None:
    """Each end of the gate exports its own epoch stamp, and nothing else.

    The pair is what separates the gate's duration from the job's. A stamp
    that grew a second command would make the interval describe that command
    too, so the body is required to be the single reading: one non-empty line,
    carrying the variable, a UTC epoch stamp and the job environment.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    step = step_named(job, step_name)
    body = [line.strip() for line in (step.run or "").splitlines() if line.strip()]

    assert len(body) == 1, (
        f"{step_name!r} must only take the reading, so its body is one line; "
        f"got {body}. A second command inside the stamp makes the gate's "
        "interval describe that command as well."
    )
    assert f"{variable}=%s" in body[0], (
        f"{step_name!r} must export {variable}; its body is:\n{body[0]}"
    )
    assert "$(date -u +%s)" in body[0], (
        f"{variable} must be a UTC epoch stamp, so two runs compare directly"
    )
    assert '"$GITHUB_ENV"' in body[0], (
        f"{variable} must be exported to the job environment for the summary"
    )


def test_the_gate_interval_holds_the_gate_and_excludes_the_reporting() -> None:
    """The two stamps sit immediately either side of the gate itself.

    Which steps fall inside the interval is the whole claim the gate figure
    makes, and ordering alone does not settle it: a stamp written before the
    sampler starts, or one written after the artifact upload, still brackets
    the gate in declaration order while reporting that lane's own delays as
    though the gate had slowed. So the containment is asserted by name on both
    sides — the reporting steps outside, the gate alone between the stamps.

    Adjacency is the strongest form of that claim available here. The gate
    step's ``run`` value must stay ``make test-podman`` and nothing else for
    the gate contracts to recognize it, so neither stamp can live in its body;
    a step at each end is the tightest bracket there is, and asserting the
    adjacency keeps it that way rather than leaving room for a step to be
    inserted between them unnoticed.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    gate_index = step_named(job, MOLECULE_GATE_STEP).index
    start_index = step_named(job, GATE_START_STEP).index
    finish_index = step_named(job, GATE_FINISH_STEP).index

    assert start_index == gate_index - 1, (
        f"{GATE_START_STEP!r} must immediately precede the gate, so the "
        f"interval begins when the gate does; it is at {start_index} against "
        f"a gate at {gate_index}"
    )
    assert finish_index == gate_index + 1, (
        f"{GATE_FINISH_STEP!r} must immediately follow the gate, so the "
        f"interval ends when the gate does and not after the last report; it "
        f"is at {finish_index} against a gate at {gate_index}"
    )

    for step_name in OUTSIDE_THE_GATE_INTERVAL:
        index = step_named(job, step_name).index
        assert not start_index <= index <= finish_index, (
            f"{step_name!r} reports on or measures the gate, so it must sit "
            f"outside the interval bracketed by {GATE_START_STEP!r} and "
            f"{GATE_FINISH_STEP!r}; it is at {index}, inside "
            f"{start_index}-{finish_index}"
        )


def test_the_closing_stamp_survives_a_failed_gate() -> None:
    """A gate that failed still reports how long it took to fail.

    The run whose duration a reader most needs is the one that failed, and the
    gate step's failure is what would skip an unconditioned stamp. The gate's
    own exit status is untouched: the closing step adds a reading and reaches
    no verdict, so the job fails exactly when the gate failed.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    stamp = step_named(job, GATE_FINISH_STEP)

    assert stamp.condition == "always()", (
        f"{GATE_FINISH_STEP!r} must be conditioned on always(), or a failed "
        f"gate leaves no duration; got {stamp.condition!r}"
    )
    assert not stamp.has_continue_on_error, (
        "the closing stamp must not be given continue-on-error: it takes a "
        "reading, so it has no verdict of its own to discard, and the key "
        "here would suggest it had one"
    )
    gate = step_named(job, MOLECULE_GATE_STEP)
    assert gate.condition is None and not gate.has_continue_on_error, (
        "the gate step must stay unconditional, so the job's verdict is the "
        f"gate's; got condition {gate.condition!r}"
    )


def test_the_cache_observation_step_names_each_matched_generation() -> None:
    """A partial restore reports which generation it landed on, not just its miss.

    A `restore-keys` prefix restore populates a generation the run never
    created: the action sets `cache-hit` to `false` and `cache-matched-key` to
    the key it restored, which identifies that generation. Without the matched
    key a reader cannot tell a warming generation from one that always
    resolves afresh, so
    the step reads it for every owner and renders the labels the summary
    contract names.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    step = step_named(job, OBSERVATION_STEP)
    declared = typ.cast(
        "dict[str, str]",
        declared_step(OBSERVATION_STEP, MOLECULE_COORDINATE, repository_documents())[
            "env"
        ],
    )
    missing = [
        output
        for output in OBSERVATION_OUTPUTS
        if not any(output in expression for expression in declared.values())
    ]
    assert not missing, (
        f"{OBSERVATION_STEP!r} must read the matched key of each cache owner; "
        f"missing {missing}, declared {declared}"
    )
    run = step.run or ""
    absent = [label for label in OBSERVATION_LABELS if label not in run]
    assert not absent, (
        f"{OBSERVATION_STEP!r} must render {absent}; the summary is the only "
        "place the lane publishes its cache and timing evidence"
    )
    assert step.condition == "always()", (
        "the observation step must run after a failed gate, since the run that "
        f"needs explaining is the one that failed; got {step.condition!r}"
    )
    assert '"$GITHUB_STEP_SUMMARY"' in run, (
        "the observations must reach the step summary, not only the console log"
    )
