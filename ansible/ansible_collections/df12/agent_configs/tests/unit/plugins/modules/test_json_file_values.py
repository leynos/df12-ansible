"""Which stored values ``json_file`` treats as already right, and which it keeps."""

from __future__ import annotations

import decimal
import json
import string
import tempfile
import tomllib
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    json_file,
    toml_file,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

_NON_STANDARD = ("NaN", "Infinity", "-Infinity")
# JSON numbers that a float changes: too large, too small, too precise, and an
# exponent beyond what ``decimal`` itself accepts.
_INEXACT = ("1e999", "1e-400", "0.12345678901234567890", "1e-9999999999999999999")
# Each pair compares equal in Python and is two different values in a file.
_LOOKALIKES = (
    (1, True),
    (0, False),
    (True, 1),
    (1, 1.0),
    (1.0, 1),
    ([1, 0], [True, False]),
    ({"x": [{"y": 1}]}, {"x": [{"y": True}]}),
)


@pytest.mark.parametrize("constant", _NON_STANDARD + _INEXACT)
@pytest.mark.parametrize("state", ["present", "absent"])
def test_a_number_that_would_change_is_refused_untouched(
    tmp_path: Path, constant: str, state: str
) -> None:
    """A number that cannot be written back as it was stops the task.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    constant : str
        Number text that JSON does not allow or a float cannot hold.
    state : str
        The requested state.
    """
    path = tmp_path / "settings.json"
    seed = f'{{"limit": {constant}, "a": 1}}'
    path.write_text(seed, encoding="utf-8")

    assert_module_fails(
        json_file,
        {"path": str(path), "key": "a", "value": 2, "state": state},
        "is not a number this module can write back unchanged",
    )

    assert path.read_text(encoding="utf-8") == seed, "the file must not change"


@settings(max_examples=200, deadline=None)
@given(
    sign=st.sampled_from(["", "-"]),
    whole=st.integers(0, 10**20),
    fraction=st.text(string.digits, min_size=1, max_size=20),
    exponent=st.none() | st.integers(-400, 400),
)
def test_a_decimal_is_kept_exactly_or_refused(
    sign: str, whole: int, fraction: str, exponent: int | None
) -> None:
    """A write elsewhere in the file never alters a number.

    Parameters
    ----------
    sign : str
        An optional minus sign.
    whole : int
        Digits before the point.
    fraction : str
        Digits after the point.
    exponent : int | None
        Power of ten, if the number has one.
    """
    power = "" if exponent is None else f"e{exponent}"
    number = f"{sign}{whole}.{fraction}{power}"
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "settings.json"
        path.write_text(f'{{"limit": {number}, "a": 1}}', encoding="utf-8")
        arguments: dict[str, object] = {"path": str(path), "key": "a", "value": 2}
        if decimal.Decimal(number) == decimal.Decimal(repr(float(number))):
            run_module(json_file, arguments)
        else:
            assert_module_fails(json_file, arguments, "write back unchanged")

        kept = json.loads(path.read_text(encoding="utf-8"), parse_float=decimal.Decimal)
        assert kept["limit"] == decimal.Decimal(number), number


@pytest.mark.parametrize(("stored", "wanted"), _LOOKALIKES)
def test_a_value_of_another_type_is_corrected(
    tmp_path: Path, stored: object, wanted: object
) -> None:
    """``1`` is not ``true``, at any depth.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    stored : object
        Value already in the file.
    wanted : object
        Value the task asks for.
    """
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"a": stored}), encoding="utf-8")
    arguments: dict[str, object] = {"path": str(path), "key": "a", "value": wanted}

    first = run_module(json_file, arguments)
    second = run_module(json_file, arguments)

    assert (first["changed"], second["changed"]) == (True, False), (first, second)
    written = path.read_text(encoding="utf-8")
    assert json.dumps(json.loads(written)["a"]) == json.dumps(wanted), written


def test_toml_file_corrects_an_integer_that_should_be_a_boolean(
    tmp_path: Path,
) -> None:
    """The TOML module shares the comparison.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    """
    path = tmp_path / "config.toml"
    path.write_text("a = 1\n", encoding="utf-8")
    arguments: dict[str, object] = {"path": str(path), "key": "a", "value": True}

    first = run_module(toml_file, arguments)
    second = run_module(toml_file, arguments)

    assert (first["changed"], second["changed"]) == (True, False), (first, second)
    assert path.read_text(encoding="utf-8") == "a = true\n", "the type must change"


@pytest.mark.parametrize(
    "seed",
    ["a = [[1]]\n", "a = [{ b = 1 }]\n"],
    ids=("array-in-array", "table-in-array"),
)
def test_toml_file_corrects_a_value_nested_in_containers(
    tmp_path: Path, seed: str
) -> None:
    """``tomlkit`` wraps what it holds; the comparison looks inside.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    seed : str
        A document with an integer where a boolean is asked for.
    """
    path = tmp_path / "config.toml"
    path.write_text(seed, encoding="utf-8")
    wanted = [[True]] if "[[" in seed else [{"b": True}]
    arguments: dict[str, object] = {"path": str(path), "key": "a", "value": wanted}

    first = run_module(toml_file, arguments)
    second = run_module(toml_file, arguments)

    assert (first["changed"], second["changed"]) == (True, False), (first, second)
    written = tomllib.loads(path.read_text(encoding="utf-8"))
    assert repr(written["a"]) == repr(wanted), written


_KEYS = st.text(string.ascii_letters + ".", min_size=1, max_size=6)
_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=8),
)
_VALUES = st.recursive(
    _SCALARS,
    lambda children: st.one_of(
        st.lists(children, max_size=3),
        st.dictionaries(_KEYS, children, max_size=3),
    ),
    max_leaves=8,
)
_NON_OBJECTS = st.one_of(_SCALARS, st.lists(_VALUES, max_size=3))
_PATHS = st.lists(_KEYS, min_size=1, max_size=4)
_SETTINGS = settings(
    max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)


def _key(parts: list[str]) -> str:
    """Return *parts* as a key argument, escaping the dots inside them."""
    return ".".join(part.replace(".", "\\.") for part in parts)


def _nested(parts: list[str], leaf: object) -> object:
    """Return an object holding *leaf* at the end of *parts*."""
    for part in reversed(parts):
        leaf = {part: leaf}
    return leaf


@_SETTINGS
@given(parts=_PATHS, below=_PATHS, blocker=_NON_OBJECTS)
def test_nothing_is_written_below_a_value_that_is_not_an_object(
    parts: list[str], below: list[str], blocker: object
) -> None:
    """A write fails, and the file keeps its bytes.

    Parameters
    ----------
    parts : list[str]
        Path to the value that is in the way.
    below : list[str]
        Path asked for underneath it.
    blocker : object
        The value in the way.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "settings.json"
        seed = json.dumps(_nested(parts, blocker))
        path.write_text(seed, encoding="utf-8")

        assert_module_fails(
            json_file,
            {"path": str(path), "key": _key(parts + below), "value": "v"},
            "to be a JSON object",
        )

        assert path.read_text(encoding="utf-8") == seed, "the file must not change"


@_SETTINGS
@given(parts=_PATHS, below=_PATHS)
def test_removing_anything_below_a_null_changes_nothing(
    parts: list[str], below: list[str]
) -> None:
    """There is nothing under ``null`` to take out.

    Parameters
    ----------
    parts : list[str]
        Path to the ``null``.
    below : list[str]
        Path asked for underneath it.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "settings.json"
        seed = json.dumps(_nested(parts, None))
        path.write_text(seed, encoding="utf-8")

        result = run_module(
            json_file,
            {"path": str(path), "key": _key(parts + below), "state": "absent"},
        )

        assert result["changed"] is False, result
        assert path.read_text(encoding="utf-8") == seed, "the file must not change"


@_SETTINGS
@given(
    siblings=st.dictionaries(_KEYS, _VALUES, max_size=4),
    part=_KEYS,
    value=st.one_of(st.booleans(), st.integers(), st.text(max_size=8)),
)
def test_a_write_keeps_every_sibling_and_settles(
    siblings: dict[str, object], part: str, value: object
) -> None:
    """Only the selected key moves, and the second run reports no change.

    Parameters
    ----------
    siblings : dict[str, object]
        Other keys of the object being written.
    part : str
        Key to write.
    value : object
        Value to write.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "settings.json"
        path.write_text(json.dumps({"outer": siblings}), encoding="utf-8")
        arguments = {"path": str(path), "key": _key(["outer", part]), "value": value}

        run_module(json_file, arguments)
        second = run_module(json_file, arguments)

        written = json.loads(path.read_text(encoding="utf-8"))["outer"]
        assert second["changed"] is False, second
        assert json.dumps(written, sort_keys=True) == json.dumps(
            {**siblings, part: value}, sort_keys=True
        ), written
