"""Tests for the toolchain reporter's command line and its journal output.

The reporter is the single entry point the Makefile and the CI lane call, so
what is pinned here is the contract a caller depends on: which exit status
distinguishes drift from an unreadable project, that every checked project is
judged rather than short-circuited, and that the journal is written where the
environment says and nowhere at all when it says nothing.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

from molecule_toolchain_fixtures import RequirementSets, write_project
from molecule_toolchain_report import main

if typ.TYPE_CHECKING:
    import pytest

REPORT_ENV: typ.Final = "MOLECULE_TOOLCHAIN_REPORT"
STALE_REQUIREMENTS: typ.Final = RequirementSets(
    dependencies='    "ansible-core==2.20.5",\n    "pytest",\n',
)


def _records(report: Path) -> list[dict[str, typ.Any]]:
    """Return the JSON lines a run appended to its report file."""
    return [json.loads(line) for line in report.read_text().splitlines()]


def test_verify_exit_status_distinguishes_drift_from_unreadable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drift is a verdict; an unreadable project is a different failure."""
    drifted = write_project(tmp_path / "drifted", requirements=STALE_REQUIREMENTS)

    assert main(["verify", "--project", str(tmp_path / "does-not-exist")]) == 2, (
        "an unreadable project must be reported distinctly from drift"
    )
    assert main(["verify", "--project", str(drifted)]) == 1, (
        "a lock that has drifted from its manifest must be reported as drift"
    )
    message = capsys.readouterr().err
    assert "uv lock --project" in message, (
        "the diagnostic must name the command that repairs the divergence"
    )


def test_verify_names_the_requirement_that_moved(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The diagnostic names the requirement, not merely the fact of drift.

    A bare "lock is stale" would send the reader to diff two files by hand,
    which is the work this check exists to save.
    """
    stale = write_project(tmp_path / "stale", requirements=STALE_REQUIREMENTS)

    assert main(["verify", "--project", str(stale)]) == 1, (
        "a stale lock must be reported as drift"
    )
    assert "'pytest'" in capsys.readouterr().err, (
        "the missing requirement must be named, not merely counted"
    )


def test_verify_appends_a_judgement_for_every_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each checked project contributes one record, pass or fail."""
    first = write_project(tmp_path / "one")
    second = write_project(tmp_path / "two", requirements=STALE_REQUIREMENTS)

    main(["verify", "--project", str(first), "--project", str(second)])

    report = tmp_path / "verify.jsonl"
    assert not report.exists(), "verify must not write without a destination"

    monkeypatch.setenv(REPORT_ENV, str(report))
    main(["verify", "--project", str(first), "--project", str(second)])
    judgements = _records(report)

    assert [judgement["ok"] for judgement in judgements] == [True, False], (
        "every project must be judged, including one that passes"
    )
    assert all(judgement["kind"] == "lock" for judgement in judgements), (
        "every verify record must be a lock judgement"
    )


def test_verify_records_the_drift_it_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journal carries the divergence, not just the verdict.

    The exit status stops the gate; the record is what lets a reader of the
    retained log see which requirement moved without re-running anything.
    """
    report = tmp_path / "drift.jsonl"
    monkeypatch.setenv(REPORT_ENV, str(report))
    stale = write_project(tmp_path / "stale", requirements=STALE_REQUIREMENTS)

    assert main(["verify", "--project", str(stale)]) == 1, (
        "the drift must fail the check that reports it"
    )

    (judgement,) = _records(report)
    assert judgement["ok"] is False, "the record must carry the verdict"
    assert judgement["missing"] == ["pytest"], (
        "the record must name the requirement the manifest added"
    )
    assert judgement["extra"] == [], (
        "nothing was dropped from the lock in this direction"
    )


def test_probe_refuses_a_project_directory_that_is_not_there(tmp_path: Path) -> None:
    """A probe that names a missing project is an unreadable error, not a pass."""
    missing = tmp_path / "absent"

    assert main(["probe", "--label", "molecule", "--project", str(missing)]) == 2, (
        "naming a project that is not on disk must fail rather than report nothing"
    )


def test_probe_appends_to_the_configured_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe writes one JSON line to the destination the environment names."""
    report = tmp_path / "probe.jsonl"

    assert main(["probe", "--label", "quiet", "--limit", "1"]) == 0, (
        "a probe with nothing to report must still succeed"
    )
    assert not report.exists(), "an unset destination keeps a local run quiet"

    monkeypatch.setenv(REPORT_ENV, str(report))
    assert (
        main([
            "probe",
            "--label",
            "molecule",
            "--project",
            str(write_project(tmp_path / "project")),
            "--extra",
            "podman",
            "--execute",
            "python3",
            "--limit",
            "3",
            "--",
            "python3",
            "-c",
            "print('version')",
        ])
        == 0
    ), "a probe with a readable project must succeed"

    (record,) = _records(report)
    assert record["context"] == "molecule", "the label must name the record"
    assert record["project"]["extra"] == "podman", (
        "the driver extra must be recorded beside the versions it selected"
    )
    assert record["programs"][0]["program"] == "python3", (
        "the named program must be the one reported"
    )
    assert record["command"]["stdout"] == "version", (
        "the executed command's first output line must be captured"
    )


def test_probe_appends_rather_than_replacing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each probe call adds a line, so one run can journal several commands."""
    report = tmp_path / "many.jsonl"
    monkeypatch.setenv(REPORT_ENV, str(report))

    main(["probe", "--label", "first", "--limit", "1"])
    main(["probe", "--label", "second", "--limit", "1"])

    assert [record["context"] for record in _records(report)] == ["first", "second"], (
        "the second probe must be appended, not replace the first"
    )
