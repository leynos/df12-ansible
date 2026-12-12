"""Tests for the shared step-summary publisher.

Two kinds of caller publish through it. The CI helper scripts append a fenced
figure and let a publication failure propagate as a typed error; the Molecule
profiling commands append Markdown they rendered themselves and run after a
gate whose exit status they must never replace, so their failure is returned.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import ci_step_summary
import pytest
from ci_step_summary import (
    STEP_SUMMARY_ENV,
    ReportPublicationError,
    append_markdown_summary,
    append_step_summary,
    publish_report,
)

HEADING = "Example lane"
REPORT = "pulls=3\nbytes=196608"


class TestAppendStepSummary:
    """The destination precedence and the published block."""

    def test_writes_the_report_under_its_heading(self, tmp_path: Path) -> None:
        """The named destination receives the report in a fenced block."""
        target = tmp_path / "summary.md"

        append_step_summary(str(target), REPORT, heading=HEADING)

        assert target.read_text(encoding="utf-8") == (
            f"### {HEADING}\n\n```text\n{REPORT}\n```\n"
        ), "the report must be published under its own heading"

    def test_appends_without_clobbering_an_existing_summary(
        self, tmp_path: Path
    ) -> None:
        """Two lanes on one run page both keep their figure."""
        target = tmp_path / "summary.md"
        target.write_text("### Earlier lane\n\n```text\nfirst\n```\n", encoding="utf-8")

        append_step_summary(str(target), REPORT, heading=HEADING)

        written = target.read_text(encoding="utf-8")
        assert written.startswith("### Earlier lane"), "the earlier lane must survive"
        assert f"### {HEADING}" in written, "and the new one must follow it"

    def test_creates_a_missing_parent_directory(self, tmp_path: Path) -> None:
        """A nested destination is created rather than reported missing."""
        target = tmp_path / "reports" / "nested" / "summary.md"

        append_step_summary(str(target), REPORT, heading=HEADING)

        assert target.is_file(), "the parent directory must be created"

    def test_falls_back_to_the_runner_summary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With no named destination, the runner's variable decides."""
        target = tmp_path / "runner-summary.md"
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(target))

        append_step_summary(None, REPORT, heading=HEADING)

        assert f"### {HEADING}" in target.read_text(encoding="utf-8"), (
            "the runner's summary page must receive the report"
        )

    def test_a_named_destination_beats_the_runner_summary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An explicit path is not overridden by the environment."""
        runner = tmp_path / "runner-summary.md"
        named = tmp_path / "named-summary.md"
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(runner))

        append_step_summary(str(named), REPORT, heading=HEADING)

        assert named.is_file(), "the named destination must win"
        assert not runner.exists(), "and the runner's page must stay untouched"

    @pytest.mark.parametrize(
        "runner_value",
        [pytest.param(None, id="unset"), pytest.param("   ", id="blank")],
    )
    def test_publishes_nowhere_when_no_destination_is_available(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        runner_value: str | None,
    ) -> None:
        """An absent destination is not a failure: stdout already has it."""
        if runner_value is None:
            monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        else:
            monkeypatch.setenv("GITHUB_STEP_SUMMARY", runner_value)

        append_step_summary(None, REPORT, heading=HEADING)

        assert not list(tmp_path.iterdir()), "nothing may be written"

    def test_an_unwritable_destination_is_a_typed_failure(self, tmp_path: Path) -> None:
        """The failed write names the path and the reason."""
        blocked = tmp_path / "blocked"
        blocked.write_text("not a directory", encoding="utf-8")
        target = blocked / "summary.md"

        with pytest.raises(ReportPublicationError) as exc_info:
            append_step_summary(str(target), REPORT, heading=HEADING)

        assert str(target) in str(exc_info.value), (
            "the error must name the path it could not write"
        )


class TestPublishReport:
    """The success path every helper script's handler ends with."""

    def test_prints_the_report_and_returns_success(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The figure reaches the log *and* the summary, and the status is 0."""
        target = tmp_path / "summary.md"

        status = publish_report(REPORT, destination=str(target), heading=HEADING)

        assert status == 0, "a published report is a successful run"
        assert capsys.readouterr().out == f"{REPORT}\n", (
            "the figure must reach the workflow log as before"
        )
        assert f"### {HEADING}" in target.read_text(encoding="utf-8"), (
            "and the summary alongside it"
        )

    def test_an_unavailable_summary_still_prints_and_succeeds(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A run with no summary page is a printed report, not a failure."""
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

        status = publish_report(REPORT, destination=None, heading=HEADING)

        assert status == 0, "an unset summary must not fail the run"
        assert REPORT in capsys.readouterr().out, "the figure must still be printed"


class TestAppendMarkdownSummary:
    """Verbatim Markdown for the profiling commands, failing soft."""

    def test_appends_verbatim_after_an_earlier_step(self, tmp_path: Path) -> None:
        """An earlier step's observations survive, and no fence is added."""
        summary = tmp_path / "summary.md"
        earlier = "### Resource sampler\n\n"
        appended = "### Timings\n"
        summary.write_text(earlier, encoding="utf-8")

        failure = append_markdown_summary(str(summary), appended)

        assert failure is None, "a writable summary must report no failure"
        assert summary.read_text(encoding="utf-8") == earlier + appended, (
            "the Markdown must be appended as written"
        )

    def test_falls_back_to_the_runner_summary(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A caller that names no destination publishes where the runner reads."""
        summary = tmp_path / "summary.md"
        monkeypatch.setenv(STEP_SUMMARY_ENV, str(summary))

        append_markdown_summary(None, "### Timings\n")

        assert summary.read_text(encoding="utf-8") == "### Timings\n", (
            "the runner's summary variable must be the default destination"
        )

    def test_a_blank_variable_names_no_destination(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A blank variable is unset, and must not become a file at the cwd."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv(STEP_SUMMARY_ENV, "   ")

        assert append_markdown_summary(None, "### Timings\n") is None, (
            "no destination is not a failure"
        )
        assert not list(tmp_path.iterdir()), "a blank variable must name no file"

    def test_an_unwritable_summary_is_returned_rather_than_raised(
        self, tmp_path: Path
    ) -> None:
        """A publication failure must come back as a value, never an exception.

        The profiling commands print it; an exception would replace the gate's
        exit status on a step that runs after the gate.
        """
        # A file in the parent's place stops root too; permission bits do not.
        blocked = tmp_path / "blocked"
        blocked.write_text("", encoding="utf-8")

        failure = append_markdown_summary(str(blocked / "summary.md"), "x\n")

        assert failure is not None, "an unwritable summary must be reported"
        assert "could not write the report" in failure, (
            "the failure must say what could not be written"
        )


def _imported_modules(path: Path) -> set[str]:
    """Return the top-level modules one source file imports."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    names |= {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0
    }
    return names - {"__future__"}


def test_the_module_needs_only_the_standard_library() -> None:
    """The profiling step runs a plain ``python3``, so nothing else may be needed.

    The module may import sibling scripts, and those are followed in turn, so
    a third-party import anywhere on the path fails here rather than on the
    runner, where the reporting step must never fail for its own reasons.
    """
    scripts = Path(ci_step_summary.__file__).parent
    pending, seen, foreign = [Path(ci_step_summary.__file__)], set(), set()
    while pending:
        module = pending.pop()
        for name in _imported_modules(module) - seen:
            seen.add(name)
            sibling = scripts / f"{name}.py"
            if sibling.is_file():
                pending.append(sibling)
            elif name not in sys.stdlib_module_names:
                foreign.add(name)

    assert not foreign, f"{sorted(foreign)} would not import on a plain python3"
