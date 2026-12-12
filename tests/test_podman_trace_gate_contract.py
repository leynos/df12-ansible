"""Contract tests for the Molecule lane's Podman operation trace.

The trace is the apparatus behind the mount investigation recorded in
docs/developers-guide.md, and the sibling contract modules judge what the lane
does rather than whether it is measuring at all. A lane that lost its arm step,
or that armed the trace by default, would satisfy every assertion they hold:
the gate would still be the gate command, the runtime probe would still run,
and the records would still follow it. What changes is what every run costs —
the wrapper intercepts each `podman` call and spends about 6.8ms on it, which
over a traced run's 22,512 calls is some 153s of worker time — so the switch,
the condition that reads it, and the order of the step that acts on it are
pinned here rather than left to the comment in the workflow.

Every reading is taken from a whole value rather than from a token found inside
one, because neutralizing a step almost always leaves its command in place and
readable; the arm step's command is compared exactly, in the order it has to
run.

See docs/developers-guide.md, "Continuous integration".
"""

from __future__ import annotations

import typing as typ

from ci_workflow_jobs import JobRecord, StepRecord, job_by_coordinate
from ci_workflow_reader import repository_documents

MOLECULE_WORKFLOW: typ.Final = "molecule.yml"
MOLECULE_JOB_ID: typ.Final = "rocky10-podman"
MOLECULE_COORDINATE: typ.Final = (MOLECULE_WORKFLOW, MOLECULE_JOB_ID)
MOLECULE_GATE_STEP: typ.Final = "Run Molecule scenarios"
MOLECULE_UPLOAD_STEP: typ.Final = "Upload Molecule scenario logs"

# The switch. Off unless it reads `true`, because an armed trace is a
# measurement rather than a state to leave the lane in: while the wrapper
# directory is on PATH every `podman` call pays for a JSON line, including the
# calls a developer-blocking gate makes thousands of times.
TRACE_ENABLED_VARIABLE: typ.Final = "PODMAN_TRACE_ENABLED"
TRACE_DISABLED_VALUE: typ.Final = "false"
TRACE_FILE_VARIABLE: typ.Final = "PODMAN_TRACE_FILE"
TRACE_ARM_STEP: typ.Final = "Arm the Podman operation trace"
TRACE_ARM_CONDITION: typ.Final = "env.PODMAN_TRACE_ENABLED == 'true'"

# The wrapper directory the arm step puts on PATH. The wrapper is a shim named
# `podman`, so prepending its directory intercepts every call the connection
# plugin and Molecule's lifecycle playbooks make, without either of them being
# told the trace exists.
TRACE_WRAPPER_DIRECTORY: typ.Final = "${GITHUB_WORKSPACE}/scripts/podman-trace"

# The arm step's whole command, in the order it must run. The capture precedes
# the PATH change because `command -v podman` has to resolve to the real binary:
# once the wrapper's directory is on PATH, the same lookup returns the shim, and
# the shim is then handed its own path as the binary to execute. The command is
# pinned whole for that reason — a reading that asked whether these lines
# appeared somewhere in the step would accept the order that breaks the run —
# and because a step whose command is wrapped, shortened, or redirected
# elsewhere is not the arming this lane's evidence was taken with.
TRACE_ARM_COMMAND: typ.Final = (
    'real="$(command -v podman)"\n'
    'printf \'PODMAN_TRACE_REAL_BINARY=%s\\n\' "$real" >> "$GITHUB_ENV"\n'
    'printf \'%s\\n\' "${GITHUB_WORKSPACE}/scripts/podman-trace" >> "$GITHUB_PATH"'
)


def _step_named(job: JobRecord, name: str) -> StepRecord:
    """Return the one step with this name, refusing a decoy or an absence."""
    matches = [step for step in job.steps if step.name == name]
    assert len(matches) == 1, (
        f"{job.workflow}:{job.job_id} must declare exactly one {name!r} step, "
        f"found {len(matches)}"
    )
    return matches[0]


def _trace_transfer_window(job: JobRecord) -> list[StepRecord]:
    """Return the steps that can carry the trace off the runner, in run order.

    The trace is only evidence once an artefact carries it away, and the lane's
    only artefact is the log directory the upload step hands to GitHub. Every
    step between the gate and that upload is a candidate writer into it, which
    is why the window is read from the two steps rather than listed here: a
    new step inside the window appears in the answer, and one placed after the
    upload is missing from the trace the artefact retains.
    """
    gate = _step_named(job, MOLECULE_GATE_STEP)
    upload = _step_named(job, MOLECULE_UPLOAD_STEP)
    return [step for step in job.steps if gate.index < step.index < upload.index]


def test_the_trace_is_disabled_by_default() -> None:
    """The lane's default is the untraced run.

    Arming the trace is a measurement, not a state to leave the lane in. The
    wrapper intercepts every `podman` call the connection plugin and Molecule's
    lifecycle make, and spends about 6.8ms counting each one; a traced run's
    22,512 calls therefore spent some 153s of worker time on apparatus the lane
    does not otherwise need. A drift to `true` would slow every subsequent run
    with nothing in the diff to say so, which is what this reading exists to
    prevent. The value is asserted as the string rather than as the YAML
    boolean, because the arm condition below compares it as text and the quoted
    form is what makes that comparison's subject explicit.
    """
    jobs = typ.cast(
        "dict[str, dict[str, object]]",
        repository_documents()[MOLECULE_WORKFLOW]["jobs"],
    )
    environment = typ.cast("dict[str, object]", jobs[MOLECULE_JOB_ID]["env"])
    declared = environment.get(TRACE_ENABLED_VARIABLE)
    assert declared == TRACE_DISABLED_VALUE, (
        f"the Molecule job must declare {TRACE_ENABLED_VARIABLE} as the string "
        f"{TRACE_DISABLED_VALUE!r}, so the trace is off by default; got {declared!r}"
    )


def test_the_molecule_lane_declares_one_trace_arm_step() -> None:
    """Exactly one step turns the switch into a PATH change.

    A decoy second step named for the arming lets the real one be neutered
    while a reviewer reading the file finds the name they expect, so the count
    is asserted here and every dependent reading selects its step through this
    uniqueness.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    arming = [step for step in job.steps if step.name == TRACE_ARM_STEP]
    assert len(arming) == 1, (
        f"{job.workflow}:{job.job_id} must declare exactly one {TRACE_ARM_STEP!r} "
        f"step; found {len(arming)}"
    )


def test_the_arm_step_runs_only_when_the_trace_is_enabled() -> None:
    """The arm step's condition is the switch, compared as text.

    The condition is pinned verbatim rather than asserted as "some condition",
    because both directions of drift are silently wrong: a step without an
    `if`, or with the comparison inverted, arms the trace on every run, while a
    condition naming another variable arms it never — leaving the measurement
    thought to be running while the lane produces no trace at all.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    arming = _step_named(job, TRACE_ARM_STEP)
    assert arming.condition == TRACE_ARM_CONDITION, (
        f"{TRACE_ARM_STEP!r} must be conditioned on {TRACE_ARM_CONDITION!r}, "
        f"got {arming.condition!r}"
    )


def test_the_arm_step_captures_the_real_binary_before_rewriting_path() -> None:
    """The whole command is the reviewed one, and in the reviewed order.

    Both writes matter, and their order matters more: the capture has to
    resolve before the wrapper directory reaches PATH, or the shim is handed
    its own path as the binary to execute and exits 127 for every call the
    scenarios make. The wrapper is reached through the environment file and the
    binary through the PATH file, so the command is pinned as a whole body
    rather than as a set of lines found somewhere in it.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    arming = _step_named(job, TRACE_ARM_STEP)
    assert (arming.run or "").strip() == TRACE_ARM_COMMAND, (
        "the arm step must capture the real binary into GITHUB_ENV and prepend "
        f"{TRACE_WRAPPER_DIRECTORY} to GITHUB_PATH, in that order; got "
        f"{arming.run!r}"
    )


def test_the_trace_is_armed_before_the_scenarios_it_measures() -> None:
    """The PATH change precedes the runs whose operations it counts.

    The wrapper sees only the `podman` calls made while its directory is on
    PATH, and the gate is where the lane's calls are made. An arm step placed
    after it would leave the trace armed and empty — reporting no operations
    for a run that made thousands, which an operator reads as "nothing
    happened" rather than as "nothing was measured".
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    arming = _step_named(job, TRACE_ARM_STEP)
    gate = _step_named(job, MOLECULE_GATE_STEP)
    assert arming.index < gate.index, (
        f"{TRACE_ARM_STEP!r} must run before {MOLECULE_GATE_STEP!r}, or the "
        "wrapper is never on the PATH the scenarios run under; it sits at "
        f"{arming.index} against the gate's {gate.index}"
    )


def test_the_trace_file_travels_with_the_artefact_that_carries_it() -> None:
    """The file the wrapper appends to is inside the uploaded log directory.

    The trace is only evidence once something carries it off the runner, and
    the lane has one artefact: the log directory the upload step hands to
    GitHub. A file named outside it is written faithfully for the length of the
    run and then destroyed with the runner, which looks exactly like a lane
    that produced no operations at all. The comparison is against the upload's
    declared path rather than against the workflow's own text, so an artefact
    narrowed to a subdirectory takes the trace out of its keeping.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    upload = _step_named(job, MOLECULE_UPLOAD_STEP)
    artefact_path = upload.with_values.get("path")
    assert isinstance(artefact_path, str), "the upload must declare a path"
    jobs = typ.cast(
        "dict[str, dict[str, object]]",
        repository_documents()[MOLECULE_WORKFLOW]["jobs"],
    )
    environment = typ.cast("dict[str, object]", jobs[MOLECULE_JOB_ID]["env"])
    declared = environment.get(TRACE_FILE_VARIABLE)
    assert isinstance(declared, str), (
        f"the Molecule job must declare {TRACE_FILE_VARIABLE}, or the armed "
        f"wrapper records nothing; got {declared!r}"
    )
    assert declared.startswith(artefact_path), (
        f"{TRACE_FILE_VARIABLE} must sit inside the uploaded log directory "
        f"({artefact_path!r}), or the trace dies with the runner; got {declared!r}"
    )


def test_every_step_before_the_upload_survives_a_failed_gate() -> None:
    """The trace cannot be lost between the gate that writes it and the upload.

    The steps between the gate and the upload are the ones that can still add
    to what the artefact carries. Each runs under `always()`, so a run that
    failed — the run whose operations the trace exists to explain — still
    produces its evidence, and none discards its verdict, which would report a
    reduction that never ran as one that found nothing.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    skipped = [
        step.name
        for step in _trace_transfer_window(job)
        if step.condition != "always()"
    ]
    assert not skipped, (
        "a step between the gate and the upload would be skipped on a failed "
        f"run, losing the trace it was to carry: {skipped}"
    )
    discarded = [
        step.name for step in _trace_transfer_window(job) if step.has_continue_on_error
    ]
    assert not discarded, (
        "a step between the gate and the upload must not discard its verdict: "
        f"{discarded}"
    )
