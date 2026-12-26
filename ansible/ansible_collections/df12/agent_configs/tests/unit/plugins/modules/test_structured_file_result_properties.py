"""Property tests for the value ``toml_file`` reports to Ansible.

Whatever value is managed, the module must report plain data equal to what the
file then holds. The named shapes live in ``test_structured_file_results``;
these tests draw values of any depth and mixture, and documents with the TOML
types, such as dates, that a task cannot supply.
"""

from __future__ import annotations

import datetime as dt
import tempfile
import tomllib
from pathlib import Path

import tomlkit
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.modules import toml_file
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module_to_its_output,
)
from hypothesis import example, given
from hypothesis import strategies as st

# Other control characters are left out: ``tomlkit`` may write an escape character
# as ``\\e``, which is TOML 1.1, and ``tomllib`` cannot read that back.
_TEXT = st.text(
    st.characters(exclude_categories=("Cs", "Cc"), include_characters="\t\n\r"),
    max_size=8,
)
# What a task can supply: JSON without null, which TOML does not have.
_SCALAR = st.one_of(
    st.booleans(),
    st.integers(-(2**63), 2**63 - 1),
    st.floats(allow_nan=False, allow_infinity=False),
    _TEXT,
)
_DATE_OR_TIME = st.one_of(
    st.dates(),
    st.times(),
    st.datetimes(),
    st.datetimes(timezones=st.just(dt.UTC)),
)
_PLAIN = frozenset({
    bool,
    int,
    float,
    str,
    dt.date,
    dt.time,
    dt.datetime,
})


def _nested(leaves: st.SearchStrategy[object]) -> st.SearchStrategy[object]:
    """Draw lists and tables of any mixture over the given leaves.

    Returns
    -------
    st.SearchStrategy[object]
        A leaf, a list or a table.
    """
    return st.recursive(
        leaves,
        lambda inner: st.one_of(
            st.lists(inner, max_size=3), st.dictionaries(_TEXT, inner, max_size=3)
        ),
        max_leaves=8,
    )


def _wrappers(value: object) -> list[type]:
    """List the types in a value that are not exactly plain ones.

    Returns
    -------
    list[type]
        Every such type, at any depth; empty for plain data.
    """
    if type(value) is dict:
        return [kind for item in value.items() for kind in _wrappers(list(item))]
    if type(value) is list:
        return [kind for item in value for kind in _wrappers(item)]
    return [] if type(value) in _PLAIN else [type(value)]


@given(value=_nested(_SCALAR))
@example(value=[[1, "x"], [{"a": [1.5, True]}], []])
@example(value=[{"a": 1}, {"b": {"c": [{}]}}])
@example(value='quote " backslash \\ newline \n tab \t')
def test_the_reported_value_is_what_the_file_holds(value: object) -> None:
    """A written value and an unchanged one are both reported as supplied.

    Parameters
    ----------
    value : object
        Value to manage at ``t.v``.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.toml"
        path.write_text("# mine\n[t]\nx = 1\n", encoding="utf-8")
        arguments = {"path": str(path), "key": "t.v", "value": value}

        first = run_module_to_its_output(toml_file, arguments)
        held = tomllib.loads(path.read_text(encoding="utf-8"))["t"]["v"]
        second = run_module_to_its_output(toml_file, arguments)

    assert held == value, f"wrong value written: {held!r}"
    assert first["value"] == value, f"wrong value reported: {first}"
    assert first["changed"] is True, f"no change reported: {first}"
    assert second["value"] == value, f"wrong value reported again: {second}"
    assert second["changed"] is False, f"the second run changed it: {second}"


@given(value=_nested(st.one_of(_SCALAR, _DATE_OR_TIME)))
@example(value=[dt.date(2026, 1, 2), {"at": dt.time(3, 4), "n": [1, "x"]}])
def test_unwrapping_leaves_only_plain_types(value: object) -> None:
    """A parsed document unwraps to what ``tomllib`` reads from it.

    Parameters
    ----------
    value : object
        Value to hold under one key, dates and times included.
    """
    document = tomlkit.dumps({"v": value})

    unwrapped = common.unwrap_toml(tomlkit.parse(document))

    assert _wrappers(unwrapped) == [], f"wrapper types left in {unwrapped!r}"
    assert unwrapped == tomllib.loads(document), f"wrong data from {document!r}"
