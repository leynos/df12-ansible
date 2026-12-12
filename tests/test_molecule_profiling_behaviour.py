"""Prove the task-profile seam produces timings, by running Molecule.

Issue #287 enables ``ansible.posix.profile_tasks`` through Molecule's
``provisioner.config_options.defaults``. Asserting that the key is present in
26 ``molecule.yml`` files certifies almost nothing: the seam is only real if
the scenario scheduler runs the scenario, Molecule renders the key into
``ansible.cfg``, Ansible resolves the plugin through it, and the callback's
own output reaches the log the scheduler retains.

These tests therefore drive one real scheduler run of the disposable scenario
in ``tests/fixtures/molecule_profiling`` through
``scripts/molecule_scenario_runner.py`` -- the same entry point, log naming and
environment the container gate uses -- and then read the log it wrote. The
scenario runs against the localhost under the default driver with
``managed: false``, so it needs no container runtime and no network. Its
``HOME``, state, caches, logs and temporary files all live under ``tmp_path``,
and its only collection source is the installed ``ansible.posix`` tree, so no
run of this suite can touch a developer's services, containers, or
``~/.ansible`` state. The separate ``make test-molecule-profiling`` target
supplies the uv-managed Molecule runner, which is what makes the assertions
here impossible under a bare ``make test``.

What the run itself needs -- the copied role, the generated Makefile, the
environment and the scheduler subprocess -- lives in
:mod:`molecule_profiling_fixture`. The readings that need no run at all live in
:mod:`test_molecule_profiling_transcripts`. That leaves this module owning the
runner-dependent fixtures and the assertions about what a real run left behind,
which is exactly what the guard in :mod:`test_molecule_profiling_contract`
holds to account. See ``docs/developers-guide.md``, "Profiling Molecule
scenarios".
"""

from __future__ import annotations

import os
import re
import sys
import typing as typ
from pathlib import Path

import pytest
from molecule_profiling_fixture import (
    CLEANUP_TARGET,
    ROLE_NAME,
    RUN_SUFFIX,
    SCENARIO,
    SCENARIO_TARGET,
    FixtureTree,
    build_fixture,
    configuration_dump,
    run_scheduler,
)
from profiling_verification import (
    assert_actions_are_clocked,
    assert_callback_enabled,
    assert_cleanup_still_ran,
    assert_failure_is_visible,
    callback_names,
)

REPO_ROOT: typ.Final = Path(__file__).resolve().parents[1]
SCRIPTS_DIRECTORY: typ.Final = REPO_ROOT / "scripts"

# The reader is a script rather than an installed package, so the suite reaches
# it through the same directory ``scripts/tests/conftest.py`` adds for its own
# tests.
if str(SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIRECTORY))

from molecule_profile_parser import (  # ruff: ignore[module-import-not-at-top-of-file] - path set above.
    parse_scenario_log,
)

MOLECULE_RUN_VARIABLE: typ.Final = "MOLECULE_PROFILING_RUN"
SECONDS_PATTERN: typ.Final = re.compile(r"(?P<seconds>\d+\.\d+)s")
REPEATED_TASK: typ.Final = f"{ROLE_NAME} : Render the marker file"
# The SUT is a scheduler of real child processes, and the runner is the
# uv-managed Molecule the container gate installs rather than the interpreter
# `make test` runs under. Each test that starts a subprocess calls ``_runner``
# first, so the Podman-free `make test` gate collects the module and skips it,
# while `make test-molecule-profiling` -- which sets the variable -- runs every
# test.
profiling_runner = pytest.mark.skipif(
    not os.environ.get(MOLECULE_RUN_VARIABLE),
    reason=(
        f"{MOLECULE_RUN_VARIABLE} must name the uv-managed Molecule runner; "
        "run this suite through `make test-molecule-profiling`"
    ),
)


def _runner() -> str:
    """Return the uv-managed Molecule runner the gate supplies.

    Every entry point that starts a Molecule run reads this first, so the
    decision about whether a run is possible is made in exactly one place and
    the contract guard can follow it from here to the fixtures that need it.

    Returns
    -------
    str
        The command prefix a fixture target runs, ending with the program.
    """
    runner = os.environ.get(MOLECULE_RUN_VARIABLE)
    assert runner, (
        f"{MOLECULE_RUN_VARIABLE} must name the uv-managed Molecule runner; "
        "run this suite through `make test-molecule-profiling`"
    )
    return runner


def _build_run(tmp_path: Path, *, fail: bool) -> FixtureTree:
    """Build the fixture scenario and run it, requiring the status it must give.

    The expected outcome is read from *fail* rather than assumed: the profiled
    run has to exit zero, and a run whose role fails has to say so.

    Returns
    -------
    FixtureTree
        The copied role, the directories the run used, and its log.
    """
    tree = build_fixture(tmp_path, runner=_runner(), fail=fail)
    status = run_scheduler(
        tree, runner=_runner(), target=SCENARIO_TARGET, run_suffix=RUN_SUFFIX
    )
    if fail:
        assert status != 0, (
            f"the failing fixture must report a non-zero exit status; it "
            f"exited {status}"
        )
    else:
        assert status == 0, (
            f"the profiling fixture must succeed; exit status {status}\n"
            f"{(tree.log_directory / 'suite.out').read_text(encoding='utf-8')}"
        )
    return tree


@pytest.fixture(scope="module")
def profiled_run(tmp_path_factory: pytest.TempPathFactory) -> FixtureTree:
    """Run the fixture scenario once and return what it wrote.

    Returns
    -------
    FixtureTree
        The copied role, the directories the run used, and its log.
    """
    return _build_run(tmp_path_factory.mktemp("molecule-profiling"), fail=False)


@pytest.fixture(scope="module")
def failed_run(tmp_path_factory: pytest.TempPathFactory) -> FixtureTree:
    """Run a scenario whose role fails, and return what it wrote.

    Returns
    -------
    FixtureTree
        The copied role, the directories the run used, and its log.
    """
    return _build_run(tmp_path_factory.mktemp("molecule-profiling-failure"), fail=True)


@profiling_runner
def test_generated_configuration_enables_the_callback(
    profiled_run: FixtureTree,
) -> None:
    """The seam must render the callback into the generated ``ansible.cfg``.

    This is the reading that separates a supported configuration key from a
    key Molecule accepts and ignores.
    """
    generated = profiled_run.generated_config()

    assert "callbacks_enabled" in generated, (
        "Molecule must render callbacks_enabled into the scenario's ansible.cfg"
    )
    assert "ansible.posix.profile_tasks" in generated, (
        "the generated ansible.cfg must name the profile_tasks callback"
    )


@profiling_runner
def test_resolved_configuration_enables_the_callback(profiled_run: FixtureTree) -> None:
    """Ansible must resolve the callback from that configuration.

    A configuration file that names a callback Ansible will not load is a
    different failure from a file that never named it, and only the resolved
    dump tells the two apart.
    """
    names = callback_names(
        configuration_dump(profiled_run), profiled_run.generated_config()
    )

    assert_callback_enabled(names)


@profiling_runner
def test_the_scheduler_retains_the_log_under_its_bounded_name(
    profiled_run: FixtureTree,
) -> None:
    """The timing evidence must reach the log the gate retains.

    The scheduler, not Molecule, owns the log name, so this reading is what
    ties the callback's output to the file a CI job prints and uploads.
    """
    log_path = profiled_run.log_path()

    assert log_path.is_file(), (
        f"the scheduler must retain {SCENARIO_TARGET} as {log_path}"
    )
    assert log_path.name == f"{SCENARIO_TARGET}.log", (
        "the retained log must be named after the bounded target"
    )
    assert "TASKS RECAP" in profiled_run.transcript(), (
        "the retained log must carry the callback's own summary"
    )


@profiling_runner
def test_every_task_is_clocked(profiled_run: FixtureTree) -> None:
    """Converge and verify must each clock every task that ran.

    The transcript is the evidence the issue asks for, so the durations are
    read rather than the presence of the callback's banner: a callback that
    loaded but never ran leaves the task banners unclosed.
    """
    profile = parse_scenario_log(profiled_run.transcript())

    assert profile.scenario == SCENARIO, (
        f"the log must name the scenario it ran; it named {profile.scenario!r}"
    )
    assert_actions_are_clocked(profile)
    measured = {
        action.action for action in profile.actions if action.measured_seconds > 0
    }

    assert measured >= {"converge", "verify"}, (
        "converge and verify must both contribute measured task durations; "
        f"the actions with any were {sorted(measured)}"
    )


@profiling_runner
def test_transcript_keeps_task_identity_and_order(profiled_run: FixtureTree) -> None:
    """The transcript must name tasks, repeat names and cover both plays.

    A parameterised filename and a duration alone would carry no evidence of
    what was measured, so the repeated name is asserted because it is the case
    a positionally-keyed summary would misattribute.
    """
    profile = parse_scenario_log(profiled_run.transcript())
    tasks = [task for action in profile.actions for task in action.tasks]
    repeated = [task for task in tasks if task.name == REPEATED_TASK]

    # The role is applied twice in converge's two plays and once in verify, so
    # the same banner is raised three times across the scenario's invocations.
    assert len(repeated) == 3, (
        f"the fixture raises {REPEATED_TASK!r} twice in converge and once in "
        f"verify; the log named it {len(repeated)} times"
    )
    # Ordinals are positions within one action's playbook run, so the repeated
    # banner has to be told apart from its twin by the action that raised it.
    # Two actions numbering their own first task ``0`` is expected; one action
    # doing so twice would key two durations to the same task.
    for action in profile.actions:
        within = [task for task in action.tasks if task.name == REPEATED_TASK]
        assert len({task.ordinal for task in within}) == len(within), (
            f"{action.action} raised {REPEATED_TASK!r} more than once at the same "
            "ordinal, so its duration cannot be keyed to it"
        )
    assert sum(task.is_handler for task in tasks) == 3, (
        "the fixture notifies its handler once per play, and a handler's "
        f"banner differs from a task's; the log carried {[task.name for task in tasks]}"
    )


@profiling_runner
def test_the_retained_log_holds_every_action(profiled_run: FixtureTree) -> None:
    """One scenario retains one log, holding every action it ran.

    The parser reads a scenario's actions out of the single log the scheduler
    names; a reader that expected an action to have a file of its own would
    have nothing to read.
    """
    stdout = profiled_run.transcript()
    actions = {action.action for action in parse_scenario_log(stdout).actions}

    # The log names each action in one of two renderings -- `scenario ➜ action:`
    # with markup, `[scenario > action]` without it -- so the reading goes
    # through the parser both renderings are tested against rather than
    # matching either one's punctuation.
    for action in ("dependency", "syntax", "converge", "verify"):
        assert action in actions, f"the retained log must show the {action} action ran"
    assert "SCENARIO RECAP" in stdout, (
        "the retained log must carry Molecule's own end-of-scenario recap"
    )


@profiling_runner
def test_failed_run_keeps_failure_and_cleanup(failed_run: FixtureTree) -> None:
    """A failed scenario must report the failure and still tear down.

    Retaining profiling evidence is only acceptable if it costs nothing the
    gate already had: the failure status, its transcript and the cleanup
    action must all survive. The scheduler owns that cleanup, because the
    scenario target deliberately does not, so the log has to show the
    scheduler running the matching destroy target after the failure.
    """
    stdout = failed_run.transcript()

    assert_failure_is_visible(stdout)
    assert_cleanup_still_ran(stdout)
    assert f"Explicit cleanup: {CLEANUP_TARGET}" in stdout, (
        "the scheduler must record the cleanup it ran on the failure's behalf"
    )


@profiling_runner
def test_summary_lists_every_measured_task(profiled_run: FixtureTree) -> None:
    """The callback's summary must retain every task the fixture runs.

    The parser reads the summary to tell a truncated one from a complete one,
    so a run whose summary silently kept only the twenty slowest tasks would
    leave the rest unmeasured without saying so.
    """
    profile = parse_scenario_log(profiled_run.transcript())
    clocked = [action for action in profile.actions if action.tasks]

    assert clocked, "the run must have clocked at least one action"
    for action in clocked:
        assert not action.is_summary_truncated, (
            f"{action.action} ran {len(action.tasks)} tasks but its summary "
            f"listed {action.summary_rows}; the fixture raises the output "
            "limit so the summary is never truncated"
        )

    summary = profiled_run.transcript().split("TASKS RECAP", 1)[1]
    rows = sum(
        1 for line in summary.splitlines() if SECONDS_PATTERN.search(line) is not None
    )

    assert rows >= 4, (
        f"the summary must cover the fixture's tasks; it listed {rows} durations"
    )
