"""Tests for recognizing converted lists and mappings, and finishing repairs.

A writer may order a mapping's keys differently, which changes nothing about
the value. A type that differs at any depth does.
"""

from __future__ import annotations

import ast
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
    FORMATS,
    apply_planned,
    converted_value,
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
    import collections.abc as cabc
    import random
    from pathlib import Path

# Conversions of a mapping, whose key order no writer has to keep.
_MAPPINGS: typ.Final = (
    "{'z': 1, 'a': 2}",
    "{'z': {'y': True, 'b': [1, {'d': 1.5, 'c': 'x'}]}, 'a': []}",
)


def _reordered(value: object, shuffle: cabc.Callable[[list], None]) -> object:
    """Return *value* with the keys of every mapping in another order."""
    match value:
        case dict():
            items = list(value.items())
            shuffle(items)
            return {key: _reordered(item, shuffle) for key, item in items}
        case list():
            return [_reordered(item, shuffle) for item in value]
        case _:
            return value


@pytest.mark.parametrize("form", FORMATS)
@pytest.mark.parametrize("written", _MAPPINGS)
def test_a_converted_mapping_is_ours_whatever_its_key_order(
    tmp_path: Path, form: str, written: str
) -> None:
    """A writer may sort keys, which changes nothing about the value.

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
    store_value(path, form, _reordered(converted_value(written), list.reverse))

    apply_planned(run_module(compiler_wrappers, args))

    assert stored_env(path, form) == {"FLAG": written, "MINE": 7}, "rewritten as text"


@pytest.mark.parametrize("error", [MemoryError, RecursionError])
def test_text_too_large_to_convert_is_not_a_conversion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    """The value is refused like any other, not reported as a crash.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    monkeypatch : pytest.MonkeyPatch
        Makes the conversion fail.
    error : type[Exception]
        How it fails.
    """
    path, args = recorded_arguments(tmp_path, "json", "True")
    store_value(path, "json", value=True)

    def refuse(_text: str) -> object:
        """Fail as the conversion would."""
        raise error

    monkeypatch.setattr(ast, "literal_eval", refuse)

    failure = fail_module(compiler_wrappers, args)

    assert "is not a string" in str(failure["msg"]), failure


_LEAVES: typ.Final = st.one_of(
    st.booleans(),
    st.integers(min_value=-(2**62), max_value=2**62),
    st.floats(allow_nan=False, allow_infinity=False),
    st.none(),
    st.text(max_size=5),
)
_CONTAINERS: typ.Final = st.recursive(
    st.lists(_LEAVES, max_size=3)
    | st.dictionaries(st.text(max_size=5), _LEAVES, max_size=3),
    lambda inner: (
        st.lists(inner | _LEAVES, max_size=3)
        | st.dictionaries(st.text(max_size=5), inner | _LEAVES, max_size=3)
    ),
    max_leaves=8,
)


@given(value=_CONTAINERS, order=st.randoms(use_true_random=False))
def test_a_converted_container_is_repaired_in_any_key_order(
    tmp_path_factory: pytest.TempPathFactory, value: object, order: random.Random
) -> None:
    """Nested lists and mappings are recognized however their keys are ordered.

    Parameters
    ----------
    tmp_path_factory : pytest.TempPathFactory
        Supplies a fresh directory for each example.
    value : object
        The converted value.
    order : random.Random
        Shuffles the stored keys.
    """
    written = str(value)
    path, args = recorded_arguments(tmp_path_factory.mktemp("nested"), "json", written)
    store_value(path, "json", _reordered(value, order.shuffle))

    apply_planned(run_module(compiler_wrappers, args))

    assert stored_env(path, "json")["FLAG"] == written, "rewritten as text"


@given(
    leaves=st.sampled_from([
        (True, 1),
        (1, True),
        (False, 0),
        (45, 45.0),
        (45.0, 45),
        (1, "1"),
        (None, False),
    ]),
    levels=st.lists(st.booleans(), min_size=1, max_size=4),
)
def test_a_type_that_differs_at_depth_is_refused(
    tmp_path_factory: pytest.TempPathFactory,
    leaves: tuple[object, object],
    levels: list[bool],
) -> None:
    """Equal values of another type, however deep, may be the user's.

    Parameters
    ----------
    tmp_path_factory : pytest.TempPathFactory
        Supplies a fresh directory for each example.
    leaves : tuple[object, object]
        The converted leaf and the one in the file.
    levels : list[bool]
        The containers around it: a list where true, else a mapping.
    """
    converted, stored = leaves
    for is_list in levels:
        converted = [converted] if is_list else {"k": converted}
        stored = [stored] if is_list else {"k": stored}
    path, args = recorded_arguments(
        tmp_path_factory.mktemp("near"), "json", str(converted)
    )
    store_value(path, "json", stored)
    before = path.read_bytes()

    failure = fail_module(compiler_wrappers, args)

    assert "is not a string" in str(failure["msg"]), failure
    assert path.read_bytes() == before, "the file must not change"


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize("prior", ["True", "mine", None])
def test_an_interrupted_repair_of_a_dropped_setting_can_finish(
    tmp_path: Path, state: str, prior: str | None
) -> None:
    """The record stays until a run has seen the file repaired, then goes.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    state : str
        ``present`` with the setting omitted, or ``absent``.
    prior : str or None
        The value before the takeover.
    """
    path, args = recorded_arguments(tmp_path, "json", "True", state)
    record = tmp_path / "handover.json"
    save_record(str(record), [Entry(str(path), "json", FLAG_KEY, prior, "True")])
    args["settings"] = []
    store_value(path, "json", value=True)

    failed = run_module(compiler_wrappers, args)  # its edits never reach the file
    retried = run_module(compiler_wrappers, args)
    kept = record.exists() and FLAG_KEY in record.read_text(encoding="utf-8")
    apply_planned(retried)
    finished = run_module(compiler_wrappers, args)

    assert retried["changes"] == failed["changes"] != [], retried
    assert retried["complete"] is False, retried
    assert kept, "the record still describes the setting"
    assert finished["changes"] == [], finished
    assert finished["complete"] is True, finished
    assert finished["record"] == [], finished


@pytest.mark.parametrize("form", FORMATS)
@pytest.mark.parametrize(
    ("written", "stored"),
    [
        ("[1]", [2]),
        ("[1]", [1, 1]),
        ("{'k': 'x'}", {"k": "y"}),
        ("{'k': [True, {'n': 1.5}]}", {"k": [True, {"n": 2.5}]}),
    ],
    ids=("list-item", "list-length", "mapping-value", "value-at-depth"),
)
def test_a_container_of_other_values_is_refused_and_untouched(
    tmp_path: Path, form: str, written: str, stored: object
) -> None:
    """The same shape and types with another value may be the user's.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    form : str
        The file's format.
    written : str
        The text the record says was written.
    stored : object
        The value in the file.
    """
    path, args = recorded_arguments(tmp_path, form, written)
    store_value(path, form, stored)
    before = path.read_bytes()

    failure = fail_module(compiler_wrappers, args)

    assert "is not a string" in str(failure["msg"]), failure
    assert path.read_bytes() == before, "the file must not change"
