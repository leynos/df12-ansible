"""Contract tests for CI runner placement and job ceilings in the public tree.

Every public lane takes its runner from one reviewed expression: the GitHub-
hosted label by default, a repository variable when a repository sets one, and
never the variable for a fork's pull request, which cannot obtain a private
runner (ADR 0025 decision D4). The placement is pinned by coordinate, and the
coordinate sets are compared in both directions: a guard that only iterates the
pinned coordinates never examines a job nobody listed, so a new lane could carry
any placement at all and satisfy every assertion. The private lanes that keep
their paid runners are pinned in ``tests/site/test_site_workflows.py``.

See docs/developers-guide.md, "Continuous integration", for the shapes, the
sizing evidence behind each ceiling, and the deliberate exceptions.
"""

from __future__ import annotations

import typing as typ

import pytest
from ci_workflow_jobs import JobRecord, job_by_coordinate, job_records
from ci_workflow_placement import (
    REVIEWED_PUBLIC_ARM,
    REVIEWED_PUBLIC_DEFAULT,
    REVIEWED_PUBLIC_GUARD,
    REVIEWED_PUBLIC_RUNNER_CLASS,
)
from ci_workflow_reader import repository_documents, repository_workflow_texts

# The step that writes the runner class into the retained record, by name.
RECORDING_STEP: typ.Final = "Verify rootless Podman"

# Each pinned placement is the triple a contract judges: the guard, as text, the
# variable arm, and the literal labels. The reviewed expression is the only
# public placement, so every public job carries the same triple.
REVIEWED_PLACEMENT: typ.Final = (
    REVIEWED_PUBLIC_GUARD,
    REVIEWED_PUBLIC_ARM,
    (REVIEWED_PUBLIC_DEFAULT,),
)

# Every job in the public tree, with the placement it must carry. Adding a lane
# without adding it here fails `test_every_job_is_pinned_by_coordinate`.
EXPECTED_PLACEMENT: typ.Final = {
    ("lint-test.yml", "lint-test"): REVIEWED_PLACEMENT,
    ("molecule.yml", "select"): REVIEWED_PLACEMENT,
    ("molecule.yml", "rocky10-podman"): REVIEWED_PLACEMENT,
}

# Ceilings sized from run history and recorded in the developers' guide. The
# values are pinned, not merely their ordering, because a ceiling can drift to
# a number nobody chose while every comparison still passes.
EXPECTED_CEILING_MINUTES: typ.Final = {
    ("lint-test.yml", "lint-test"): 60,
    ("molecule.yml", "select"): 10,
    ("molecule.yml", "rocky10-podman"): 120,
}

# Prohibited runner families. These are prohibitions, so a substring reading is
# the safe direction: a neutered or renamed label still leaves its text behind.
# A paid runner is a prohibition here too, because the public repository has no
# such account.
FOREIGN_RUNNER_FRAGMENTS: typ.Final = (
    "windows",
    "macos",
    "self-hosted",
    "ubicloud",
)


def _case_id(value: object) -> str:
    """Render one parametrized case identifier."""
    if isinstance(value, tuple):
        return "-".join(str(item) for item in value)
    return str(value)


def _record_by_coordinate() -> dict[tuple[str, str], JobRecord]:
    """Return every parsed job keyed by its ``(workflow, job id)`` coordinate."""
    records = job_records(repository_documents())
    keyed = {record.coordinate: record for record in records}
    assert len(keyed) == len(records), "job coordinates must be unique"
    return keyed


def test_every_job_is_pinned_by_coordinate() -> None:
    """The pinned coordinates and the tree's jobs must be the same set."""
    observed = set(_record_by_coordinate())
    expected = set(EXPECTED_PLACEMENT)
    assert observed == expected, (
        "runner placement is pinned per job; unpinned jobs "
        f"{sorted(observed - expected)} and stale pins "
        f"{sorted(expected - observed)} must be reconciled"
    )


@pytest.mark.parametrize(
    ("coordinate", "placement"),
    sorted(EXPECTED_PLACEMENT.items()),
    ids=_case_id,
)
def test_job_carries_exactly_the_reviewed_placement(
    coordinate: tuple[str, str],
    placement: tuple[str | None, str | None, tuple[str, ...]],
) -> None:
    """Each job declares the reviewed guard, variable arm and default label.

    Equality, not containment: a list reading lets a second label ride along,
    and a labels-only reading accepts any guard at all.
    """
    record = _record_by_coordinate()[coordinate]
    observed = (record.placement.guard, record.placement.arm, record.placement.labels)
    assert observed == placement, (
        f"{record.workflow}:{record.job_id} must be placed as {placement}, "
        f"got {observed}"
    )


def foreign_runner_fragments(texts: dict[str, str]) -> list[tuple[str, str]]:
    """Return each public workflow line that names a prohibited runner family.

    Scans the raw text, comments included, so a foreign label cannot ride in
    a comment or a key the parser never reads.

    Parameters
    ----------
    texts : dict[str, str]
        Workflow text keyed by file name.

    Returns
    -------
    list[tuple[str, str]]
        ``(file name, line)`` for every line containing a fragment; empty when
        the tree is clean.
    """
    return [
        (name, line.strip())
        for name, text in texts.items()
        for line in text.splitlines()
        if any(fragment in line.lower() for fragment in FOREIGN_RUNNER_FRAGMENTS)
    ]


def test_no_public_workflow_names_a_foreign_runner_family() -> None:
    """No public workflow mentions a Windows, macOS, paid or self-hosted runner."""
    offenders = foreign_runner_fragments(dict(repository_workflow_texts()))
    assert not offenders, (
        f"the public repository has only GitHub-hosted Linux lanes; found {offenders}"
    )


@pytest.mark.parametrize(
    "line",
    [
        "    runs-on: ubicloud-standard-2",
        "    runs-on: self-hosted",
        "    runs-on: macos-latest",
        "    runs-on: windows-2022",
        "    # a comment naming a Windows runner",
    ],
)
def test_a_planted_foreign_family_is_reported(line: str) -> None:
    """A foreign family is reported, including in a comment that parsing drops."""
    assert foreign_runner_fragments({"planted.yml": f"jobs:\n{line}\n"}), (
        f"{line!r} must be reported, or the foreign-family check passes vacuously"
    )


def test_no_public_runs_on_reads_a_secret() -> None:
    """No public job chooses its runner from a secret."""
    offenders = [
        record.coordinate
        for record in job_records(repository_documents())
        if "secrets." in (record.placement.declaration or "")
    ]
    assert not offenders, f"public runs-on must not read a secret: {offenders}"


@pytest.mark.parametrize(
    ("coordinate", "minutes"),
    sorted(EXPECTED_CEILING_MINUTES.items()),
    ids=_case_id,
)
def test_job_declares_its_reviewed_ceiling(
    coordinate: tuple[str, str], minutes: int
) -> None:
    """Each job carries the exact ceiling the guide records.

    A hung job bills until something stops it, and a ceiling equal to the work
    it contains cancels the run at the moment the overrun becomes interesting,
    discarding the log that explains it.
    """
    record = _record_by_coordinate()[coordinate]
    assert record.timeout_minutes == minutes, (
        f"{record.workflow}:{record.job_id} must set timeout-minutes: {minutes}, "
        f"got {record.timeout_minutes!r}"
    )


def test_every_job_has_a_ceiling() -> None:
    """Every job declares a ceiling, pinned or not.

    The pinned table above is keyed by coordinate; this reads the tree instead,
    so a new lane cannot inherit GitHub's six-hour default merely by being
    absent from a list.
    """
    unbounded = [
        record.coordinate
        for record in job_records(repository_documents())
        if not isinstance(record.timeout_minutes, int)
    ]
    assert not unbounded, f"jobs without timeout-minutes: {unbounded}"


def test_the_recorded_runner_class_follows_the_placement() -> None:
    """The step that records the runner class names the placement the job took.

    The record is compared against the measurement that justified the policy,
    so the class it names must be the same expression that places the job, not
    a constant that stays true after the placement moves.
    """
    documents = repository_documents()
    step = next(
        step
        for step in job_by_coordinate("molecule.yml", "rocky10-podman", documents).steps
        if step.name == RECORDING_STEP
    )
    assert step.env_values.get("CI_RUNNER_CLASS") == REVIEWED_PUBLIC_RUNNER_CLASS, (
        f"{RECORDING_STEP!r} must record the placement taken: "
        f"{REVIEWED_PUBLIC_RUNNER_CLASS}"
    )
