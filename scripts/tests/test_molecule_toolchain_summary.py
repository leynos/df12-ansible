"""Tests for the rendered toolchain summary and the snapshot it pins.

The reporter's earlier verbs judge locks and probe environments; this module
judges what a reader of the retained job summary sees. It stays separate for the
same reason the rendering does: the command verbs need `argparse` and a live
process environment, while a summary is a pure function of the journal records
and can be exercised on its own terms.
"""

from __future__ import annotations

import json
import re
import typing as typ
from pathlib import Path

from molecule_toolchain_fixtures import (
    RequirementSets,
    write_project,
    write_project_for_this_interpreter,
)
from molecule_toolchain_report import main

if typ.TYPE_CHECKING:
    import pytest
    from syrupy.assertion import SnapshotAssertion

REPORT_ENV: typ.Final = "MOLECULE_TOOLCHAIN_REPORT"
SUMMARY_ENV: typ.Final = "MOLECULE_TOOLCHAIN_SUMMARY"
STALE_REQUIREMENTS: typ.Final = RequirementSets(
    dependencies='    "ansible-core==2.20.5",\n    "pytest",\n',
)


def test_summary_stays_quiet_without_a_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A local run with no journal rendered nothing and wrote nothing.

    The Makefile passes both destinations unconditionally, so an empty variable
    has to be a no-op rather than an argparse error: naming a destination as an
    argument would make `make molecule-toolchain` fail wherever the operator did
    not set one.
    """
    destination = tmp_path / "summary.md"
    monkeypatch.setenv(SUMMARY_ENV, str(destination))

    assert main(["summary"]) == 0, "an unset journal must not fail the render"
    assert not capsys.readouterr().out, "an unset journal must render nothing"
    assert not destination.exists(), (
        "a summary must not be written for a journal that does not exist"
    )


def _stable_summary(rendered: str, tmp_path: Path) -> str:
    """Replace the summary's host-specific readings with placeholders.

    The fingerprint and package count describe the interpreter the test suite
    happens to run under, and the project paths name a temporary directory, so
    none of them can be pinned. Replacing them is what lets the snapshot below
    pin the parts that are the contract: which sections a summary carries, in
    which order, and what each line names.

    Returns
    -------
    str
        The summary with readings and paths replaced.
    """
    text = re.sub(r"fingerprint `[0-9a-f]+`", "fingerprint `<FINGERPRINT>`", rendered)
    text = re.sub(r", \d+ packages,", ", <COUNT> packages,", text)
    return text.replace(str(tmp_path), "<PROJECT>")


def test_summary_renders_the_journal_and_creates_its_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    snapshot: SnapshotAssertion,
) -> None:
    """The summary carries both sections, and creates the directory it writes to.

    The destination is under the run's log directory, which the checkout does
    not contain, so the render has to create it. Without that the step fails
    after the scenarios have already run, and the evidence the summary carries
    is lost to the run that most needed it.

    The snapshot pins the rendered Markdown rather than probing it for a few
    substrings: a summary is what a reader of the retained log sees, so its
    headings, their order and the fields on each line are the contract. A
    stale lock must appear as ``drifted``, and a bare "no drift" summary would
    silently pass a substring check for the heading alone.
    """
    report = tmp_path / "run" / "toolchain.jsonl"
    destination = tmp_path / "run" / "nested" / "summary.md"
    monkeypatch.setenv(REPORT_ENV, str(report))
    monkeypatch.setenv(SUMMARY_ENV, str(destination))
    stale = write_project(tmp_path / "stale", requirements=STALE_REQUIREMENTS)

    main(["verify", "--project", str(stale)])
    main(["probe", "--label", "molecule", "--limit", "1", "--extra", "podman"])
    assert main(["summary"]) == 0, "a readable journal must render"

    rendered = destination.read_text(encoding="utf-8")
    assert _stable_summary(rendered, tmp_path) == snapshot, (
        "the rendered summary must match the snapshot"
    )


def test_summary_flags_a_project_probed_twice_with_different_readings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two probes of one project that resolved differently are flagged.

    The lane probes the scenario project once for its explicit setup step and
    again through the gate, and the whole point of recording both is that they
    must agree. A reader comparing two fingerprints by eye is the failure this
    flag removes, so it is asserted rather than left to the snapshot.
    """
    report = tmp_path / "divergent.jsonl"
    destination = tmp_path / "divergent.md"
    monkeypatch.setenv(REPORT_ENV, str(report))
    monkeypatch.setenv(SUMMARY_ENV, str(destination))
    project = write_project(tmp_path / "probed")

    main(["probe", "--label", "setup", "--project", str(project), "--limit", "1"])
    _rewrite_first_fingerprint(report)
    main(["probe", "--label", "gate", "--project", str(project), "--limit", "1"])
    main(["summary"])

    rendered = destination.read_text(encoding="utf-8")
    assert "**DIFFERS**" in rendered, (
        "a second probe that resolved differently must be flagged, not left "
        "for a reader to compare by eye"
    )
    assert rendered.count("**DIFFERS**") == 1, (
        "the first reading is the baseline; only the later disagreement is flagged"
    )


def test_summary_does_not_flag_the_two_projects_as_a_disagreement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two locked projects are separate resolutions and must differ.

    Comparing every probe in the journal against the first would flag the BDD
    environment permanently, and a flag that always fires is one a reader
    learns to ignore — which would take the real disagreement above with it.
    """
    report = tmp_path / "two-projects.jsonl"
    destination = tmp_path / "two-projects.md"
    monkeypatch.setenv(REPORT_ENV, str(report))
    monkeypatch.setenv(SUMMARY_ENV, str(destination))

    main([
        "probe",
        "--label",
        "molecule",
        "--project",
        str(write_project(tmp_path / "scenario")),
        "--limit",
        "1",
    ])
    main([
        "probe",
        "--label",
        "bdd",
        "--project",
        str(write_project_for_this_interpreter(tmp_path / "bdd")),
        "--limit",
        "1",
    ])
    main(["summary"])

    rendered = destination.read_text(encoding="utf-8")
    assert "**DIFFERS**" not in rendered, (
        "two distinct projects resolving differently is the expected state, "
        f"not a disagreement; rendered:\n{rendered}"
    )


def _rewrite_first_fingerprint(report: Path) -> None:
    """Make the journal's first probe read as a different resolution.

    Editing the journal rather than resolving a second environment keeps this
    test offline and deterministic: the subject is the renderer's comparison of
    two readings, not how a difference would arise.
    """
    lines = report.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["fingerprint"] = "0" * len(str(first["fingerprint"]))
    lines[0] = json.dumps(first, sort_keys=True)
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_summary_reports_an_environment_that_did_not_come_from_its_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A probe that disagrees with its lock says so in the rendered evidence.

    A coherent fingerprint is satisfiable by an environment the lock never
    described, so the summary carries the corroboration beside it rather than
    leaving it in the journal for a reader to decode.
    """
    report = tmp_path / "drift.jsonl"
    destination = tmp_path / "drift.md"
    monkeypatch.setenv(REPORT_ENV, str(report))
    monkeypatch.setenv(SUMMARY_ENV, str(destination))
    hand_installed = write_project(tmp_path / "unrelated")

    main([
        "probe",
        "--label",
        "molecule",
        "--project",
        str(hand_installed),
        "--limit",
        "1",
    ])
    main(["summary"])

    rendered = destination.read_text(encoding="utf-8")
    assert "**NOT FROM LOCK**" in rendered, (
        "an environment whose packages are absent from the lock must be named"
    )


def test_summary_writes_a_journal_that_grew_since_the_last_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second render replaces the first rather than appending to it.

    The target runs more than once per CI job: once for the explicit setup step
    and again through the gate. Appending would leave a reader with two copies
    of the same section and no way to tell which described the current state.
    """
    report = tmp_path / "toolchain.jsonl"
    destination = tmp_path / "summary.md"
    monkeypatch.setenv(REPORT_ENV, str(report))
    monkeypatch.setenv(SUMMARY_ENV, str(destination))

    main(["probe", "--label", "first", "--limit", "1"])
    main(["summary"])
    main(["probe", "--label", "second", "--limit", "1"])
    main(["summary"])

    rendered = destination.read_text(encoding="utf-8")
    assert rendered.count("### Resolved toolchain") == 1, (
        "the render must replace the file, not append a second section"
    )
    assert "`second`" in rendered, "the later render must describe the later journal"
