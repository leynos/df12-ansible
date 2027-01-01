"""Property tests for ``codex_cli_env`` over generated Codex configurations.

Bounds: up to four variables, named by one to eight capitals or underscores;
text values of up to twenty printable ASCII characters; booleans; integers within
``2**53`` of zero; finite floats. A document holds up to three MCP servers,
each with its own ``env`` table, up to three variables already in
``shell_environment_policy.set``, and optionally the top-level ``env`` table.
"""

from __future__ import annotations

import tempfile
import tomllib
import typing as typ
from pathlib import Path

import pytest
import tomlkit
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_env
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)
from hypothesis import given, settings
from hypothesis import strategies as st

type Values = dict[str, str | int | float | bool]

_NAMES: typ.Final = st.text("ABCDEFGHIJ_", min_size=1, max_size=8)
_TEXT: typ.Final = st.text(
    st.characters(min_codepoint=32, max_codepoint=126), max_size=20
)
_SCALARS: typ.Final = st.one_of(
    _TEXT,
    st.booleans(),
    st.integers(min_value=-(2**53), max_value=2**53),
    st.floats(allow_nan=False, allow_infinity=False),
)
_VARIABLES: typ.Final = st.dictionaries(_NAMES, _SCALARS, min_size=1, max_size=4)
_ENV: typ.Final = st.dictionaries(_NAMES, _TEXT, max_size=3)
_SERVERS: typ.Final = st.dictionaries(
    st.sampled_from(["alpha", "beta", "gamma"]),
    st.fixed_dictionaries({"command": _TEXT, "env": _ENV}),
    max_size=3,
)


@st.composite
def _documents(draw: st.DrawFn) -> dict[str, typ.Any]:
    """Generate a Codex configuration.

    Returns
    -------
    dict[str, Any]
        The document as plain data.
    """
    document: dict[str, typ.Any] = {
        "model": draw(_TEXT),
        "mcp_servers": draw(_SERVERS),
        "shell_environment_policy": {"inherit": "core", "set": draw(_ENV)},
    }
    if draw(st.booleans()):
        document["env"] = draw(_ENV)
    return document


def _converge(
    document: dict[str, typ.Any], variables: Values, **options: object
) -> tuple[dict[str, typ.Any], list[bool], bytes]:
    """Write *document*, then run the module twice over it.

    Returns
    -------
    tuple[dict[str, Any], list[bool], bytes]
        The document read back, each run's ``changed`` and the final bytes.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.toml"
        path.write_text(tomlkit.dumps(document), encoding="utf-8")
        args = {"path": str(path), "variables": variables, **options}
        changed = [bool(run_module(codex_cli_env, dict(args))["changed"])]
        first = path.read_bytes()
        changed.append(bool(run_module(codex_cli_env, dict(args))["changed"]))
        assert path.read_bytes() == first, "a second run must not rewrite the file"
        return tomllib.loads(first.decode()), changed, first


def _outside_the_table(document: dict[str, typ.Any]) -> dict[str, typ.Any]:
    """Return everything the module has no business with.

    Returns
    -------
    dict[str, Any]
        The document without ``env`` and ``shell_environment_policy.set``.
    """
    kept = {name: value for name, value in document.items() if name != "env"}
    policy = dict(kept.get("shell_environment_policy", {}))
    policy.pop("set", None)
    return {**kept, "shell_environment_policy": policy}


def _check_present(document: dict[str, typ.Any], variables: Values) -> None:
    """State what a ``present`` run, repeated, must leave behind."""
    result, changed, _bytes = _converge(document, variables)
    expected = {name: str(value) for name, value in variables.items()}
    before = document["shell_environment_policy"]["set"]
    table = result["shell_environment_policy"]["set"]

    assert changed[1] is False, "the second run reports no change"
    assert "env" not in result, "the ignored table is gone after one run"
    assert _outside_the_table(result) == _outside_the_table(document), result
    assert table == {**before, **expected}, table


@settings(max_examples=40, deadline=None)
@given(document=_documents(), variables=_VARIABLES)
def test_present_writes_text_once_and_touches_nothing_else(
    document: dict[str, typ.Any], variables: Values
) -> None:
    """Numbers are stored as their text, and other tables survive.

    Parameters
    ----------
    document : dict[str, Any]
        The configuration before the run.
    variables : Values
        The variables to manage.
    """
    _check_present(document, variables)


@settings(max_examples=40, deadline=None)
@given(document=_documents(), variables=_VARIABLES)
def test_present_then_absent_removes_only_the_named_variables(
    document: dict[str, typ.Any], variables: Values
) -> None:
    """Variables that were not named keep their values.

    Parameters
    ----------
    document : dict[str, Any]
        The configuration before the runs.
    variables : Values
        The variables set and then removed.
    """
    after, _changed, _bytes = _converge(document, variables)

    result, changed, _bytes = _converge(after, variables, state="absent")

    before = document["shell_environment_policy"]["set"]
    kept = {name: value for name, value in before.items() if name not in variables}
    assert changed[1] is False, "the second removal reports no change"
    assert result["shell_environment_policy"]["set"] == kept, result
    assert _outside_the_table(result) == _outside_the_table(document), result


def test_the_properties_catch_a_writer_that_strips_server_environments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A planted fault in the module fails the preservation property.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Plants the fault.
    """
    real = codex_cli_env._apply

    def faulty(module: object, path: str, values: dict[str, str]) -> object:
        """Change the document, then drop every server's ``env`` too.

        Returns
        -------
        object
            The planned change.
        """
        plan = real(module, path, values)
        for server in plan.document.get("mcp_servers", {}).values():
            server.pop("env", None)
        return plan

    monkeypatch.setattr(codex_cli_env, "_apply", faulty)
    document = {
        "mcp_servers": {"alpha": {"command": "a", "env": {"TOKEN": "t"}}},
        "shell_environment_policy": {"inherit": "core", "set": {}},
    }

    with pytest.raises(AssertionError):
        _check_present(document, {"A": 1})
