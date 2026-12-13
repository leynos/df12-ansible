"""Contract tests proving each CI gate actually gates.

Neutralizing a gate almost always leaves its command in place and readable, so
asserting that a command is present certifies nothing. Each assertion here
requires that some step's *whole* ``run`` value is the gate command and that
neither the step nor its job carries ``if`` or ``continue-on-error``. The
mutations these are proven against are ``if false; then <command>; fi``,
``<command> || true``, ``if: false`` on the step, a plausible condition such as
``if: github.event_name == 'push'``, a renamed job, and a removed trigger.

See docs/developers-guide.md, "Continuous integration".
"""

from __future__ import annotations

import collections.abc as cabc
import typing as typ

import pytest
from ci_workflow_jobs import JobRecord, StepRecord, job_by_coordinate, job_records
from ci_workflow_judgements import mentions_command, unconditional_gate_steps
from ci_workflow_reader import repository_documents, triggers

LINT_TEST_COORDINATE: typ.Final = ("lint-test.yml", "lint-test")
MOLECULE_COORDINATE: typ.Final = ("molecule.yml", "rocky10-podman")

# Every Make gate the lint-test lane owes the repository. `make lint` invokes
# `make spelling` itself, so the spelling gate is covered transitively and is
# asserted in the Makefile contracts. Markdown linting runs through the pinned
# `DavidAnson/markdownlint-cli2-action` step rather than `make markdownlint`,
# as the estate's `markdown-formatting-baseline` rule requires, so it is not a
# Make invocation this contract can list.
#
# `make test-molecule-profiling` is listed because it is the only proof that
# the profiling callback seam produces per-task timings: it drives a real
# Molecule run against a disposable localhost scenario. `make test` collects
# the same module and skips every test in it, so leaving the target out of the
# lane would leave the feature's behavioural evidence collected but never
# executed. It runs here rather than beside the scheduled scenarios because the
# fixture needs no container runtime, and the concurrent inventory's worker
# bound is sized for the scenarios alone.
#
# `make test-admission-transitions` is listed for the same reason: `make test`
# imports the suite module for doctests but excludes its test functions from
# collection, so this lane is the only place the real-role transition suite and
# its mutant controls execute.
LINT_TEST_GATES: typ.Final = (
    "make check-fmt",
    "make lint",
    "make typecheck",
    "make test",
    "make test-molecule-profiling",
    "make test-admission-transitions",
    "make ansible-lint",
    "git diff --check",
)
MOLECULE_GATES: typ.Final = ("make test-podman",)
# The Molecule gate waits on exactly one job, the selection job, and skips only
# when that job reports that no scenario can be affected. A fallback to the
# whole suite (mode "all", no targets) must still run; see
# test_molecule_gate_condition.py. Both are pinned verbatim.
MOLECULE_SELECTION_JOB: typ.Final = "select"
MOLECULE_GATE_CONDITION: typ.Final = (
    "needs.select.outputs.mode == 'all' || needs.select.outputs.count != '0'"
)
# Reviewed non-gate commands. These publish the scenario run's evidence and
# decide nothing: they carry `if: always()`, so a failure here reports itself
# without masking the gate's own verdict. They are named here rather than left
# unpinned so that the reviewer of any *other* new `make` invocation in these
# lanes still meets a contract that refuses it. Their own properties -- the
# condition, the ordering against the log upload, and the absence of the gate
# command -- are asserted in tests/test_ci_molecule_profiling_contract.py.
REPORTING_COMMANDS: typ.Final = ("make molecule-profile", "make molecule-fingerprint")

# Gates that the Molecule lane runs *before* the gate, so a failure lands in
# seconds rather than after the image pull and an hour of scenarios. The gate
# itself reaches the same target transitively — this is a second, earlier
# invocation of one target, not a second target — but it is still an
# unreviewed `make` call to a reader who only listed the pinned gates, so it
# is named here for the review it needs rather than left to pass in silence.
MOLECULE_SETUP_TARGETS: typ.Final = ("make molecule-dependencies",)

# The steps a run always produces as evidence, in the order they run. The
# runtime probe must precede the gate because its record is what decides
# whether the gate may disable the mount probe at all; the two records must
# follow it because they describe what it did, and must precede the artifact
# upload because that is what carries them off the runner.
MOLECULE_MEASUREMENT_STEPS: typ.Final = (
    "Verify rootless Podman",
    "Record the executed toolchain",
    "Summarise the Podman operations",
)
# The measurement step that describes the gate's runtime and is read as part
# of the gate's own decision, so it runs before the gate rather than after.
MOLECULE_RUNTIME_PROBE: typ.Final = MOLECULE_MEASUREMENT_STEPS[0]
# The measurement steps that describe the gate's own work rather than its
# runtime, and so can only be taken afterwards.
MOLECULE_POST_GATE_STEPS: typ.Final = MOLECULE_MEASUREMENT_STEPS[1:]

GATES_BY_COORDINATE: typ.Final = {
    LINT_TEST_COORDINATE: LINT_TEST_GATES,
    MOLECULE_COORDINATE: MOLECULE_GATES,
}

# Lanes whose triggers must fire for every pull request and for the merge push.
GATED_WORKFLOWS: typ.Final = ("lint-test.yml", "molecule.yml")

_GATE_CASES: typ.Final = tuple(
    (coordinate, command)
    for coordinate, commands in GATES_BY_COORDINATE.items()
    for command in commands
)


def _case_id(value: object) -> str:
    """Render one parametrized case identifier."""
    if isinstance(value, tuple):
        return "-".join(str(item) for item in value)
    return str(value)


@pytest.mark.parametrize(("coordinate", "command"), _GATE_CASES, ids=_case_id)
def test_gate_command_runs_unconditionally(
    coordinate: tuple[str, str], command: str
) -> None:
    """Exactly one step runs the gate as its whole command, with no condition."""
    job = job_by_coordinate(*coordinate, repository_documents())
    qualifying = unconditional_gate_steps(job, command)
    assert len(qualifying) == 1, (
        f"{job.workflow}:{job.job_id} must contain exactly one unconditional "
        f"step whose whole run value is {command!r}; found {len(qualifying)}. "
        "A wrapped, conditional, or continue-on-error step does not count."
    )


@pytest.mark.parametrize(("coordinate", "command"), _GATE_CASES, ids=_case_id)
def test_gate_command_appears_exactly_once(
    coordinate: tuple[str, str], command: str
) -> None:
    """The gate command appears in one step only.

    This reading is deliberately a text match, which is the safe direction for
    a prohibition: an unconditional decoy step named for the gate can cover a
    real one sitting behind ``if: false``, and both leave their text behind. It
    stops at the command's own edge, so a longer target whose name begins with
    a gate's -- ``make test-molecule-profiling`` beside ``make test`` -- is a
    different command and not a second mention of the shorter one.
    """
    job = job_by_coordinate(*coordinate, repository_documents())
    mentions = mentions_command(job, command)
    assert len(mentions) == 1, (
        f"{job.workflow}:{job.job_id} mentions {command!r} in "
        f"{len(mentions)} steps; a second mention can shadow the real gate"
    )


@pytest.mark.parametrize("coordinate", sorted(GATES_BY_COORDINATE), ids=_case_id)
def test_gate_job_is_unconditional(coordinate: tuple[str, str]) -> None:
    """Neither gate job carries a condition or discards its verdict.

    A condition on the job disables every gate inside it while leaving each
    command untouched, and a skipped job reports as successful, which is the
    one failure a green check rollup cannot show.
    """
    job = job_by_coordinate(*coordinate, repository_documents())
    jobs = typ.cast(
        "dict[str, dict[str, object]]", repository_documents()[coordinate[0]]["jobs"]
    )
    allowed = MOLECULE_GATE_CONDITION if coordinate == MOLECULE_COORDINATE else None
    declared = jobs[coordinate[1]].get("if")
    assert declared == allowed, (
        f"{job.workflow}:{job.job_id} must carry the job-level condition "
        f"{allowed!r}; got {declared!r}"
    )
    assert not job.has_continue_on_error, (
        f"{job.workflow}:{job.job_id} must not set continue-on-error"
    )


@pytest.mark.parametrize("coordinate", sorted(GATES_BY_COORDINATE), ids=_case_id)
def test_gate_job_has_no_prerequisite_jobs(coordinate: tuple[str, str]) -> None:
    """A gate job waits on nothing.

    ``needs`` on a prerequisite that is skipped skips the dependent job, and a
    skipped job reports success, so the gate disappears while the rollup stays
    green.
    """
    workflow = repository_documents()[coordinate[0]]
    jobs = typ.cast("dict[str, dict[str, object]]", workflow["jobs"])
    expected = MOLECULE_SELECTION_JOB if coordinate == MOLECULE_COORDINATE else None
    assert jobs[coordinate[1]].get("needs") == expected, (
        f"{coordinate[0]}:{coordinate[1]} must declare needs {expected!r}"
    )


def test_the_selection_job_always_runs_and_never_discards_a_failure() -> None:
    """The selection job has no condition, no ``needs`` and no ``continue-on-error``.

    A skipped selection job would skip the gate with no reason recorded, and
    a discarded failure would let the gate run an empty selection as success.
    """
    workflow = repository_documents()["molecule.yml"]
    jobs = typ.cast("dict[str, dict[str, object]]", workflow["jobs"])
    selection = jobs[MOLECULE_SELECTION_JOB]
    assert not {"if", "needs", "continue-on-error"} & set(selection), (
        "the selection job must run on every event and propagate its failure"
    )


@pytest.mark.parametrize("workflow_name", GATED_WORKFLOWS, ids=_case_id)
def test_gated_workflow_runs_for_every_pull_request(workflow_name: str) -> None:
    """``pull_request`` is declared with no filters.

    The trigger must parse to ``None``. A membership test passes when a
    ``branches`` or ``paths`` filter excludes every pull request the repository
    opens, which is worse than a removed trigger for looking present.
    """
    declared = triggers(repository_documents()[workflow_name])
    assert "pull_request" in declared, (
        f"{workflow_name} must declare a pull_request trigger"
    )
    assert declared["pull_request"] is None, (
        f"{workflow_name} must not filter its pull_request trigger; got "
        f"{declared['pull_request']!r}"
    )


@pytest.mark.parametrize("workflow_name", GATED_WORKFLOWS, ids=_case_id)
def test_gated_workflow_runs_on_the_merge_push(workflow_name: str) -> None:
    """``push`` covers ``main`` so the merge commit is gated too.

    Dropping ``main`` from the push branches skips the gate on the merge push
    while every pull-request assertion stays green.
    """
    declared = triggers(repository_documents()[workflow_name])
    push = declared.get("push")
    assert isinstance(push, dict), f"{workflow_name} must declare a push trigger"
    branches = push.get("branches")
    assert isinstance(branches, list) and "main" in branches, (
        f"{workflow_name} must run on pushes to main; got {branches!r}"
    )


def test_no_other_job_runs_a_repository_gate() -> None:
    """No lane outside the two gate jobs invokes a Makefile gate target.

    A second lane running the same target would double the billed minutes and
    make it unclear which run a required check refers to.
    """
    gate_commands = {
        command for commands in GATES_BY_COORDINATE.values() for command in commands
    }
    strays: list[tuple[tuple[str, str], str]] = []
    for record in job_records(repository_documents()):
        if record.coordinate in GATES_BY_COORDINATE:
            continue
        strays.extend(
            (record.coordinate, command)
            for command in gate_commands
            if mentions_command(record, command)
        )
    assert not strays, f"gate commands run outside their own lane: {strays}"


def test_gate_steps_are_the_only_conditional_free_make_invocations() -> None:
    """Every ``make`` invocation in a gate job is a pinned gate or a review.

    A reading that judges only the pinned commands never looks at a ``make``
    call nobody listed, so an unreviewed target could run beside them. The
    reviewed non-gate commands are admitted here because they decide nothing;
    each one's own properties are asserted in
    tests/test_ci_molecule_profiling_contract.py, so admitting them widens what
    the lane may run without widening what may go unexamined.
    """
    unexpected: list[tuple[tuple[str, str], str]] = []
    for coordinate, commands in GATES_BY_COORDINATE.items():
        job: JobRecord = job_by_coordinate(*coordinate, repository_documents())
        allowed = set(commands) | set(REPORTING_COMMANDS) | set(MOLECULE_SETUP_TARGETS)
        if coordinate != MOLECULE_COORDINATE:
            # The setup targets belong to the Molecule lane; allowing them in
            # the lint-test lane would let the same resolution be materialized
            # twice, in a job whose cache owner does not hold it.
            allowed -= set(MOLECULE_SETUP_TARGETS)
        unexpected.extend(
            (coordinate, line.strip())
            for step in job.steps
            for line in (step.run or "").splitlines()
            if line.strip().startswith("make ") and line.strip() not in allowed
        )
    assert not unexpected, f"unreviewed make invocations in CI: {unexpected}"


def _steps_named(
    steps: cabc.Sequence[StepRecord], names: cabc.Sequence[str]
) -> list[StepRecord]:
    """Return the steps whose name is in `names`, in run order.

    Parameters
    ----------
    steps
        The job's steps, or a subset already selected from them.
    names
        The step names to keep.

    Returns
    -------
    list[StepRecord]
        The matching steps, in the order they appear in `steps`.
    """
    return [step for step in steps if step.name in names]


def test_molecule_measurement_steps_run_after_the_gate_unconditionally() -> None:
    """The measurement steps record a failed run as faithfully as a passing one.

    The mount investigation reads the toolchain the gate executed, the
    operations its transfers performed, and the runtime it ran against. All
    three are only useful if a run that failed still produced them: a
    measurement that skips itself on failure leaves the interesting runs with
    no evidence, and one that runs before the gate records nothing.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    gate = next(step for step in job.steps if step.run == MOLECULE_GATES[0])
    measurements = _steps_named(job.steps, MOLECULE_MEASUREMENT_STEPS)

    assert [step.name for step in measurements] == list(MOLECULE_MEASUREMENT_STEPS), (
        "the Molecule lane must record the runtime, the toolchain, and the "
        f"operations; found {[step.name for step in measurements]}"
    )
    # The runtime probe is what the gate's own decision reads, so it must run
    # before the gate; the two records describe the gate and can only follow
    # it. Each reading is taken against the gate itself rather than against the
    # other measurements, because the probe's position is as much a part of the
    # ordering this test names as the records' is.
    probe = _steps_named(measurements, (MOLECULE_RUNTIME_PROBE,))[0]
    assert probe.index < gate.index, (
        f"{MOLECULE_RUNTIME_PROBE!r} must run before the gate whose runtime it "
        f"records; it sits at {probe.index} against the gate's {gate.index}"
    )
    records = _steps_named(measurements, MOLECULE_POST_GATE_STEPS)
    assert not [step.name for step in records if step.index < gate.index], (
        "a record ran before the gate it describes"
    )
    # The records carry `always()` because the runs worth measuring are the
    # ones that failed; the probe is allowed no condition at all because it
    # certifies the runner before the gate is trusted. Either reading is a
    # step that could keep a real result from being written.
    conditions = {step.name: step.condition for step in records}
    assert conditions == dict.fromkeys(MOLECULE_POST_GATE_STEPS, "always()"), (
        f"a record would be skipped on a failed run, losing its evidence: {conditions}"
    )
    assert probe.condition in {None, "always()"}, (
        f"a measurement could skip a run, losing its evidence: {probe.condition}"
    )


def test_molecule_setup_targets_run_before_the_gate() -> None:
    """The early setup invocation precedes the gate it front-runs.

    Running after the gate would make it dead weight: the gate reaches the same
    target itself, so a late copy would only re-sync an environment that was
    already materialized and would report nothing about the run.
    """
    job = job_by_coordinate(*MOLECULE_COORDINATE, repository_documents())
    gates = unconditional_gate_steps(job, "make test-podman")
    assert gates, (
        "the Molecule lane must run `make test-podman` as an unconditional gate "
        "for its setup step to have anything to precede"
    )
    gate_index = gates[0].index

    for target in MOLECULE_SETUP_TARGETS:
        # A whole trimmed line, not a substring: the step brackets the target
        # with timestamp lines, but `echo make molecule-dependencies` or a
        # longer target name must not count as running it.
        matching = [
            step
            for step in job.steps
            if target in (line.strip() for line in (step.run or "").splitlines())
        ]
        assert len(matching) == 1, (
            f"{target!r} must run exactly once in the Molecule lane, "
            f"found {len(matching)}"
        )
        setup = matching[0]
        # The same properties the gate is held to: an `if` could skip the step
        # and `continue-on-error` would discard its failure, and either loses
        # the fail-fast reason it exists.
        assert not setup.has_condition, (
            f"{target!r} must run unconditionally; a condition could skip the "
            f"step that fails fast, got {setup.condition!r}"
        )
        assert not setup.has_continue_on_error, (
            f"{target!r} must propagate its failure; continue-on-error would "
            "let a broken toolchain reach the scenarios"
        )
        assert setup.index < gate_index, (
            f"{target!r} must run before the gate; its whole purpose is to fail "
            "in seconds rather than after the scenarios"
        )
