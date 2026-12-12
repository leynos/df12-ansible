"""What a retained transcript must read as, without running Molecule.

These readings need no Molecule invocation: they read the samples captured
from real runs, and the empty log, so they are the part of the profiling
evidence a bare ``make test`` can check. They live apart from
:mod:`test_molecule_profiling_behaviour`, which owns the subprocess and the
runner-dependent fixtures and is held to account for them by the contract
guard in :mod:`test_molecule_profiling_contract`.

The samples are records of the runs that produced them, so they are the
evidence that the reader agrees with ``ansible.posix.profile_tasks`` rather
than only with the logs a test wrote. See ``docs/developers-guide.md``,
"Profiling Molecule scenarios".
"""

from __future__ import annotations

import sys
import typing as typ
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML has no type information.
from profiling_verification import assert_incomplete_run_is_marked, callback_names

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

FIXTURE_ROOT: typ.Final = REPO_ROOT / "tests" / "fixtures" / "molecule_profiling"
CASES_ROOT: typ.Final = FIXTURE_ROOT / "cases"
ROLE_NAME: typ.Final = "ordinary"
SCENARIO: typ.Final = "rocky10"
DRIVER: typ.Final = "default"


def test_empty_log_is_not_a_measurement() -> None:
    """A scenario with no log must yield no readings.

    This is the reading the report depends on to say "unavailable" rather
    than zero for a scenario that never produced timing evidence.
    """
    profile = parse_scenario_log("")

    assert not profile.actions, "an empty transcript must not yield an action"
    assert profile.measured_seconds == 0, (
        "an empty transcript must not report a measured duration"
    )
    assert profile.unmeasured_seconds is None, (
        "an empty transcript must withhold unattributed time rather than "
        "report it as nothing"
    )


RECORDED_CASES: typ.Final[tuple[str, ...]] = tuple(
    path.name for path in sorted(CASES_ROOT.glob("*.stdout"))
)


@pytest.mark.parametrize("case", RECORDED_CASES)
def test_recorded_transcripts_read_as_their_own_actions(case: str) -> None:
    """The retained samples must document one action matrix each.

    These samples are the logs the parser's own tests and the CI summary are
    written against, so a sample that stops matching the callback's output is
    a defect in the evidence rather than only in a fixture. Each is read here
    as the action matrix a comparison consumes, and the samples include both the boxed shape a developer's shell produces and the plain
    shape retained by CI, so they are read through the parser that handles both.
    """
    transcript = (CASES_ROOT / case).read_text(encoding="utf-8")
    profile = parse_scenario_log(transcript)

    assert profile.scenario == SCENARIO, (
        f"{case} must name the scenario it recorded; it named {profile.scenario!r}"
    )
    assert profile.actions, f"{case} must be readable as at least one action"
    if case.endswith("incomplete.stdout"):
        assert_incomplete_run_is_marked(transcript)
        assert not profile.actions[-1].is_complete, (
            "the interrupted sample's last action must not read as complete"
        )
        assert profile.unmeasured_seconds is None, (
            "an interrupted run must withhold unattributed time rather than "
            "report its unmeasured tasks as overhead"
        )
        return
    for action in profile.actions:
        if not action.tasks:
            continue
        assert action.is_complete, (
            f"{case} must close {action.action} with the callback's summary"
        )
        assert all(task.seconds is not None for task in action.tasks), (
            f"{case} clocked {action.action} without all of its tasks: "
            f"{[(task.name, task.seconds) for task in action.tasks]}"
        )


def test_snapshot_inputs_are_scenario_shaped() -> None:
    """The fixture's scenario must stay a disposable localhost scenario.

    Editing the fixture into a container-backed or collection-installed
    scenario would make the suite slow, non-hermetic, and no longer a
    demonstration of the seam the gate uses.
    """
    configuration = yaml.safe_load(
        (
            FIXTURE_ROOT / "roles" / ROLE_NAME / "molecule" / SCENARIO / "molecule.yml"
        ).read_text(encoding="utf-8")
    )

    assert configuration["driver"]["name"] == DRIVER, (
        "the fixture must keep the default driver so it needs no container runtime"
    )
    assert configuration["driver"]["options"]["managed"] is False, (
        "the fixture must declare its platform unmanaged"
    )
    assert configuration["platforms"][0]["groups"] == ["profiling_probe"], (
        "the fixture platform must stay in its own group"
    )
    assert not configuration["platforms"][0].get("image"), (
        "a managed image would make the fixture need a container runtime"
    )
    assert (
        configuration["provisioner"]["config_options"]["defaults"]["callbacks_enabled"]
        == "ansible.posix.profile_tasks"
    ), "the fixture must enable the callback through the seam under test"


@pytest.mark.parametrize(
    ("dump", "config", "expected"),
    [
        (
            "CALLBACKS_ENABLED(/tmp/ansible.cfg) = ['ansible.posix.profile_tasks']",
            "",
            (),
        ),
        ("", "callbacks_enabled = ansible.posix.profile_tasks", ()),
        (
            "CALLBACKS_ENABLED(/tmp/ansible.cfg) = ['ansible.posix.profile_tasks']",
            "callbacks_enabled = ansible.posix.profile_tasks",
            ("ansible.posix.profile_tasks",),
        ),
        ("", "", ()),
    ],
)
def test_callback_names_require_agreement(
    dump: str, config: str, expected: tuple[str, ...]
) -> None:
    """Both the resolved and generated configurations must name a callback."""
    assert callback_names(dump, config) == expected, (
        "a callback must be reported only when both sources name it"
    )


def test_recorded_failure_matches_current_failing_role() -> None:
    """The real failure capture must contain the fixture's deliberate failure."""
    transcript = (CASES_ROOT / "ordinary.failure.stdout").read_text(encoding="utf-8")
    assert "the profiling fixture fails on purpose" in transcript, (
        "the failure capture must contain the current fixture role failure"
    )
