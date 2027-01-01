"""Tests that run the compiler_wrappers module against real files."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    read_value,
    save_record,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Entry,
)
from ansible_collections.df12.buildlimits.plugins.modules import compiler_wrappers
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.compiler_wrappers_fixtures import (
    ADAPTER,
    NOTDEADYET,
    RUSTDOC,
    module_args,
    planned_changes,
    write_change,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)


def test_the_module_hands_over_and_back(tmp_path: Path) -> None:
    """A full enable, re-run, disable and finish cycle restores the files."""
    cargo = tmp_path / "config.toml"
    agent = tmp_path / "settings.json"
    cargo.write_text(
        f'# keep me\n[build]\nrustc-wrapper = "{NOTDEADYET}"\njobs = 4\n',
        encoding="utf-8",
    )
    agent.write_text(json.dumps({"env": {"RUSTC_WRAPPER": NOTDEADYET}}), "utf-8")
    original = (cargo.read_text("utf-8"), json.loads(agent.read_text("utf-8")))

    enabled = run_module(compiler_wrappers, module_args(tmp_path))
    assert enabled["changed"] is True, "the first takeover writes the record"
    assert len(planned_changes(enabled)) == 3, enabled["changes"]
    for change in planned_changes(enabled):
        write_change(change)
    assert read_value(str(cargo), "toml", "build.rustdoc") == RUSTDOC, "set"

    rerun = run_module(compiler_wrappers, module_args(tmp_path))
    assert rerun["changed"] is False, "a second run records nothing new"
    assert rerun["changes"] == [], rerun["changes"]

    disabling = run_module(compiler_wrappers, module_args(tmp_path, "absent"))
    assert disabling["complete"] is False, "edits remain to be applied"
    for change in planned_changes(disabling):
        write_change(change)
    finished = run_module(compiler_wrappers, module_args(tmp_path, "absent"))
    assert finished["complete"] is True, finished
    assert finished["changed"] is True, "finishing removes the record"
    assert not (tmp_path / "state" / "handover.json").exists(), "record removed"
    assert cargo.read_text("utf-8") == original[0], "the Cargo file is restored"
    assert json.loads(agent.read_text("utf-8")) == original[1], "JSON restored"
    assert (
        run_module(compiler_wrappers, module_args(tmp_path, "absent"))["changed"]
        is False
    ), "disabling again changes nothing"


def test_the_module_retires_a_dropped_setting(tmp_path: Path) -> None:
    """A setting dropped while enabled is restored, then leaves the record."""
    agent = tmp_path / "settings.json"
    agent.write_text(json.dumps({"env": {"RUSTC_WRAPPER": NOTDEADYET}}), "utf-8")
    args = module_args(tmp_path)
    settings = typ.cast("list[dict[str, object]]", args["settings"])
    mold = {"path": str(agent), "format": "json", "key": "env.MOLD_JOBS", "value": "1"}
    for change in planned_changes(
        run_module(compiler_wrappers, {**args, "settings": [*settings, mold]})
    ):
        write_change(change)
    assert read_value(str(agent), "json", "env.MOLD_JOBS") == "1", "taken over"

    retiring = run_module(compiler_wrappers, args)
    assert retiring["complete"] is False, "the restore remains to be applied"
    restore = planned_changes(retiring)
    assert [(c["key"], c["state"]) for c in restore] == [("env.MOLD_JOBS", "absent")], (
        "only the retired key is removed"
    )
    assert restore[0]["path"] == str(agent), restore
    for change in planned_changes(retiring):
        write_change(change)
    finished = run_module(compiler_wrappers, args)
    assert finished["complete"] is True, finished
    assert finished["changed"] is True, "finishing drops the retired entry"
    record = typ.cast("list[dict[str, object]]", finished["record"])
    assert "env.MOLD_JOBS" not in {entry["key"] for entry in record}, record
    assert read_value(str(agent), "json", "env.MOLD_JOBS") is None, "restored"
    assert read_value(str(agent), "json", "env.RUSTC_WRAPPER") == ADAPTER, "kept"
    assert run_module(compiler_wrappers, args)["changed"] is False, "settled"


def test_check_mode_writes_no_record(tmp_path: Path) -> None:
    """A dry run reports the takeover without recording anything."""
    args = {**module_args(tmp_path), "_ansible_check_mode": True}
    result = run_module(compiler_wrappers, args)
    assert result["changed"] is True, "the takeover is reported"
    assert not (tmp_path / "state").exists(), "no record is written"


def test_check_mode_does_not_publish_pending_retirement(tmp_path: Path) -> None:
    """Check mode reports a pending restore without changing its record."""
    config = tmp_path / "legacy.toml"
    config.write_text(f'[env]\nRUSTC_WRAPPER = "{ADAPTER}"\n', encoding="utf-8")
    entry = Entry(str(config), "toml", "env.RUSTC_WRAPPER", None, ADAPTER)
    record_path = tmp_path / "state" / "handover.json"
    save_record(str(record_path), [entry])
    original_record = record_path.read_text(encoding="utf-8")

    result = run_module(
        compiler_wrappers,
        {
            "state": "present",
            "record": str(record_path),
            "settings": [],
            "_ansible_check_mode": True,
        },
    )

    assert result["complete"] is False, result
    assert planned_changes(result)[0]["state"] == "absent", result["changes"]
    assert record_path.read_text(encoding="utf-8") == original_record, (
        "check mode must leave the pending record intact"
    )


def test_unknown_supplied_wrapper_blocks_pending_retirement(tmp_path: Path) -> None:
    """A rejected takeover leaves every old record entry recoverable."""
    legacy = tmp_path / "legacy.toml"
    legacy.write_text(f'[env]\nRUSTC_WRAPPER = "{ADAPTER}"\n', encoding="utf-8")
    custom = tmp_path / "custom.toml"
    custom.write_text('[build]\nrustc-wrapper = "/opt/custom"\n', encoding="utf-8")
    entry = Entry(str(legacy), "toml", "env.RUSTC_WRAPPER", None, ADAPTER)
    record_path = tmp_path / "state" / "handover.json"
    save_record(str(record_path), [entry])
    original_record = record_path.read_text(encoding="utf-8")

    result = fail_module(
        compiler_wrappers,
        {
            "state": "present",
            "record": str(record_path),
            "settings": [
                {
                    "path": str(custom),
                    "format": "toml",
                    "key": "build.rustc-wrapper",
                    "value": ADAPTER,
                }
            ],
        },
    )

    assert "/opt/custom" in str(result["msg"]), result
    assert record_path.read_text(encoding="utf-8") == original_record, (
        "an unknown supplied wrapper must prevent record publication"
    )


def test_the_module_refuses_an_unknown_wrapper(tmp_path: Path) -> None:
    """An unknown wrapper fails the module and records nothing."""
    (tmp_path / "config.toml").write_text(
        '[build]\nrustc-wrapper = "/opt/custom"\n', encoding="utf-8"
    )
    result = fail_module(compiler_wrappers, module_args(tmp_path))
    assert "/opt/custom" in str(result["msg"]), result
    assert not (tmp_path / "state").exists(), "no record is written"


def test_duplicate_settings_are_refused(tmp_path: Path) -> None:
    """Two values for one key cannot both be installed."""
    args = module_args(tmp_path)
    settings = typ.cast("list[dict[str, object]]", args["settings"])
    args["settings"] = [*settings, settings[0]]
    result = fail_module(compiler_wrappers, args)
    assert "only once" in str(result["msg"]), result


def test_a_bad_record_of_an_absent_file_still_retires(tmp_path: Path) -> None:
    """A malformed recorded key does not stop a run that succeeded before."""
    config = tmp_path / ".codex" / "config.toml"
    record_path = tmp_path / "state" / "handover.json"
    save_record(
        str(record_path),
        [Entry(str(config), "toml", "env..X", None, ADAPTER)],
    )

    result = run_module(
        compiler_wrappers,
        {"state": "present", "record": str(record_path), "settings": []},
    )

    assert result["complete"] is True, result
    assert result["record"] == [], "the entry is retired"
