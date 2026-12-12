"""Unit tests for reading a ``runs-on`` that a repository variable places.

The reviewed public placement takes its label from ``CI_RUNNER_LABEL`` behind a
fork guard. These tests drive the reader over that shape and over the shapes
that must be refused or read distinctly: an unguarded variable, a secret arm,
and an expression with no parentheses. The general job reader is tested in
``test_ci_workflow_reader_unit.py``.
"""

from __future__ import annotations

import typing as typ

import pytest
from ci_workflow_jobs import job_by_coordinate, job_records
from ci_workflow_placement import REVIEWED_PUBLIC_RUNS_ON
from ci_workflow_reader import WorkflowShapeError, workflow_documents
from ci_workflow_unit_documents import VALID_WORKFLOW, write_workflow

if typ.TYPE_CHECKING:
    from pathlib import Path


class TestRepositoryVariablePlacement:
    """Reading a ``runs-on`` that takes its label from a repository variable."""

    def test_the_variable_arm_is_read_with_its_guard_and_default(
        self, tmp_path: Path
    ) -> None:
        """The guard, the variable and the literal default each survive parsing.

        The reviewed expression is wrapped in a folded scalar, so the reader is
        driven over the text the YAML parser actually hands over.
        """
        write_workflow(
            tmp_path,
            "public.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: >-\n"
                "      ${{ (!github.event.pull_request.head.repo.fork"
                " && vars.CI_RUNNER_LABEL)\n"
                "      || 'ubuntu-latest' }}",
            ),
        )
        placement = job_by_coordinate(
            "public.yml", "gate", workflow_documents(tmp_path)
        ).placement
        assert (placement.guard, placement.arm, placement.labels) == (
            "!github.event.pull_request.head.repo.fork",
            "vars.CI_RUNNER_LABEL",
            ("ubuntu-latest",),
        ), "the guard, the variable arm and the default must each be read"
        assert placement.declaration == REVIEWED_PUBLIC_RUNS_ON, (
            "the folded declaration must be kept as the reviewed expression"
        )

    def test_a_variable_arm_without_a_guard_is_read_unguarded(
        self, tmp_path: Path
    ) -> None:
        """An unguarded variable is reported as such, not as a fork fallback."""
        write_workflow(
            tmp_path,
            "unguarded.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: ${{ (vars.CI_RUNNER_LABEL) || 'ubuntu-latest' }}",
            ),
        )
        placement = job_by_coordinate(
            "unguarded.yml", "gate", workflow_documents(tmp_path)
        ).placement
        assert placement.guard is None, "no guard may be invented"
        assert placement.arm == "vars.CI_RUNNER_LABEL", "the variable must be kept"

    def test_a_secret_arm_is_read_as_written(self, tmp_path: Path) -> None:
        """A secret selecting the label is kept visible for the contract to refuse."""
        write_workflow(
            tmp_path,
            "secret.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: ${{ (!github.event.pull_request.head.repo.fork"
                " && secrets.RUNNER) || 'ubuntu-latest' }}",
            ),
        )
        placement = job_by_coordinate(
            "secret.yml", "gate", workflow_documents(tmp_path)
        ).placement
        assert placement.arm == "secrets.RUNNER", (
            "the arm must name the secret so the contract can refuse it"
        )

    def test_a_literal_placement_names_no_arm(self, workflow_directory: Path) -> None:
        """Only the variable form has an arm; a literal label has none."""
        placement = job_by_coordinate(
            "sample.yml", "gate", workflow_documents(workflow_directory)
        ).placement
        assert placement.arm is None, "a literal label must not invent an arm"

    def test_an_expression_without_parentheses_is_refused(self, tmp_path: Path) -> None:
        """A variable arm not written in the reviewed shape is not guessed at."""
        write_workflow(
            tmp_path,
            "bare.yml",
            VALID_WORKFLOW.replace(
                "runs-on: ubicloud-standard-2",
                "runs-on: ${{ vars.CI_RUNNER_LABEL || 'ubuntu-latest' }}",
            ),
        )
        with pytest.raises(WorkflowShapeError, match="not a guard with two"):
            job_records(workflow_documents(tmp_path))
