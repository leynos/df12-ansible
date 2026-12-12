"""What a run's environment fingerprint must and must not carry.

The fingerprint's whole purpose is to be publishable: it travels into the run's
step summary and is retained with the logs, so the interesting failure is not
that it misses a fact but that it picks up one it should not. These tests
therefore pin both halves -- the facts a comparison needs, and the bounded set
of places those facts may come from.
"""

import json
from pathlib import Path

import ci_run_inventory as inventory
import pytest
from ci_environment_fingerprint import (
    FINGERPRINT_FIELDS,
    LOG_DIRECTORY_ENV,
    REPOSITORY_ROOT,
    UNAVAILABLE,
    collect_fingerprint,
    main,
    render_fingerprint,
)
from ci_environment_fingerprint_fixtures import (
    manifest_core_pin,
    requirements_pins,
    write_image_identity_record,
    write_recorded_run,
)
from syrupy.assertion import SnapshotAssertion

# Every variable the fingerprint publishes from. The suite clears them all
# before a case sets the handful it needs, so a case never inherits the
# developer's own shell -- and the test that proves the allowlist holds has the
# empty baseline it needs.
ALLOWED_VARIABLES = (
    "GITHUB_RUN_ID",
    "GITHUB_RUN_ATTEMPT",
    "GITHUB_WORKFLOW",
    "GITHUB_JOB",
    "RUNNER_OS",
    "RUNNER_ARCH",
    "RUNNER_ENVIRONMENT",
    "MOLECULE_JOBS",
    "MOLECULE_DRIVER",
    "PYTHON_VERSION",
    "DEFAULT_BRANCH",
)
# Variables the fingerprint reads to find the run's own records, but never
# publishes. The value is a host path, and the facts taken from it are
# published under their own names, so listing it beside the published names
# would let a case assert a fact that must never reach the summary.
UNPUBLISHED_VARIABLES = (LOG_DIRECTORY_ENV, "MOLECULE_INSTANCE_SUFFIX")
# A value no fingerprint may ever publish: it is a home directory, a
# credential and an unbounded description in one string. The name says what
# the tests assert of it rather than what it contains, because the point is
# that nothing matching it may reach the report.
NEVER_PUBLISHED = "/home/agent/secret-sauce"
SAMPLE_ENVIRONMENT = {
    "GITHUB_RUN_ID": "38210798377",
    "GITHUB_RUN_ATTEMPT": "2",
    "GITHUB_WORKFLOW": "Molecule",
    "GITHUB_JOB": "rocky10-podman",
    "RUNNER_OS": "Linux",
    "RUNNER_ARCH": "X64",
    "RUNNER_ENVIRONMENT": "ubicloud",
    "MOLECULE_JOBS": "2",
    "MOLECULE_DRIVER": "podman",
    "PYTHON_VERSION": "3.12",
    "DEFAULT_BRANCH": "main",
}


@pytest.fixture
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every variable the fingerprint may read, and several it may not."""
    for name in (*ALLOWED_VARIABLES, *UNPUBLISHED_VARIABLES):
        monkeypatch.delenv(name, raising=False)
    for name in ("HOME", "GITHUB_TOKEN", "CI_SECRET"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def sample_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set the variables the workflow supplies on a scenario-gate run."""
    for name, value in SAMPLE_ENVIRONMENT.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def recorded_run(tmp_path: Path) -> Path:
    """Write the retained records a completed gate run leaves behind."""
    return write_recorded_run(tmp_path)


@pytest.fixture
def published_run(
    clean_environment: None, sample_environment: None, recorded_run: Path
) -> Path:
    """Provide a run with the lane's variables set and its records written.

    A case that snapshots the whole published section needs all three, and
    taking them as one fixture keeps the case's signature to what it varies
    rather than to how the run is assembled.
    """
    write_image_identity_record(recorded_run, inventory.scenario_images() or ())
    return recorded_run


def test_every_published_field_is_present_even_when_unmeasured(
    clean_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unreadable fact must be a value, not an absent key.

    A comparison reads the same field names from two runs. A fingerprint that
    dropped what it could not read would make a missing fact look like a fact
    that was never asked for.
    """
    monkeypatch.chdir(REPOSITORY_ROOT)
    fingerprint = collect_fingerprint()

    assert sorted(fingerprint) == sorted(FINGERPRINT_FIELDS), (
        "the fingerprint must carry every published field"
    )
    assert fingerprint["run_id"] == UNAVAILABLE, (
        "an unset variable must read as unavailable rather than as empty"
    )
    assert fingerprint["worker_limit"] == UNAVAILABLE, (
        "a run without a worker bound must not report one"
    )


def test_a_blank_variable_is_unmeasured_rather_than_empty(
    clean_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A variable set to nothing must not publish an empty value.

    A workflow that leaves an input blank has supplied no fact, and `''` would
    let a comparison read it as a measured empty one.
    """
    monkeypatch.setenv("MOLECULE_JOBS", "   ")
    fingerprint = collect_fingerprint()

    assert fingerprint["worker_limit"] == UNAVAILABLE, (
        "whitespace is not a worker bound"
    )


def test_the_workflow_variables_are_published_verbatim(
    clean_environment: None, sample_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every fact the workflow supplies must reach the fingerprint unchanged."""
    monkeypatch.chdir(REPOSITORY_ROOT)
    fingerprint = collect_fingerprint()
    expected = {
        "run_id": "38210798377",
        "run_attempt": "2",
        "workflow": "Molecule",
        "job": "rocky10-podman",
        "runner_os": "Linux",
        "runner_arch": "X64",
        "runner_environment": "ubicloud",
        "worker_limit": "2",
        "molecule_driver": "podman",
        "ansible_core_pin": manifest_core_pin(),
        "python_version_pin": "3.12",
        "default_branch": "main",
    }

    assert {name: fingerprint[name] for name in expected} == expected, (
        "the fingerprint must publish what the workflow supplied"
    )


def test_no_ambient_variable_can_reach_the_fingerprint(
    clean_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A variable nobody allowed must not appear anywhere in the report.

    The fingerprint is published, so the test is not that a particular
    variable is filtered but that no value of any unlisted variable can reach
    the rendered summary at all.
    """
    monkeypatch.setenv("HOME", NEVER_PUBLISHED)
    monkeypatch.setenv("GITHUB_TOKEN", NEVER_PUBLISHED)
    monkeypatch.setenv("CI_SECRET", NEVER_PUBLISHED)
    report = render_fingerprint(collect_fingerprint())

    assert NEVER_PUBLISHED not in report, (
        "a home directory, a credential or an arbitrary value must never be "
        "published in the run's summary"
    )


def test_the_pins_come_from_the_repository_requirements() -> None:
    """The collection pins must be the ones the gate installs.

    The task-profiling callback is a collection plugin, so two runs that
    resolved different collections measured with different instruments. The
    fingerprint has to name the versions, not merely that some exist.
    """
    fingerprint = collect_fingerprint()
    pins = fingerprint["collection_pins"]

    assert isinstance(pins, dict), (
        "the pins must be published as a mapping of collection name to version, "
        "so a reader can look one up rather than parse a rendered string"
    )
    assert pins["ansible.posix"] == requirements_pins()["ansible.posix"], (
        "the fingerprint must carry the pinned version of the collection the "
        "callback comes from"
    )


def test_an_unreadable_requirements_file_is_reported_not_guessed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A requirements file that cannot be read must not produce guesses.

    The pins decide comparability, so a fingerprint that silently omitted them
    would let two incomparable runs be compared as if they were.
    """
    monkeypatch.setattr(inventory, "REQUIREMENTS_PATH", tmp_path / "absent.yml")
    fingerprint = collect_fingerprint()

    assert fingerprint["collection_pins"] == {UNAVAILABLE: UNAVAILABLE}, (
        "unreadable pins must be reported as unavailable"
    )


def test_the_published_section_keeps_its_shape(
    published_run: Path,
    monkeypatch: pytest.MonkeyPatch,
    snapshot: SnapshotAssertion,
) -> None:
    """The published section must stay the shape a comparison reads.

    A reader compares two runs' sections line by line, so which fields appear,
    and in what order, is the contract the snapshot pins. Every value is
    replaced first: the run identity, executed versions and collection
    versions are asserted by the cases that own them, and the pins and images
    are checked against their readers here, so no version bump or new run can
    fail a case about the section's shape.
    """
    monkeypatch.chdir(REPOSITORY_ROOT)
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(published_run))
    fingerprint = collect_fingerprint()
    assert fingerprint["collection_pins"] == requirements_pins(), (
        "the fingerprint must publish the repository's collection pins"
    )
    assert fingerprint["scenario_images"] == list(inventory.scenario_images() or ()), (
        "the fingerprint must publish the scenario tree's images in order"
    )
    report = render_fingerprint({field: f"<{field}>" for field in fingerprint})

    assert report == snapshot, "the fingerprint section must keep its shape"


def test_the_summary_is_appended_not_truncated(tmp_path: Path) -> None:
    """Publishing must add to the run's summary rather than replace it.

    Several steps publish to the same file, so a fingerprint that opened it
    for writing would erase every earlier step's observation.
    """
    summary = tmp_path / "summary.md"
    summary.write_text("### Earlier step\n\n")
    status = main(["--summary", str(summary)])

    assert status == 0, "publishing a fingerprint must not fail the run"
    assert summary.read_text().startswith("### Earlier step"), (
        "the fingerprint must not truncate the run's summary"
    )
    assert "### Molecule environment fingerprint" in summary.read_text(), (
        "the fingerprint must be appended to the run's summary"
    )


def test_the_fingerprint_file_is_written_where_the_logs_are(tmp_path: Path) -> None:
    """The machine-readable copy must land beside the retained logs.

    The run's summary scrolls away; the retained directory does not, so a
    comparison made later reads the file rather than the summary page.
    """
    destination = tmp_path / "nested" / "environment-fingerprint.json"
    status = main(["--output", str(destination)])

    assert status == 0, "writing the fingerprint must not fail the run"
    document = json.loads(destination.read_text())
    assert sorted(document) == sorted(FINGERPRINT_FIELDS), (
        "the retained file must carry the same fields as the report"
    )


def test_an_unwritable_destination_reports_without_failing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A reporting failure must not become the run's status.

    The workflow runs this step on `if: always()`, immediately after a gate
    that may have failed. If a broken path here could fail the step, it would
    stand in for -- and mask -- the gate's own result. The destination is an
    existing directory, so the parent exists and the failure is the write.
    """
    status = main(["--output", str(tmp_path)])

    assert status == 0, "an unwritable destination must not change the exit status"
    assert "error:" in capsys.readouterr().err, (
        "the failed write must be reported rather than swallowed"
    )


def test_the_pins_do_not_depend_on_the_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The requirements file must be resolved from the repository root.

    The reporting step runs from wherever the workflow invoked Make, so a
    fingerprint that resolved its pins relative to the working directory would
    report the pins of the wrong tree -- or of no tree at all.
    """
    expected = requirements_pins()
    monkeypatch.chdir(tmp_path)
    pins = collect_fingerprint()["collection_pins"]

    assert pins == expected, (
        "the pins must come from the repository, not the working directory"
    )


def test_the_commit_does_not_depend_on_the_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The commit must describe the tree the pins came from.

    The two facts are only comparable together: the commit says which revision
    ran and the pins say which collections it used. A commit read from the
    working directory reports the revision of whatever tree the step happened
    to be in -- another work tree reports its own commit, and a directory
    outside any tree reports nothing at all. Either way a comparison would
    read a changed collection pin as an unchanged one.
    """
    monkeypatch.chdir(REPOSITORY_ROOT)
    expected = collect_fingerprint()["commit"]
    monkeypatch.chdir(tmp_path)
    elsewhere = collect_fingerprint()["commit"]

    assert expected != UNAVAILABLE, (
        "the suite must run inside a work tree, or this test proves nothing"
    )
    assert elsewhere == expected, (
        "the commit must be resolved from the repository root, not the working "
        f"directory; it resolves to {elsewhere!r} outside the tree"
    )


def test_only_allowlisted_values_can_reach_the_fingerprint(
    clean_environment: None, sample_environment: None
) -> None:
    """Only the listed variables may reach the fingerprint.

    Every allowed variable is set to a value naming itself, so the rendered
    report can be searched for each one. The check is written against the
    module's own output rather than against a list kept here, so a variable
    read without being declared would show up as a published value.
    """
    report = render_fingerprint(collect_fingerprint())
    published = {name for name, value in SAMPLE_ENVIRONMENT.items() if value in report}

    assert published <= set(ALLOWED_VARIABLES), (
        "a variable outside the allowlist reached the published fingerprint"
    )
    assert published == set(ALLOWED_VARIABLES), (
        "every allowed variable the workflow supplies must be published"
    )


def test_the_log_directory_is_read_but_never_published(
    clean_environment: None, recorded_run: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The records are read from the run's directory; the directory stays out.

    The variable names a path on the runner, which is exactly the class of fact
    the fingerprint refuses to publish. The facts taken from the records reach
    the report under their own names instead, so a case must be able to tell
    the two apart: reading the directory is required, publishing it is not.
    """
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(recorded_run))
    fingerprint = collect_fingerprint()
    report = render_fingerprint(fingerprint)

    assert fingerprint["runner_class"] != UNAVAILABLE, (
        "the runtime record must have been read for this assertion to mean anything"
    )
    assert str(recorded_run) not in report, (
        "the run's log directory must not be published"
    )
    assert LOG_DIRECTORY_ENV not in report, (
        "the variable name itself is not a published fact"
    )
