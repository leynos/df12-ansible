"""What the retained records say about the run that wrote them.

The fingerprint's job is to publish what a run executed rather than what the
reporting process happens to have installed, so these tests read only the
run's records: a fact the record does not carry is absent rather than guessed.

The record names are taken from their writers' own constants, so a test that
writes a record here proves what the writer produces is what this reader
understands. The values inside them are the ones a completed run left behind,
which is what makes the assertions evidence rather than restatement.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import ci_run_records as records
import pytest
from molecule_toolchain_record import RECORD_NAME as TOOLCHAIN_RECORD_NAME
from podman_runtime_context import RUNTIME_RECORD_NAME

# The toolchain one observed run recorded: a gate that resolved an executed
# `ansible-core` other than the version the job pinned, which is the
# discrepancy the record exists to keep visible.
OBSERVED_TOOLCHAIN = {
    "ansible-core": "2.21.5",
    "ansible_core_pin": "2.20.5",
    "containers_podman": "1.20.1",
    "containers_podman_source_index": 1,
    "gate_requirement": "--with ansible-core (unpinned)",
    "interpreter": "3.12.15",
    "molecule": "26.10.0",
    "molecule-plugins": "26.10.12",
    "podman_connection_plugin": True,
    "podman_connection_plugin_loaded": True,
}


def _write(directory: Path, name: str, document: object) -> Path:
    """Write *document* as JSON under *directory* and return the path.

    Returns
    -------
    Path
        The file written.
    """
    path = directory / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


class TestToolchainFacts:
    """The record is read for the versions it measured, and only those."""

    def test_the_recorded_versions_are_returned(self, tmp_path: Path) -> None:
        """An executed version comes from the record, not from this process."""
        _write(tmp_path, TOOLCHAIN_RECORD_NAME, OBSERVED_TOOLCHAIN)

        facts = records.toolchain_facts(tmp_path)

        assert facts["ansible-core"] == "2.21.5", (
            "the executed Ansible version must come from the record"
        )
        assert facts["interpreter"] == "3.12.15", (
            "the executed interpreter must come from the record"
        )

    def test_the_pin_travels_beside_the_executed_version(self, tmp_path: Path) -> None:
        """The two halves of the discrepancy must stay apart.

        A record that published only one of them would let a comparison read
        two different instruments as the same one.
        """
        _write(tmp_path, TOOLCHAIN_RECORD_NAME, OBSERVED_TOOLCHAIN)

        facts = records.toolchain_facts(tmp_path)

        assert facts["ansible-core"] != facts["ansible_core_pin"], (
            "the executed version and the configured pin must both be reported"
        )

    def test_the_non_version_fields_are_not_published(self, tmp_path: Path) -> None:
        """A boolean about plugin availability is not a comparison fact."""
        _write(tmp_path, TOOLCHAIN_RECORD_NAME, OBSERVED_TOOLCHAIN)

        facts = records.toolchain_facts(tmp_path)

        assert "podman_connection_plugin" not in facts, (
            "the record's availability booleans must not reach the fingerprint"
        )
        assert "containers_podman_source_index" not in facts, (
            "the record's position in the collection path is not a version"
        )

    def test_a_null_field_is_reported_as_unmeasured(self, tmp_path: Path) -> None:
        """An absent pin is omitted rather than coerced into text."""
        _write(
            tmp_path,
            TOOLCHAIN_RECORD_NAME,
            {"ansible-core": "2.21.5", "ansible_core_pin": None},
        )

        facts = records.toolchain_facts(tmp_path)

        assert "ansible_core_pin" not in facts, (
            "a null pin must read as unmeasured, not as the text 'None'"
        )

    @pytest.mark.parametrize(
        "content",
        ["not json at all", "[]", "null"],
        ids=["unparseable", "a-list", "null"],
    )
    def test_a_malformed_record_is_unmeasured(
        self, tmp_path: Path, content: str
    ) -> None:
        """A record that is not a JSON object yields no facts and raises none.

        The reporting step runs after a gate that may have failed, so a record
        an interrupted write left behind must cost the facts and nothing else.
        """
        (tmp_path / TOOLCHAIN_RECORD_NAME).write_text(content, encoding="utf-8")

        assert not records.toolchain_facts(tmp_path), (
            "a malformed record must be reported as unmeasured"
        )

    def test_no_directory_is_unmeasured(self) -> None:
        """A local run names no log directory, and that is not an error."""
        assert not records.toolchain_facts(None), (
            "a run without a log directory must report no facts"
        )


class TestRunnerClass:
    """The runner class comes from the record the probe wrote."""

    def test_the_recorded_runner_is_returned(self, tmp_path: Path) -> None:
        """The class is the one the probe recorded, not a label supplied here."""
        _write(tmp_path, RUNTIME_RECORD_NAME, {"runner": "ubicloud-standard-2"})

        assert records.runner_class(tmp_path) == "ubicloud-standard-2", (
            "the recorded runner class must be returned"
        )

    @pytest.mark.parametrize(
        "document",
        [{"runner": ""}, {"runner": None}, {"rootless": True}],
        ids=["blank", "null", "absent"],
    )
    def test_an_unstated_runner_is_none(
        self, tmp_path: Path, document: dict[str, object]
    ) -> None:
        """A record without a class is absent evidence, not an empty class."""
        _write(tmp_path, RUNTIME_RECORD_NAME, document)

        assert records.runner_class(tmp_path) is None, (
            "a record that states no runner class must report none"
        )

    def test_a_missing_record_is_none(self, tmp_path: Path) -> None:
        """A lane that failed before the probe wrote nothing to read."""
        assert records.runner_class(tmp_path) is None, (
            "a missing runtime record must report no runner class"
        )


def test_invalid_utf8_record_is_unavailable(tmp_path: Path) -> None:
    """An undecodable retained record must not break fingerprint reporting."""
    (tmp_path / TOOLCHAIN_RECORD_NAME).write_bytes(b"\xff")
    assert not records.toolchain_facts(tmp_path), "undecodable records have no facts"


def test_invalid_utf8_command_output_is_unavailable() -> None:
    """A probe that emits invalid bytes must not break fingerprint reporting."""
    import sys

    assert (
        records.run_first_line(
            [sys.executable, "-c", "import os; os.write(1, bytes([255]))"], 30
        )
        == records.UNAVAILABLE
    ), "undecodable probe output must be unavailable"


def test_a_failed_command_reports_no_fact_whatever_it_printed() -> None:
    """Output from a command that exited non-zero is not a measurement."""
    command = [sys.executable, "-c", "print('2.99'); raise SystemExit(1)"]
    assert records.run_first_line(command, 30) == records.UNAVAILABLE, (
        "a failed probe must not publish what it printed before failing"
    )
