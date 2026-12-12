"""Unit tests for the CI workflow reader's loading and narrowing primitives.

The contracts built on this reader are only as trustworthy as the reader
beneath them, and a reader that silently returns nothing makes every contract
above it vacuous. These tests drive the loading half with controlled documents
rather than this repository's own workflows: both YAML suffixes, an empty
directory, a scalar document, a missing file, invalid YAML, the boolean ``on``
key that YAML 1.1 produces, and the field-narrowing helpers.

The loader's failure model is driven here too. A file that is not there, and
text that is not YAML, must each arrive as the documented error with the path,
the operation and the original exception, rather than as whatever the
filesystem or the parser happened to raise.

Records and judgements built on these primitives are tested in
``test_ci_workflow_reader_unit.py``.
"""

from __future__ import annotations

import inspect
import typing as typ

import pytest
import yaml
from ci_workflow_jobs import job_by_coordinate, job_records
from ci_workflow_reader import (
    TRIGGER_KEY,
    WorkflowLoadError,
    WorkflowReaderError,
    WorkflowShapeError,
    load_workflow,
    optional_text,
    repository_documents,
    sub_mapping,
    triggers,
    workflow_documents,
    workflow_paths,
)
from ci_workflow_unit_documents import VALID_WORKFLOW, write_workflow

if typ.TYPE_CHECKING:
    from pathlib import Path


class TestWorkflowLoading:
    """Locating and parsing workflow documents."""

    def test_both_yaml_suffixes_are_collected(self, tmp_path: Path) -> None:
        """A lane renamed from .yml to .yaml must not vanish from the sweep."""
        write_workflow(tmp_path, "a.yml", VALID_WORKFLOW)
        write_workflow(tmp_path, "b.yaml", VALID_WORKFLOW)
        assert [path.name for path in workflow_paths(tmp_path)] == [
            "a.yml",
            "b.yaml",
        ], "both YAML suffixes must be collected"

    def test_an_empty_directory_is_refused(self, tmp_path: Path) -> None:
        """Finding nothing is an error, never an empty pass."""
        with pytest.raises(WorkflowShapeError, match="no workflows found"):
            workflow_paths(tmp_path)

    def test_a_document_that_is_not_a_mapping_is_refused(self, tmp_path: Path) -> None:
        """A workflow parsing to a list or a scalar is a shape, not a workflow."""
        path = write_workflow(tmp_path, "scalar.yml", "just a string\n")
        with pytest.raises(WorkflowShapeError, match="must parse to a mapping"):
            load_workflow(path)

    def test_a_missing_file_raises_the_documented_load_error(
        self, tmp_path: Path
    ) -> None:
        """A path that is not there is a load failure naming the path.

        The loader documents :class:`WorkflowLoadError`, so the caller must not
        have to catch :class:`OSError` as well, and the message must say which
        file and which operation failed.
        """
        path = tmp_path / "absent.yml"
        with pytest.raises(WorkflowLoadError, match=r"reading .*absent\.yml failed"):
            load_workflow(path)

    def test_a_missing_file_chains_its_cause(self, tmp_path: Path) -> None:
        """The original OSError is chained, so the diagnosis survives."""
        with pytest.raises(WorkflowLoadError) as raised:
            load_workflow(tmp_path / "absent.yml")
        assert isinstance(raised.value.__cause__, OSError), (
            "the underlying filesystem error must be chained, not discarded"
        )

    def test_invalid_yaml_raises_the_documented_load_error(
        self, tmp_path: Path
    ) -> None:
        """Text that is not YAML is a load failure, not a shape failure.

        A workflow whose syntax is broken and one whose structure is unmodelled
        are different faults with different fixes, so they carry different
        types.
        """
        path = write_workflow(
            tmp_path, "broken.yml", "name: sample\n  bad: [unclosed\n"
        )
        with pytest.raises(WorkflowLoadError, match=r"parsing .*broken\.yml as YAML"):
            load_workflow(path)

    def test_invalid_yaml_chains_its_cause(self, tmp_path: Path) -> None:
        """The parser's own error is chained under the typed failure."""
        path = write_workflow(
            tmp_path, "broken.yml", "name: sample\n  bad: [unclosed\n"
        )
        with pytest.raises(WorkflowLoadError) as raised:
            load_workflow(path)
        assert isinstance(raised.value.__cause__, yaml.YAMLError), (
            "the underlying YAML error must be chained, not discarded"
        )

    def test_load_and_shape_failures_share_one_base(self) -> None:
        """A caller that treats every reader failure alike has one type to catch."""
        assert issubclass(WorkflowLoadError, WorkflowReaderError), (
            "a load failure must be catchable as a reader failure"
        )
        assert issubclass(WorkflowShapeError, WorkflowReaderError), (
            "a shape failure must be catchable as a reader failure"
        )

    def test_repository_documents_reads_this_repository(self) -> None:
        """The one entry point that defaults to the repository still does.

        The query functions no longer load anything, so this is the only route
        from a contract to the repository's own workflows, and a contract that
        parametrises over it at collection time needs it to work.
        """
        documents = repository_documents()
        assert "molecule.yml" in documents, (
            "repository_documents must read this repository's workflows"
        )

    def test_the_query_layer_loads_nothing_of_its_own(
        self, workflow_directory: Path
    ) -> None:
        """Both queries require their documents, so no call reaches a file.

        A default that loaded the repository would put a second, invisible
        route through the loader boundary, and a unit test that forgot its
        argument would silently assert against the real workflows instead of
        the shape it built.
        """
        for query, name in (
            (job_records, "documents"),
            (job_by_coordinate, "documents"),
            (workflow_paths, "directory"),
            (workflow_documents, "directory"),
        ):
            parameter = inspect.signature(query).parameters[name]
            assert parameter.default is inspect.Parameter.empty, (
                f"{query.__name__} must require its {name}: a default would "
                "read the repository behind the caller's back"
            )
        records = job_records(workflow_documents(workflow_directory))
        assert [record.coordinate for record in records] == [("sample.yml", "gate")], (
            "a supplied document set is the only thing the queries read"
        )

    def test_only_one_entry_point_reads_this_repository(self) -> None:
        """`repository_documents` is the sole repository-default route.

        The value of a single entry point is that it can be found. A second
        function that quietly reached the same files would make the boundary
        untestable, so the count of parameterless loaders is asserted rather
        than assumed.
        """
        assert not inspect.signature(repository_documents).parameters, (
            "repository_documents takes no arguments: it is the default route"
        )
        callable_with_no_arguments = [
            loader.__name__
            for loader in (workflow_paths, workflow_documents, load_workflow)
            if all(
                parameter.default is not inspect.Parameter.empty
                for parameter in inspect.signature(loader).parameters.values()
            )
        ]
        assert callable_with_no_arguments == [], (
            "no other loader may be callable with no arguments, since that is "
            f"what makes a repository default reachable, but {callable_with_no_arguments} is"
        )

    def test_an_injected_directory_still_works(self, workflow_directory: Path) -> None:
        """Requiring the argument must not break the injected case it exists for."""
        assert [path.name for path in workflow_paths(workflow_directory)] == [
            "sample.yml"
        ], "an explicit directory is still read"
        assert list(workflow_documents(workflow_directory)) == ["sample.yml"], (
            "an explicit directory is still parsed"
        )

    def test_documents_are_keyed_by_file_name(self, workflow_directory: Path) -> None:
        """The mapping a contract iterates is keyed by the file it came from."""
        assert list(workflow_documents(workflow_directory)) == ["sample.yml"], (
            "documents must be keyed by file name"
        )


class TestTriggers:
    """Reading the trigger mapping GitHub spells ``on``."""

    def test_the_boolean_on_key_is_used(self, workflow_directory: Path) -> None:
        """PyYAML parses the bare key ``on`` to ``True`` under YAML 1.1."""
        document = workflow_documents(workflow_directory)["sample.yml"]
        assert TRIGGER_KEY in document, "the trigger key must be the YAML 1.1 boolean"
        assert "on" not in document, "the string 'on' must not be the trigger key"

    def test_an_unfiltered_pull_request_parses_to_none(
        self, workflow_directory: Path
    ) -> None:
        """Absence of filters must be readable, not merely membership."""
        declared = triggers(workflow_documents(workflow_directory)["sample.yml"])
        assert declared["pull_request"] is None, (
            "an unfiltered pull_request trigger must parse to None"
        )

    def test_a_workflow_without_triggers_is_refused(self, tmp_path: Path) -> None:
        """A workflow with no trigger mapping cannot be judged."""
        write_workflow(tmp_path, "bare.yml", "name: bare\njobs: {}\n")
        with pytest.raises(WorkflowShapeError, match="triggers must parse"):
            triggers(workflow_documents(tmp_path)["bare.yml"])


class TestFieldNarrowing:
    """Narrowing individual fields, including their absent case."""

    def test_an_absent_string_reads_as_none(self) -> None:
        """An absent key is not an error; a wrongly typed one is."""
        assert optional_text(None, "w:j") is None, (
            "an absent string field must read as None"
        )

    def test_a_non_string_field_is_refused(self) -> None:
        """A field that parsed to a boolean or a number is a shape error."""
        with pytest.raises(WorkflowShapeError, match="expected a string"):
            optional_text(True, "w:j")

    def test_an_absent_mapping_reads_as_empty(self) -> None:
        """A step with no ``with`` block has an empty mapping, not ``None``."""
        assert sub_mapping(None, "w:j") == {}, (
            "an absent mapping field must read as empty"
        )

    def test_a_non_mapping_field_is_refused(self) -> None:
        """A ``with`` block that parsed to a list is a shape error."""
        with pytest.raises(WorkflowShapeError, match="expected a mapping"):
            sub_mapping(["a"], "w:j")
