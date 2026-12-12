"""Unit tests for the CI workflow job records and judgements.

A record keeps the distinctions a contract depends on, and a judgement is the
reading a contract makes of one. These tests drive both with controlled
documents: a job with its placement and steps, a list of labels, an unmodelled
``runs-on``, a reusable-workflow call, a stepless job, an unknown coordinate,
the boolean ``false`` condition, whole-value command equality, and an unpinned
action reference.

The loading and narrowing primitives beneath them are tested in
``test_ci_workflow_loader_unit.py``.
"""

from __future__ import annotations

import typing as typ

import pytest
from ci_workflow_jobs import StepRecord, job_by_coordinate, job_records
from ci_workflow_judgements import (
    action_coordinate,
    collapse_condition,
    mentions_command,
    runs_exactly,
    unconditional_gate_steps,
)
from ci_workflow_reader import WorkflowShapeError, workflow_documents
from ci_workflow_unit_documents import VALID_WORKFLOW, write_workflow

if typ.TYPE_CHECKING:
    from pathlib import Path


class TestJobRecords:
    """Building job and step records."""

    def test_a_job_is_parsed_with_its_placement_and_steps(
        self, workflow_directory: Path
    ) -> None:
        """The record carries the label, the ceiling and every step."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        assert record.runner_labels == ("ubicloud-standard-2",), (
            "the record must carry the declared label"
        )
        assert record.timeout_minutes == 40, (
            "the record must carry the declared ceiling"
        )
        assert not record.has_condition, (
            "a job with no if key must read as unconditional"
        )
        assert len(record.steps) == 4, "every step must be recorded"

    def test_a_list_of_labels_is_preserved(self, tmp_path: Path) -> None:
        """A second label riding along must be visible, not collapsed."""
        write_workflow(
            tmp_path,
            "many.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: [ubicloud-standard-2, ubuntu-latest]",
            ),
        )
        record = job_by_coordinate("many.yml", "gate", workflow_documents(tmp_path))
        assert record.runner_labels == ("ubicloud-standard-2", "ubuntu-latest"), (
            "a second label must stay visible"
        )

    def test_an_expression_among_the_labels_is_refused(self, tmp_path: Path) -> None:
        """A list entry may be an expression, and must not read as a label.

        GitHub allows a variable among the entries. Recorded as a literal it
        would read to every contract as a runner named after the expression
        itself, which no job can be placed on, while the runners the
        expression can select stay invisible.
        """
        write_workflow(
            tmp_path,
            "chosen.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                'runs-on: [self-hosted, "${{ inputs.chosen-os }}"]',
            ),
        )
        with pytest.raises(WorkflowShapeError, match="are expressions"):
            job_records(workflow_documents(tmp_path))

    def test_an_empty_label_list_is_refused(self, tmp_path: Path) -> None:
        """A list naming no label places the job nowhere."""
        write_workflow(
            tmp_path,
            "none.yml",
            VALID_WORKFLOW.replace("runs-on: ubicloud-standard-2", "runs-on: []"),
        )
        with pytest.raises(WorkflowShapeError, match="at least one label"):
            job_records(workflow_documents(tmp_path))

    def test_a_conditional_placement_keeps_its_guard_and_both_arms(
        self, tmp_path: Path
    ) -> None:
        """A fork fallback is a guard and two labels, and both matter.

        The workflows wrap the expression with a folded scalar, so what is
        driven here is the text the YAML parser actually hands over.
        """
        write_workflow(
            tmp_path,
            "fork.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: >-\n"
                "      ${{ github.event.pull_request.head.repo.fork\n"
                "          && 'ubuntu-latest' || 'ubicloud-standard-2' }}",
            ),
        )
        record = job_by_coordinate("fork.yml", "gate", workflow_documents(tmp_path))
        assert record.placement.guard == ("github.event.pull_request.head.repo.fork"), (
            "the guard must survive as text, not be reduced to its labels"
        )
        assert record.placement.labels == ("ubuntu-latest", "ubicloud-standard-2"), (
            "the arms must keep expression order, guarded arm first"
        )

    def test_a_block_scalar_expression_is_read_the_same(self, tmp_path: Path) -> None:
        """A literal block keeps its line breaks, and must still be read.

        ``>-`` and ``|`` are both ordinary ways to wrap a long expression,
        and GitHub evaluates either. The line break a literal block keeps is
        the difference between the two, so the reader is driven over both.
        """
        write_workflow(
            tmp_path,
            "block.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: |\n"
                "      ${{ github.event.pull_request.head.repo.fork\n"
                "          && 'ubuntu-latest' || 'ubicloud-standard-2' }}",
            ),
        )
        record = job_by_coordinate("block.yml", "gate", workflow_documents(tmp_path))
        assert record.placement.labels == ("ubuntu-latest", "ubicloud-standard-2"), (
            "a block scalar must read as the same placement"
        )

    def test_an_unreadable_expression_is_refused(self, tmp_path: Path) -> None:
        """An expression this reader cannot parse must not read as a label.

        Treating it as a literal would leave the lane placed by something no
        contract can see, which is worse than a lane with no contract at all.
        """
        write_workflow(
            tmp_path,
            "odd.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: ${{ fromJSON(inputs.runners) }}",
            ),
        )
        with pytest.raises(WorkflowShapeError, match="not a guard with two"):
            job_records(workflow_documents(tmp_path))

    def test_an_unconditional_placement_names_no_guard(
        self, workflow_directory: Path
    ) -> None:
        """A literal label is a placement with nothing deciding it."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        assert record.placement.guard is None, (
            "an unconditional placement must not invent a guard"
        )

    def test_an_unmodelled_runs_on_is_refused(self, tmp_path: Path) -> None:
        """A runner group is a shape this reader declines to guess at."""
        write_workflow(
            tmp_path,
            "group.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2", "runs-on:\n      group: fleet"
            ),
        )
        with pytest.raises(WorkflowShapeError, match="runs-on must be"):
            job_records(workflow_documents(tmp_path))

    def test_a_reusable_workflow_call_is_refused(self, tmp_path: Path) -> None:
        """A called workflow's placement lives elsewhere, so it is not guessed."""
        write_workflow(
            tmp_path,
            "call.yml",
            "name: call\non:\n  pull_request:\njobs:\n  gate:\n"
            "    uses: ./.github/workflows/other.yml\n",
        )
        with pytest.raises(WorkflowShapeError, match="reusable-workflow call"):
            job_records(workflow_documents(tmp_path))

    def test_a_callee_placed_shared_workflow_call_is_left_out(
        self, tmp_path: Path
    ) -> None:
        """The delayed comment caller owns no runner, so it yields no record."""
        write_workflow(
            tmp_path,
            "delayed.yml",
            "name: d\non:\n  workflow_dispatch:\njobs:\n  delayed-comment:\n"
            "    uses: leynos/shared-actions/.github/workflows/"
            "delayed-pr-comment.yml@" + "0" * 40 + "\n",
        )
        assert not job_records(workflow_documents(tmp_path)), "expected no records"

    def test_a_job_without_steps_is_refused(self, tmp_path: Path) -> None:
        """A job declaring no step list cannot be judged for its gates."""
        write_workflow(
            tmp_path,
            "stepless.yml",
            "name: s\non:\n  pull_request:\njobs:\n  gate:\n"
            "    runs-on: ubicloud-standard-2\n",
        )
        with pytest.raises(WorkflowShapeError, match="must declare steps"):
            job_records(workflow_documents(tmp_path))

    def test_an_unknown_coordinate_is_refused(self, workflow_directory: Path) -> None:
        """Selecting a job that does not exist fails rather than returning none."""
        with pytest.raises(WorkflowShapeError, match="expected exactly one"):
            job_by_coordinate(
                "sample.yml", "absent", workflow_documents(workflow_directory)
            )


class TestConditionReading:
    """Reading conditions as key presence rather than as a value."""

    def test_a_boolean_false_condition_counts_as_a_condition(
        self, workflow_directory: Path
    ) -> None:
        """``if: false`` must not read as no condition through an empty string."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        disabled = next(step for step in record.steps if step.name == "Disabled")
        assert disabled.has_condition, "a boolean false condition is still a condition"
        assert disabled.condition == "False", (
            "the condition must be rendered as its YAML text"
        )

    def test_continue_on_error_is_recorded(self, workflow_directory: Path) -> None:
        """A step that discards its verdict is distinguishable from a gate."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        tolerated = next(step for step in record.steps if step.name == "Tolerated")
        assert tolerated.has_continue_on_error, "continue-on-error must be recorded"

    def test_condition_whitespace_is_collapsed(self) -> None:
        """A folded scalar is the same expression reformatted."""
        assert collapse_condition("a ==\n  'b' &&\n  c") == "a == 'b' && c", (
            "a folded condition must collapse to one line"
        )

    def test_an_absent_condition_collapses_to_empty(self) -> None:
        """No condition renders as an empty string, not as ``None``."""
        assert not collapse_condition(None), (
            "an absent condition must collapse to empty"
        )


class TestCommandJudgements:
    """Separating "the command runs" from "the command appears"."""

    def test_a_gate_step_qualifies_when_it_is_whole_and_unconditional(
        self, workflow_directory: Path
    ) -> None:
        """Only the unwrapped, unconditional step counts as the gate."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        qualifying = unconditional_gate_steps(record, "make lint")
        assert [step.name for step in qualifying] == ["Lint"], (
            "only the unwrapped unconditional step is the gate"
        )

    def test_a_disabled_step_is_still_visible_to_a_prohibition(
        self, workflow_directory: Path
    ) -> None:
        """A prohibition matches text, which a disabled step still carries."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        assert len(mentions_command(record, "make lint")) == 2, (
            "a prohibition must see the disabled step too"
        )

    def test_a_continue_on_error_step_is_not_a_gate(
        self, workflow_directory: Path
    ) -> None:
        """Discarding the verdict disqualifies a step as thoroughly as ``if``."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        assert not unconditional_gate_steps(record, "make test"), (
            "continue-on-error must disqualify a step as a gate"
        )

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            pytest.param("make lint", True, id="bare"),
            pytest.param("  make lint\n", True, id="surrounded-by-whitespace"),
            pytest.param("make lint || true", False, id="status-discarded"),
            pytest.param("if false; then\n  make lint\nfi", False, id="wrapped"),
            pytest.param("make lint --help", False, id="prefixed"),
            pytest.param("make lint\nmake test", False, id="two-commands"),
        ],
    )
    def test_whole_value_equality(self, body: str, *, expected: bool) -> None:
        """Whole-value equality is the only reading a wrap cannot satisfy."""
        step = StepRecord(
            index=0,
            name="probe",
            identifier=None,
            uses=None,
            run=body,
            has_condition=False,
            has_continue_on_error=False,
            condition=None,
            with_values={},
            env_values={},
        )
        assert runs_exactly(step, "make lint") is expected, (
            "whole-value equality decides whether the command runs"
        )

    def test_a_uses_step_never_runs_a_command(self, workflow_directory: Path) -> None:
        """A step with no ``run`` body cannot satisfy a command requirement."""
        record = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        )
        restore = next(step for step in record.steps if step.name == "Restore")
        assert runs_exactly(restore, "make lint") is False, (
            "a uses step has no run body to match"
        )


class TestActionCoordinates:
    """Splitting a ``uses`` value into its coordinate and ref."""

    @pytest.mark.parametrize(
        ("uses", "coordinate", "ref"),
        [
            pytest.param("actions/cache@abc", "actions/cache", "abc", id="simple"),
            pytest.param(
                "actions/cache/restore@abc",
                "actions/cache/restore",
                "abc",
                id="sub-action",
            ),
            pytest.param(
                "./.github/actions/x@v1", "./.github/actions/x", "v1", id="local"
            ),
        ],
    )
    def test_the_coordinate_is_matched_whole(
        self, uses: str, coordinate: str, ref: str
    ) -> None:
        """Splitting on the last ``@`` keeps the coordinate intact."""
        assert action_coordinate(uses) == (coordinate, ref), (
            "the coordinate must be split on the last @"
        )

    def test_an_unpinned_reference_is_refused(self) -> None:
        """A ``uses`` value naming no ref cannot be judged for its pin."""
        with pytest.raises(WorkflowShapeError, match="must pin a ref"):
            action_coordinate("actions/cache")
