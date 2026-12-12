"""What the run measured: its scenarios, its images and its collection pins.

The fingerprint can only compare runs that measured the same work with the same
instruments, so these three inventories are part of its evidence. Each is
discovered from the artefact that owns it rather than restated, and each has a
failure mode that would quietly make two different runs look comparable: a
scenario list that drops a retry, an image list that skips a tree it could not
read, or a pin list that invents a version.

The telemetry the scenario reader consumes is written here in the shape the
scheduler writes it, so a change to that shape fails these tests rather than
silently emptying the inventory.
"""

from __future__ import annotations

import json
from pathlib import Path

import ci_run_inventory as inventory
import pytest
from ci_environment_fingerprint_fixtures import requirements_pins
from molecule_scenario_telemetry_retention import TELEMETRY_FILE_NAME

RUN_SUFFIX = "ci-38567421352-1"


def _write_telemetry(run: Path, records: list[dict[str, object]]) -> None:
    """Write *records* as the scheduler's JSON-lines telemetry under *run*."""
    (run / TELEMETRY_FILE_NAME).write_text(
        "".join(json.dumps(record) + "\n" for record in records),
        encoding="utf-8",
    )


def _scenario(
    ordinal: int,
    scenario: str,
    *,
    trace: str = RUN_SUFFIX,
    event: str = "start",
) -> dict[str, object]:
    """Return one scenario telemetry record in the scheduler's own shape.

    Returns
    -------
    dict[str, object]
        The record, carrying the keys the scheduler writes for a scenario
        process.
    """
    return {
        "event": event,
        "operation": "scenario.process",
        "ordinal": ordinal,
        "outcome": "success",
        "scenario": scenario,
        "trace": trace,
        "worker_limit": 2,
    }


@pytest.fixture
def run(tmp_path: Path) -> Path:
    """Return an empty log directory named with the run suffix.

    Returns
    -------
    Path
        The directory, which the record readers take as the run's identity.
    """
    directory = tmp_path / RUN_SUFFIX
    directory.mkdir()
    return directory


class TestScenarioInventory:
    """The inventory is this run's schedule, in the schedule's order."""

    def test_the_scenarios_are_ordered_by_scheduled_ordinal(self, run: Path) -> None:
        """Ordinal order is the schedule, and a reader compares work by it."""
        _write_telemetry(
            run,
            [
                _scenario(2, "uv_tools"),
                _scenario(0, "agent_tools"),
                _scenario(1, "rust_cleanup"),
            ],
        )

        assert inventory.scenario_inventory(run) == (
            "agent_tools",
            "rust_cleanup",
            "uv_tools",
        ), "the inventory must follow the scheduler's ordinals, not the file order"

    def test_another_runs_records_are_excluded(self, run: Path) -> None:
        """A log directory is appended to, so a second run's records sit beside."""
        _write_telemetry(
            run,
            [
                _scenario(0, "ours"),
                _scenario(0, "theirs", trace="ci-1-1"),
                _scenario(1, "theirs-too", trace="ci-1-1"),
            ],
        )

        assert inventory.scenario_inventory(run) == ("ours",), (
            "only records carrying this directory's trace describe this run"
        )

    def test_a_retried_ordinal_keeps_one_place(self, run: Path) -> None:
        """A retry is the same scheduled work, not a second scenario."""
        _write_telemetry(
            run,
            [
                _scenario(0, "first"),
                _scenario(1, "second"),
                _scenario(1, "second"),
            ],
        )

        assert inventory.scenario_inventory(run) == ("first", "second"), (
            "a repeated ordinal must not widen the inventory"
        )

    def test_a_start_and_finish_pair_is_one_scenario(self, run: Path) -> None:
        """The scheduler writes both events, and both describe one process."""
        _write_telemetry(
            run,
            [_scenario(0, "only", event="start"), _scenario(0, "only", event="finish")],
        )

        assert inventory.scenario_inventory(run) == ("only",), (
            "the two events for one scenario must not become two scenarios"
        )

    def test_records_for_other_operations_are_excluded(self, run: Path) -> None:
        """A run or cleanup event is not a scheduled scenario."""
        _write_telemetry(
            run,
            [
                {
                    "event": "finish",
                    "operation": "scheduler.run",
                    "outcome": "success",
                    "trace": RUN_SUFFIX,
                },
                _scenario(0, "only"),
            ],
        )

        assert inventory.scenario_inventory(run) == ("only",), (
            "only scenario processes belong in the scenario inventory"
        )

    def test_a_malformed_line_does_not_discard_the_others(self, run: Path) -> None:
        """An interrupted final write costs one record, not the inventory."""
        _write_telemetry(run, [_scenario(0, "first")])
        with (run / TELEMETRY_FILE_NAME).open("a", encoding="utf-8") as handle:
            handle.write('{"event": "start", "operation": "scenario.pro')

        assert inventory.scenario_inventory(run) == ("first",), (
            "one partially written record must not discard the complete ones"
        )

    def test_no_record_for_this_run_is_none(self, run: Path) -> None:
        """An empty inventory and an absent one must not read alike.

        A run that scheduled nothing and a run whose telemetry was never
        written are different findings; a reader that returned an empty tuple
        for both would let a comparison treat the second as the first.
        """
        _write_telemetry(run, [_scenario(0, "theirs", trace="ci-1-1")])

        assert inventory.scenario_inventory(run) is None, (
            "a run with no record of its own must read as unmeasured"
        )

    def test_no_telemetry_file_is_none(self, run: Path) -> None:
        """A lane that failed before the scheduler ran left nothing to read."""
        assert inventory.scenario_inventory(run) is None, (
            "a missing telemetry file must read as unmeasured"
        )

    def test_no_directory_is_none(self) -> None:
        """A local run names no log directory, and that is not an error."""
        assert inventory.scenario_inventory(None) is None, (
            "a run without a log directory must read as unmeasured"
        )


class TestScenarioImages:
    """The images come from the scenario tree the lane runs."""

    def test_the_repositorys_images_are_discovered(self) -> None:
        """The images the scenarios pull are the ones the fingerprint names.

        Every scenario here sets ``pre_build_image``, so the image reference in
        the scenario file is exactly what Podman pulls.
        """
        images = inventory.scenario_images()

        assert images is not None, "the repository tree must be readable"
        assert all("rockylinux:10" in image for image in images), (
            "the discovered images must be the ones the scenarios declare"
        )

    def test_an_unreadable_tree_is_none(self, tmp_path: Path) -> None:
        """A tree with no scenario is unmeasured, not an empty inventory."""
        (tmp_path / "not-a-scenario-tree").mkdir()

        assert inventory.scenario_images(tmp_path) is None, (
            "a tree that declares no scenario must read as unmeasured"
        )


class TestCollectionPins:
    """The pins are the requirement the gate installed from."""

    def test_the_pins_are_read_from_the_repository(self) -> None:
        """The callback's own collection must be named with its pin."""
        pins = inventory.collection_pins()

        assert pins is not None, "the requirements file must be readable"
        assert pins["ansible.posix"] == requirements_pins()["ansible.posix"], (
            "the pinned callback collection must reach the fingerprint"
        )

    def test_an_unreadable_requirements_file_is_none(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Unreadable pins are unmeasured, not an empty mapping."""
        monkeypatch.setattr(inventory, "REQUIREMENTS_PATH", tmp_path / "absent.yml")

        assert inventory.collection_pins() is None, (
            "an unreadable requirements file must read as unmeasured"
        )

    def test_an_entry_without_a_version_is_not_invented(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A name without a version is not a pin, and no version is guessed."""
        requirements = tmp_path / "requirements.yml"
        requirements.write_text(
            "collections:\n  - name: ansible.posix\n", encoding="utf-8"
        )
        monkeypatch.setattr(inventory, "REQUIREMENTS_PATH", requirements)

        assert inventory.collection_pins() is None, (
            "an entry the file gives no version for must not become a pin"
        )


@pytest.mark.parametrize("scenario", ["../private", "a" * 1000, "résumé", ""])
def test_inventory_rejects_unbounded_scenario(run: Path, scenario: str) -> None:
    """Corrupt identities cannot publish arbitrary paths or unbounded data."""
    _write_telemetry(run, [_scenario(0, scenario)])
    assert inventory.scenario_inventory(run) is None, (
        "an invalid scenario identity must not enter the inventory"
    )


def test_explicit_suffix_selects_run_in_custom_directory(tmp_path: Path) -> None:
    """A directory name must not select an older run when a suffix is known."""
    run = tmp_path / "custom"
    run.mkdir()
    _write_telemetry(
        run, [_scenario(0, "stale", trace="custom"), _scenario(0, "current")]
    )
    assert inventory.scenario_inventory(run, RUN_SUFFIX) == ("current",), (
        "the explicit run suffix must select the current inventory"
    )


def test_blank_suffix_does_not_fall_back_to_directory(tmp_path: Path) -> None:
    """An explicitly blank identity cannot match a traced older run."""
    run = tmp_path / "custom"
    run.mkdir()
    _write_telemetry(run, [_scenario(0, "stale", trace="custom")])
    assert inventory.scenario_inventory(run, "") is None, (
        "a blank suffix must not infer the directory name"
    )


def test_fingerprint_uses_explicit_run_suffix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fingerprint publishes the inventory selected by the gate suffix."""
    from ci_environment_fingerprint import collect_fingerprint

    run = tmp_path / "custom"
    run.mkdir()
    _write_telemetry(
        run, [_scenario(0, "stale", trace="custom"), _scenario(0, "current")]
    )
    monkeypatch.setenv("MOLECULE_LOG_DIRECTORY", str(run))
    monkeypatch.setenv("MOLECULE_INSTANCE_SUFFIX", RUN_SUFFIX)
    assert collect_fingerprint()["scenario_inventory"] == ["current"], (
        "the fingerprint must not report the directory basename run"
    )


def test_undecodable_requirements_publish_no_pins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A requirements file that is not UTF-8 is unreadable, not a crash."""
    requirements = tmp_path / "requirements.yml"
    requirements.write_bytes(b"\xff")
    monkeypatch.setattr(inventory, "REQUIREMENTS_PATH", requirements)
    assert inventory.collection_pins() is None, (
        "undecodable requirements must publish no pins rather than raise"
    )
