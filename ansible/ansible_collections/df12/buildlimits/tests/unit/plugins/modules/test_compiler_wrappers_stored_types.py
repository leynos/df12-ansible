"""Tests for repairing values an earlier hand-over stored with another type.

Ansible can turn the text ``"True"`` into a boolean on its way into a file.
The record says what text was written, so exactly that conversion of it is
ours to rewrite; any other value that is not text stays refused.
"""

from __future__ import annotations

import json
import typing as typ

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_files import (
    read_current,
    save_record,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_handover import (
    Entry,
    Reading,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.wrapper_values import (
    reading_of,
)
from ansible_collections.df12.buildlimits.plugins.modules import compiler_wrappers
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.compiler_wrappers_fixtures import (
    FLAG_KEY,
    FORMATS,
    apply_planned,
    converted_value,
    planned_changes,
    recorded_arguments,
    store_value,
    stored_env,
)
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules.module_test_utils import (
    fail_module,
    run_module,
)
from hypothesis import given
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from pathlib import Path

# Texts that Ansible's conversion turns into something else.
_CONVERTIBLE: typ.Final = ("True", "False", "45", "0x1F", "1.0", "1e3", "[1]", "(1,)")


@pytest.mark.parametrize("form", FORMATS)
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
    path, args = recorded_arguments(tmp_path, form, written)
    store_value(path, form, converted_value(written))  # a tuple is stored as a list

    first = run_module(compiler_wrappers, args)
    apply_planned(first)
    second = run_module(compiler_wrappers, args)

    assert [c["value"] for c in planned_changes(first)] == [written], first
    assert stored_env(path, form) == {"FLAG": written, "MINE": 7}, "only ours changes"
    assert second["changes"] == [], second
    assert second["changed"] is False, second


@pytest.mark.parametrize("form", FORMATS)
def test_a_converted_value_can_be_given_back(tmp_path: Path, form: str) -> None:
    """Disabling recognizes it too, and removes what the takeover added.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    form : str
        The file's format.
    """
    path, args = recorded_arguments(tmp_path, form, "True", "absent")
    store_value(path, form, value=True)

    first = run_module(compiler_wrappers, args)
    apply_planned(first)
    finished = run_module(compiler_wrappers, args)

    assert [c["state"] for c in planned_changes(first)] == ["absent"], first
    assert finished["complete"] is True, finished
    assert stored_env(path, form) == {"MINE": 7}, "only ours is removed"


@pytest.mark.parametrize("form", FORMATS)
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
    path, args = recorded_arguments(tmp_path, form, "True", "absent")
    record = str(args["record"])
    save_record(record, [Entry(str(path), form, FLAG_KEY, "mine", "True")])
    store_value(path, form, value=True)

    first = run_module(compiler_wrappers, args)
    apply_planned(first)
    finished = run_module(compiler_wrappers, args)

    assert first["complete"] is False, first
    assert stored_env(path, form)["FLAG"] == "mine", "the earlier value is back"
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
    path, args = recorded_arguments(tmp_path, "json", "45")
    save_record(
        str(args["record"]), [Entry(str(path), "json", FLAG_KEY, "mine", "True")]
    )
    store_value(path, "json", value=True)

    result = run_module(compiler_wrappers, args)
    apply_planned(result)

    assert stored_env(path, "json")["FLAG"] == "45", "the new text is installed"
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
    path, args = recorded_arguments(tmp_path, "json", "True", state)
    save_record(
        str(args["record"]), [Entry(str(path), "json", FLAG_KEY, "True", "True")]
    )
    store_value(path, "json", value=True)

    apply_planned(run_module(compiler_wrappers, args))

    assert stored_env(path, "json")["FLAG"] == "True", "rewritten as text"


@pytest.mark.parametrize("form", FORMATS)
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
    path, args = recorded_arguments(tmp_path, form, written or "True")
    if written is None:
        save_record(str(args["record"]), [])
    store_value(path, form, stored)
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
    path, args = recorded_arguments(tmp_path_factory.mktemp("stored"), "json", written)
    store_value(path, "json", value)

    apply_planned(run_module(compiler_wrappers, args))

    assert stored_env(path, "json")["FLAG"] == written, "rewritten as text"


def test_the_supplied_format_wins_over_the_recorded_one(tmp_path: Path) -> None:
    """A file that changed format is read as the setting now describes it.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    """
    path, args = recorded_arguments(tmp_path, "json", "True")
    save_record(str(args["record"]), [Entry(str(path), "toml", FLAG_KEY, None, "True")])
    store_value(path, "json", value=True)

    result = run_module(compiler_wrappers, args)

    assert [c["format"] for c in planned_changes(result)] == ["json"], result


# What the file holds under the key, against what the record says was written.
# A null is absent unless it is what conversion makes of the recorded text,
# and a key that is not there is never a conversion of anything.
_NOTHING_THERE: typ.Final = pytest.mark.parametrize(
    ("written", "stored"),
    [("True", "null"), ("True", "missing"), ("None", "missing")],
)


def _arrange_nothing_there(
    directory: Path, written: str, stored: str, state: str
) -> tuple[Path, dict[str, object]]:
    """Record a prior value for a key that holds ``null`` or is not there."""
    path, args = recorded_arguments(directory, "json", written, state)
    save_record(
        str(args["record"]), [Entry(str(path), "json", FLAG_KEY, "mine", written)]
    )
    table = {"MINE": 7} | ({"FLAG": None} if stored == "null" else {})
    path.write_text(json.dumps({"env": table}), encoding="utf-8")
    return path, args


@_NOTHING_THERE
@pytest.mark.parametrize("state", ["absent", "present"], ids=("disabled", "omitted"))
def test_an_absent_value_is_left_alone_when_given_back(
    tmp_path: Path, written: str, stored: str, state: str
) -> None:
    """Nothing is restored over a value the user removed.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    written : str
        The recorded text.
    stored : str
        Whether the key holds ``null`` or is missing.
    state : str
        ``absent``, or ``present`` with the setting omitted.
    """
    path, args = _arrange_nothing_there(tmp_path, written, stored, state)
    args["settings"] = []
    before = path.read_bytes()

    result = run_module(compiler_wrappers, args)

    assert result["changes"] == [], result
    assert result["record"] == [], result
    assert result["complete"] is True, result
    assert path.read_bytes() == before, "planning writes nothing to the file"


@_NOTHING_THERE
def test_an_absent_value_is_written_once_when_taken_over(
    tmp_path: Path, written: str, stored: str
) -> None:
    """The managed text is installed, and the earlier value stays recorded.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    written : str
        The recorded and supplied text.
    stored : str
        Whether the key holds ``null`` or is missing.
    """
    _path, args = _arrange_nothing_there(tmp_path, written, stored, "present")

    result = run_module(compiler_wrappers, args)
    planned = [(c["state"], c["value"]) for c in planned_changes(result)]

    assert planned == [("present", written)], result
    record = typ.cast("list[dict[str, object]]", result["record"])
    assert [(e["prior"], e["managed"]) for e in record] == [("mine", written)], record


@pytest.mark.parametrize("form", FORMATS)
@pytest.mark.parametrize(
    ("stored", "expected"),
    [(True, Reading(None, "True")), ("True", Reading("True", None))],
    ids=("converted", "text"),
)
def test_reading_a_setting_leaves_the_file_as_it_was(
    tmp_path: Path, form: str, stored: object, expected: Reading
) -> None:
    """The reader says what the file holds and changes nothing.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    form : str
        The file's format.
    stored : object
        The value in the file.
    expected : Reading
        What the reader reports, never the recorded text as the file's own.
    """
    path = tmp_path / f"settings.{form}"
    store_value(path, form, stored)
    before = path.read_bytes(), path.stat().st_mtime_ns

    node = read_current(str(path), form, FLAG_KEY)
    reading = reading_of(node, "True", (str(path), FLAG_KEY))

    assert reading == expected, reading
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before, "only a read"
