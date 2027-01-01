"""Tests for repairing values an earlier hand-over stored with another type.

Ansible can turn the text ``"True"`` into a boolean on its way into a file.
The record says what text was written, so exactly that conversion of it is
ours to rewrite; any other value that is not text stays refused.
"""

from __future__ import annotations

import ast
import json
import tomllib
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
    planned_changes,
    write_change,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from pathlib import Path

_KEY: typ.Final = "env.FLAG"
_FORMATS: typ.Final = ("json", "toml")
# Texts that Ansible's conversion turns into something else.
_CONVERTIBLE: typ.Final = ("True", "False", "45", "0x1F", "1.0", "1e3", "[1]", "(1,)")


def _stored(path: Path, form: str, value: object) -> None:
    """Write ``env.FLAG`` holding *value*, beside an entry added by hand."""
    if form == "json":
        path.write_text(json.dumps({"env": {"FLAG": value, "MINE": 7}}), "utf-8")
    else:
        literal = json.dumps(value)
        path.write_text(f"[env]\nFLAG = {literal}\nMINE = 7\n", "utf-8")


def _env(path: Path, form: str) -> dict[str, object]:
    """Return the stored ``env`` table."""
    text = path.read_text(encoding="utf-8")
    return (json.loads if form == "json" else tomllib.loads)(text)["env"]


def _arguments(
    directory: Path, form: str, written: str, state: str = "present"
) -> tuple[Path, dict[str, object]]:
    """Return the managed file and arguments, with a record of *written*."""
    path = directory / f"settings.{form}"
    record = directory / "handover.json"
    save_record(str(record), [Entry(str(path), form, _KEY, None, written)])
    setting = {"path": str(path), "format": form, "key": _KEY, "value": written}
    return path, {"state": state, "record": str(record), "settings": [setting]}


def _apply(result: dict[str, object]) -> None:
    """Make the edits the module planned."""
    for change in planned_changes(result):
        write_change(change)


def _converted(text: str) -> object:
    """Return what Ansible makes of *text*."""
    return ast.literal_eval(text)


@pytest.mark.parametrize("form", _FORMATS)
@pytest.mark.parametrize("written", _CONVERTIBLE)
def test_a_converted_value_is_rewritten_as_text(
    tmp_path: Path, form: str, written: str
) -> None:
    """The next run repairs it, and the one after changes nothing.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    form : str
        The file's format.
    written : str
        The text the record says was written.
    """
    path, args = _arguments(tmp_path, form, written)
    _stored(path, form, _converted(written))  # a tuple is stored as a list

    first = run_module(compiler_wrappers, args)
    _apply(first)
    second = run_module(compiler_wrappers, args)

    assert [c["value"] for c in planned_changes(first)] == [written], first
    assert _env(path, form) == {"FLAG": written, "MINE": 7}, "only ours changes"
    assert second["changes"] == [], second
    assert second["changed"] is False, second


@pytest.mark.parametrize("form", _FORMATS)
def test_a_converted_value_can_be_given_back(tmp_path: Path, form: str) -> None:
    """Disabling recognizes it too, and removes what the takeover added.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    form : str
        The file's format.
    """
    path, args = _arguments(tmp_path, form, "True", "absent")
    _stored(path, form, value=True)

    first = run_module(compiler_wrappers, args)
    _apply(first)
    finished = run_module(compiler_wrappers, args)

    assert [c["state"] for c in planned_changes(first)] == ["absent"], first
    assert finished["complete"] is True, finished
    assert _env(path, form) == {"MINE": 7}, "only ours is removed"


@pytest.mark.parametrize("form", _FORMATS)
def test_a_converted_value_gives_way_to_the_users_earlier_one(
    tmp_path: Path, form: str
) -> None:
    """Disabling restores what the takeover displaced, then drops the record.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    form : str
        The file's format.
    """
    path, args = _arguments(tmp_path, form, "True", "absent")
    record = str(args["record"])
    save_record(record, [Entry(str(path), form, _KEY, "mine", "True")])
    _stored(path, form, value=True)

    first = run_module(compiler_wrappers, args)
    _apply(first)
    finished = run_module(compiler_wrappers, args)

    assert first["complete"] is False, first
    assert _env(path, form)["FLAG"] == "mine", "the earlier value is back"
    assert finished["complete"] is True, finished
    assert not (tmp_path / "handover.json").exists(), "the record is removed"


def test_a_converted_value_is_recognized_when_the_setting_changes(
    tmp_path: Path,
) -> None:
    """The file is judged by what the record says was written, not by the new text.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    """
    path, args = _arguments(tmp_path, "json", "45")
    save_record(str(args["record"]), [Entry(str(path), "json", _KEY, "mine", "True")])
    _stored(path, "json", value=True)

    result = run_module(compiler_wrappers, args)
    _apply(result)

    assert _env(path, "json")["FLAG"] == "45", "the new text is installed"
    record = typ.cast("list[dict[str, object]]", result["record"])
    assert [(e["prior"], e["managed"]) for e in record] == [("mine", "45")], record


@pytest.mark.parametrize("state", ["present", "absent"])
def test_a_converted_value_equal_to_the_prior_is_rewritten(
    tmp_path: Path, state: str
) -> None:
    """A value the takeover found already in place is repaired as well.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    state : str
        The direction of the run.
    """
    path, args = _arguments(tmp_path, "json", "True", state)
    save_record(str(args["record"]), [Entry(str(path), "json", _KEY, "True", "True")])
    _stored(path, "json", value=True)

    _apply(run_module(compiler_wrappers, args))

    assert _env(path, "json")["FLAG"] == "True", "rewritten as text"


@pytest.mark.parametrize("form", _FORMATS)
@pytest.mark.parametrize(
    ("written", "stored"),
    [(None, True), ("True", False), ("True", 1), ("45", 45.0), ("1", True)],
    ids=("unrecorded", "other-bool", "int-for-bool", "float-for-int", "bool-for-int"),
)
def test_any_other_value_is_refused_and_untouched(
    tmp_path: Path, form: str, written: str | None, stored: object
) -> None:
    """It may be the user's.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    form : str
        The file's format.
    written : str or None
        The recorded text, or ``None`` for no record of the key.
    stored : object
        The value in the file.
    """
    path, args = _arguments(tmp_path, form, written or "True")
    if written is None:
        save_record(str(args["record"]), [])
    _stored(path, form, stored)
    before = path.read_bytes()

    failure = fail_module(compiler_wrappers, args)

    assert "is not a string" in str(failure["msg"]), failure
    assert path.read_bytes() == before, "the file must not change"


@given(
    value=st.one_of(
        st.booleans(),
        st.integers(min_value=-(2**62), max_value=2**62),
        st.floats(allow_nan=False, allow_infinity=False),
        st.none(),
    )
)
def test_what_conversion_makes_of_recorded_text_is_repaired(
    tmp_path_factory: pytest.TempPathFactory, value: object
) -> None:
    """Every scalar Ansible can make of a text is rewritten as that text.

    Parameters
    ----------
    tmp_path_factory : pytest.TempPathFactory
        Supplies a fresh directory for each example.
    value : object
        The converted value found in the file.
    """
    written = str(value)
    path, args = _arguments(tmp_path_factory.mktemp("stored"), "json", written)
    _stored(path, "json", value)

    _apply(run_module(compiler_wrappers, args))

    assert _env(path, "json")["FLAG"] == written, "rewritten as text"
