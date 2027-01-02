"""What a run accepts after a takeover whose write failed.

The record is written before the caller applies the edits, so a failed write
leaves the record holding the new text and the file the old value.
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    save_record,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Entry,
)
from ansible_collections.df12.buildlimits.plugins.modules import compiler_wrappers
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.compiler_wrappers_fixtures import (
    FLAG_KEY,
    apply_planned,
    planned_changes,
    recorded_arguments,
    store_value,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

_NEW: typ.Final = "True"
_EARLIER: typ.Final = "mine"
_MISSING: typ.Final = object()


def _after_a_failed_write(
    tmp_path: Path, left: object, state: str
) -> dict[str, object]:
    """Arrange a record of the new text over a file still holding *left*."""
    path, args = recorded_arguments(tmp_path, "json", _NEW, state)
    entry = Entry(str(path), "json", FLAG_KEY, _EARLIER, _NEW)
    save_record(str(args["record"]), [entry])
    settings = typ.cast("list[dict[str, object]]", args["settings"])
    settings[0]["replaceable"] = ["listed"]
    if left is _MISSING:
        path.write_text("{}", encoding="utf-8")
    else:
        store_value(path, "json", left)
    return args


@pytest.mark.parametrize(
    "left",
    [_MISSING, None, _NEW, "listed", True],
    ids=("absent", "null", "new-text", "listed", "converted-new"),
)
def test_the_next_takeover_accepts(tmp_path: Path, left: object) -> None:
    """These are taken over again without a correction by hand."""
    args = _after_a_failed_write(tmp_path, left, "present")

    result = run_module(compiler_wrappers, args)

    written = [change["value"] for change in planned_changes(result)]
    assert written == ([] if left == _NEW else [_NEW]), result


@pytest.mark.parametrize(
    ("left", "refusal"),
    [
        ("old", "unknown compiler wrappers"),
        (False, "is not a string"),
        (45, "is not a string"),
    ],
    ids=("old-text", "converted-old", "other-value"),
)
def test_the_next_takeover_refuses(tmp_path: Path, left: object, refusal: str) -> None:
    """Anything else stops the run."""
    args = _after_a_failed_write(tmp_path, left, "present")

    result = fail_module(compiler_wrappers, args)

    assert refusal in str(result["msg"]), result


def test_the_old_managed_text_is_refused_after_a_real_failed_write(
    tmp_path: Path,
) -> None:
    """The record has moved on even though the edit was never applied."""
    _path, args = recorded_arguments(tmp_path, "json", "old")
    apply_planned(run_module(compiler_wrappers, args))
    settings = typ.cast("list[dict[str, object]]", args["settings"])
    settings[0]["value"] = _NEW
    run_module(compiler_wrappers, args)

    result = fail_module(compiler_wrappers, args)

    assert "holds 'old'" in str(result["msg"]), result


@pytest.mark.parametrize(
    ("left", "outcome"),
    [
        (_NEW, "restored"),
        (True, "restored"),
        (_EARLIER, "silent"),
        ("old", "warned"),
        (None, "warned"),
        (_MISSING, "warned"),
    ],
    ids=("new-text", "converted-new", "earlier", "old-text", "null", "absent"),
)
def test_a_disabling_run_restores_only_over_the_new_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, left: object, outcome: str
) -> None:
    """Anything else is left as it is, and the record is dropped."""
    warnings: list[str] = []
    monkeypatch.setattr(
        compiler_wrappers.AnsibleModule,
        "warn",
        lambda _module, message: warnings.append(message),
    )
    args = _after_a_failed_write(tmp_path, left, "absent")

    result = run_module(compiler_wrappers, args)

    planned = [change["value"] for change in planned_changes(result)]
    assert planned == ([_EARLIER] if outcome == "restored" else []), result
    assert bool(warnings) is (outcome == "warned"), warnings
    assert bool(result["record"]) is (outcome == "restored"), result


def test_a_disabling_run_stops_on_another_value(tmp_path: Path) -> None:
    """A value that is neither text nor a converted copy is not touched."""
    args = _after_a_failed_write(tmp_path, 45, "absent")

    result = fail_module(compiler_wrappers, args)

    assert "is not a string" in str(result["msg"]), result
