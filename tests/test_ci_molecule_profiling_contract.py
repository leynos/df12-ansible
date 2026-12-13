"""Contract tests for the profiling evidence a scenario run publishes.

Issue #287 adds a reporting step to the scenario lane. The step is where the
instrumentation either survives or quietly stops mattering, so these tests pin
the properties it would fail without.

It must run on ``if: always()``, because the run whose timings a reader most
needs is the one that failed part-way.

It must run *before* the log upload, because the evidence it writes lands in
the directory the upload collects. A step moved below the upload succeeds,
writes its evidence, and loses it when the runner is torn down.

It must name no gate. The gate contracts read whole ``run`` values, so a
reporting step that mentioned the gate would satisfy them while running no
scenario. This is the one place that checks the step's text for the gate.

It must also leave the lane's cost where it was. The evidence is only usable
against a later run if the runner, the worker bound and the trigger policy are
unchanged, and the fingerprint the step publishes is only true if the bound it
reports is the one the gate actually ran under -- which is why the two steps'
environments are compared rather than each being read alone.

See ``docs/developers-guide.md``, "Profiling Molecule scenarios".
"""

from __future__ import annotations

import typing as typ
from pathlib import PurePosixPath

from ci_profiling_workflow import (
    FORBIDDEN_TRIGGER,
    GATE_COMMAND,
    INSTANCE_SUFFIX_VARIABLE,
    LOG_DIRECTORY_VARIABLE,
    MOLECULE_COORDINATE,
    REPORTING_COMMANDS,
    REPORTING_STEP_NAME,
    REQUIRED_CONDITION,
    RUNNER_PLACEMENT,
    SETUP_COMMANDS,
    WORKER_BOUND_VARIABLE,
    declared_environment,
    lane_job,
    raw_gate_step,
    raw_step_named,
    reporting_step,
    upload_index,
    upload_path,
    worker_bound,
)
from ci_workflow_jobs import job_records
from ci_workflow_judgements import (
    collapse_condition,
    runs_exactly,
    unconditional_gate_steps,
)
from ci_workflow_reader import repository_documents, triggers


def test_the_reporting_step_runs_even_when_the_gate_fails() -> None:
    """The step must publish on the run whose gate failed.

    That run is the one a reader most needs timings for, so the step has to
    report whatever was measured rather than be skipped by the very failure it
    exists to describe. It must not discard its own verdict either: a reporting
    failure a reader is never told about is evidence they will trust wrongly.
    """
    step = reporting_step()

    assert step.has_condition, (
        f"{REPORTING_STEP_NAME!r} must carry an if: so it is not skipped when "
        "the gate fails"
    )
    assert collapse_condition(step.condition) == REQUIRED_CONDITION, (
        f"{REPORTING_STEP_NAME!r} must run on {REQUIRED_CONDITION!r}; it declares "
        f"{step.condition!r}"
    )
    assert not step.has_continue_on_error, (
        "the reporting step discards nothing: continue-on-error would hide a "
        "reporting failure a reader should know about"
    )


def test_the_reporting_step_publishes_before_the_logs_are_uploaded() -> None:
    """The evidence must be written before the directory is collected.

    Both files the step writes land in the run's log directory, which the
    upload collects. A step ordered after the upload succeeds, writes its
    evidence, and loses it -- with nothing in the run's output saying so.
    """
    step = reporting_step()

    assert step.index < upload_index(), (
        f"{REPORTING_STEP_NAME!r} must run before the log upload, so the "
        "profile and the fingerprint are collected with the scenario logs"
    )


def test_the_reporting_step_invokes_both_reporting_commands() -> None:
    """Both the summary and the fingerprint must be published, not just one.

    The summary says where the time went and the fingerprint says whether two
    runs compare. Either alone leaves the other unusable: a timing with no
    environment is not comparable, and an environment with no timing is not a
    measurement.
    """
    body = reporting_step().run or ""
    commands = [line.strip() for line in body.splitlines() if line.strip()]

    for command in REPORTING_COMMANDS:
        assert command in commands, (
            f"{REPORTING_STEP_NAME!r} must invoke {command!r} on a line of its "
            f"own; it runs {commands}"
        )


def test_the_reporting_step_does_not_invoke_a_gate() -> None:
    """The step must name no gate, because its text is what the gate is found by.

    A step whose body mentioned the gate would satisfy a substring reading
    while running no scenario at all, and would make the run's scenario
    evidence the reporting step's instead.
    """
    body = reporting_step().run or ""

    assert GATE_COMMAND not in body, (
        f"{REPORTING_STEP_NAME!r} must not mention {GATE_COMMAND!r}: a step "
        "that named the gate could stand in for it without running one"
    )


def test_the_reporting_step_is_not_the_lane_s_gate() -> None:
    """The gate must still be the one step that runs it, unconditionally.

    Making the gate conditional is the tempting edit when a reporting step is
    added beside it, and it disables the gate while leaving every command
    present and readable.
    """
    qualifying = unconditional_gate_steps(lane_job(), GATE_COMMAND)

    assert len(qualifying) == 1, (
        f"{MOLECULE_COORDINATE[0]} must keep exactly one unconditional step "
        f"whose whole run value is {GATE_COMMAND!r}; found {len(qualifying)}"
    )


def test_no_reporting_command_reads_as_the_gate() -> None:
    """Neither reporting command may stand where a gate is expected.

    A step whose entire ``run`` value is a reporting target would be selected
    by any reading that judged the command alone, so the two must never appear
    as the sole content of an unconditional step anywhere.
    """
    for record in job_records(repository_documents()):
        for command in REPORTING_COMMANDS:
            qualifying = [
                step
                for step in record.steps
                if runs_exactly(step, command)
                and not step.has_condition
                and not step.has_continue_on_error
            ]
            assert not qualifying, (
                f"{record.workflow}:{record.job_id} runs {command!r} as an "
                "unconditional gate; it is a reporting command"
            )


def test_the_evidence_comes_from_the_lane_that_runs_the_scenarios() -> None:
    """The reporting must add no job of its own.

    A separate job would add a runner to every pull request to measure work
    another job already did, which is the recurring cost the issue forbids. The
    one other job is the scenario-selection job, which measures nothing: it
    decides which scenarios the lane runs and is pinned in
    tests/test_ci_gate_step_contract.py.
    """
    jobs = {record.coordinate for record in job_records(repository_documents())}
    lane_jobs = sorted(
        coordinate for coordinate in jobs if coordinate[0] == MOLECULE_COORDINATE[0]
    )

    assert MOLECULE_COORDINATE in jobs, "the scenario lane must still exist"
    selection = (MOLECULE_COORDINATE[0], "select")
    assert lane_jobs == sorted([MOLECULE_COORDINATE, selection]), (
        f"{MOLECULE_COORDINATE[0]} must keep the scenario job and the selection "
        f"job only; it declares {lane_jobs}"
    )


def test_no_scheduled_lane_takes_measurements_of_its_own() -> None:
    """No trigger may spend runner minutes on measurement alone.

    The baseline comes from the ordinary required runs. A schedule would take
    observations no change requested, which is a recurring cost the issue
    rules out.
    """
    declared = triggers(repository_documents()[MOLECULE_COORDINATE[0]])

    assert FORBIDDEN_TRIGGER not in declared, (
        f"{MOLECULE_COORDINATE[0]} must not declare a {FORBIDDEN_TRIGGER!r} "
        "trigger; the baseline comes from ordinary required runs"
    )


def test_a_measurement_dispatch_defaults_to_the_pinned_bound() -> None:
    """The dispatch used for sizing must not change a normal run's bound.

    A dispatch exists so a sizing measurement can be taken deliberately. If its
    input carried a default, every ordinary run would inherit whatever bound
    that default named, and the baseline's worker bound would drift with no
    commit behind it.
    """
    declared = triggers(repository_documents()[MOLECULE_COORDINATE[0]])
    dispatch = declared.get("workflow_dispatch")

    assert isinstance(dispatch, dict), (
        f"{MOLECULE_COORDINATE[0]} must keep its sizing dispatch; got {dispatch!r}"
    )
    inputs = typ.cast("dict[str, object]", dispatch).get("inputs")
    assert isinstance(inputs, dict), "the dispatch must declare its inputs"
    bound = typ.cast("dict[str, object]", inputs).get("molecule_jobs")
    assert isinstance(bound, dict), "the dispatch must declare the bound input"
    assert typ.cast("dict[str, object]", bound).get("default") in {"", None}, (
        "the sizing input must default to empty so an ordinary run falls back "
        "to the workflow's own literal bound"
    )


def test_the_fingerprint_reports_the_bound_the_gate_ran_under() -> None:
    """Both steps must be given the same worker bound.

    The fingerprint's ``worker_limit`` is read from ``MOLECULE_JOBS``, so a
    reporting step told a different bound would publish a fingerprint
    describing a run other than the one that happened -- and two runs would be
    compared as like for like when their bounds differed.
    """
    gate = raw_gate_step()
    reporting = raw_step_named(REPORTING_STEP_NAME)

    assert gate is not None, "the gate step must be present"
    assert reporting is not None, "the reporting step must be present"
    assert worker_bound(gate) is not None, (
        f"the gate must declare {WORKER_BOUND_VARIABLE}"
    )
    assert worker_bound(reporting) == worker_bound(gate), (
        "the reporting step must be told the same worker bound as the gate, "
        "or the fingerprint it publishes describes a different run"
    )


def test_the_step_keeps_the_runner_its_baseline_depends_on() -> None:
    """The runner class must not move, or the baseline stops describing it.

    Every absolute duration in the baseline is a property of the shape the
    scenarios ran on. A larger runner makes a later run incomparable with it
    while looking like an improvement. The baselines taken before the lane moved
    to the hosted runner were measured on a different shape and are kept as
    history, not as a comparison.
    """
    lane = lane_job()

    assert RUNNER_PLACEMENT in lane.runner_labels, (
        f"{MOLECULE_COORDINATE[0]} must keep running on {RUNNER_PLACEMENT}; its "
        f"labels are {lane.runner_labels}"
    )


def test_the_lane_keeps_its_unfiltered_pull_request_trigger() -> None:
    """The gate must still run for every pull request.

    ``pull_request`` with no filters parses to ``None``. A ``branches`` or
    ``paths`` filter passes a membership test while excluding the pull requests
    the evidence is meant to come from.
    """
    declared = triggers(repository_documents()[MOLECULE_COORDINATE[0]])

    assert declared.get("pull_request", "absent") is None, (
        "the pull_request trigger must stay declared and unfiltered; got "
        f"{declared.get('pull_request', 'absent')!r}"
    )


def test_the_lane_invokes_exactly_its_gate_and_its_reporting_targets() -> None:
    """The lane invokes its preflight, the gate and the reporting targets, only.

    The gate-step contract rejects an unreviewed target sitting beside the
    gates, which is a containment reading. This states the set exactly, so the
    lane also cannot quietly *lose* a gate invocation: removing one would still
    satisfy a containment check while being the change that matters most.
    """
    expected = {GATE_COMMAND, *REPORTING_COMMANDS, *SETUP_COMMANDS}
    invoked = {
        line.strip()
        for step in lane_job().steps
        for line in (step.run or "").splitlines()
        if line.strip().startswith("make ")
    }

    assert invoked == expected, (
        f"{MOLECULE_COORDINATE[0]} must invoke exactly {sorted(expected)}; it "
        f"invokes {sorted(invoked)}"
    )


def test_the_reporting_step_names_its_own_evidence_files() -> None:
    """The step must publish into the directory the run actually collected.

    Both commands default to the log directory the workflow exports. A step
    that passed a path of its own would still succeed and would still write
    evidence -- just not the evidence this run retains.
    """
    body = reporting_step().run or ""

    assert "--log-directory" not in body and "--output" not in body, (
        f"{REPORTING_STEP_NAME!r} must take its destinations from the workflow "
        "environment rather than naming its own, so the evidence lands where "
        "the run's logs are collected"
    )


def test_the_reporting_step_reads_the_directory_the_gate_wrote() -> None:
    """The step must resolve the log directory without the job-level override.

    The Makefile's ``MOLECULE_LOG_DIRECTORY ?=`` falls back to a path whose
    suffix ends in the Make process id, which differs on every invocation. The
    step therefore reports on the run's own directory only because something
    sets the variable for it -- and inheriting that from the job leaves the
    step reading a fresh empty directory the moment the job-level variable
    moves or is removed, silently publishing an empty summary.

    Asserted against the directory the run collects, so a step pinned to some
    other path fails here rather than reporting on evidence nobody retains.
    """
    gate = raw_gate_step()
    reporting = raw_step_named(REPORTING_STEP_NAME)

    assert gate is not None, "the gate step must be present"
    assert reporting is not None, "the reporting step must be present"
    collected = upload_path()
    assert isinstance(collected, str), (
        "the upload step must declare the path it collects, or the directory "
        "the reporting step reads cannot be checked against it"
    )
    declared = declared_environment(reporting).get(LOG_DIRECTORY_VARIABLE)
    assert declared is not None, (
        f"{REPORTING_STEP_NAME!r} must set {LOG_DIRECTORY_VARIABLE} itself, so "
        "it reads the gate's directory rather than a per-invocation default"
    )
    assert declared == collected, (
        "the reporting step must read the directory the run uploads, or the "
        "evidence is written where nothing collects it"
    )
    # The gate declares no log directory of its own: it takes the job-level
    # variable, whose last component is the suffix this step sets. Resolving
    # the directory from the gate's own suffix is therefore the check that the
    # two steps name one directory, rather than comparing two absent values.
    suffix = declared_environment(gate).get(INSTANCE_SUFFIX_VARIABLE)
    assert isinstance(suffix, str) and declared == str(
        PurePosixPath(collected).parent / suffix
    ), (
        "the reporting step must read the directory the gate's own suffix "
        "names, or the summary describes a directory the gate never wrote"
    )


def test_the_reporting_step_passes_the_run_identity_the_gate_used() -> None:
    """The profile target must filter telemetry by the gate's own run identity.

    The telemetry file is appended to while the scenario logs are truncated, so
    a reused directory holds several runs' records. The profile target selects
    this run's by the suffix it passes, and the Makefile's generated fallback
    names a suffix no gate ever ran under. The step must therefore declare the
    gate's own suffix, and it must be the one the log directory ends with.
    """
    gate = raw_gate_step()
    reporting = raw_step_named(REPORTING_STEP_NAME)

    assert gate is not None, "the gate step must be present"
    assert reporting is not None, "the reporting step must be present"
    gate_suffix = declared_environment(gate).get(INSTANCE_SUFFIX_VARIABLE)
    reporting_suffix = declared_environment(reporting).get(INSTANCE_SUFFIX_VARIABLE)

    assert reporting_suffix is not None, (
        f"{REPORTING_STEP_NAME!r} must set {INSTANCE_SUFFIX_VARIABLE} itself; "
        "the Makefile's generated fallback names no run the gate ran under"
    )
    assert reporting_suffix == gate_suffix, (
        "the reporting step must name the run the gate wrote, or every "
        "telemetry-derived outcome and duration reads as unavailable"
    )
