"""Executed versions come only from the gate's record; pins from the manifest."""

import json
from pathlib import Path

import ci_environment_fingerprint as fingerprint_module
import pytest
from ci_environment_fingerprint import (
    LOG_DIRECTORY_ENV,
    UNAVAILABLE,
    collect_fingerprint,
)
from ci_environment_fingerprint_fixtures import (
    RECORDED_TOOLCHAIN,
    manifest_core_pin,
    write_recorded_run,
)
from molecule_toolchain_record import RECORD_NAME


def test_a_complete_record_supplies_the_executed_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The versions the gate recorded are the versions published."""
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(write_recorded_run(tmp_path)))
    result = collect_fingerprint()
    assert result["ansible_core_version"] == RECORDED_TOOLCHAIN["ansible-core"], (
        "the recorded Ansible version must be retained"
    )
    assert result["python_version"] == RECORDED_TOOLCHAIN["interpreter"], (
        "the recorded Python version must be retained"
    )


def test_without_a_record_no_executed_version_is_claimed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reporting process cannot say what the scenarios executed."""
    monkeypatch.delenv(LOG_DIRECTORY_ENV, raising=False)
    result = collect_fingerprint()
    assert result["ansible_core_version"] == UNAVAILABLE, (
        "no record must mean no executed Ansible version"
    )
    assert result["python_version"] == UNAVAILABLE, (
        "no record must mean no executed Python version"
    )


def test_a_partial_record_does_not_borrow_the_reporters_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A field the gate did not record stays unavailable, not locally measured."""
    (tmp_path / RECORD_NAME).write_text(
        json.dumps({"ansible-core": "2.21.5"}), encoding="utf-8"
    )
    monkeypatch.setenv(LOG_DIRECTORY_ENV, str(tmp_path))
    result = collect_fingerprint()
    assert result["python_version"] == UNAVAILABLE, (
        "the reporter's interpreter is not the one the gate ran under"
    )
    assert result["ansible_core_version"] == "2.21.5", (
        "the field the record does carry must still be published"
    )


def test_missing_record_reads_the_pin_from_the_locked_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The job exports no pin, so the manifest the lane installs from supplies it."""
    monkeypatch.delenv(LOG_DIRECTORY_ENV, raising=False)
    monkeypatch.setenv("ANSIBLE_CORE_VERSION", "9.9.9")
    result = collect_fingerprint()
    assert result["ansible_core_pin"] == manifest_core_pin(), (
        "the pin must come from tools/molecule, not from a job variable"
    )


def test_an_unreadable_project_publishes_no_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project that cannot be read is unmeasured rather than guessed."""
    monkeypatch.delenv(LOG_DIRECTORY_ENV, raising=False)
    monkeypatch.setattr(fingerprint_module, "TOOLCHAIN_PROJECT_DIRECTORY", tmp_path)
    assert collect_fingerprint()["ansible_core_pin"] == UNAVAILABLE, (
        "an unreadable project must publish the pin as unavailable"
    )
