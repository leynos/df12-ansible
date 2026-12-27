"""Property tests for the settings the roles write into Codex's configuration.

Each example runs a role through the harness, so the example counts stay small,
as in the admission guard property tests. The example tests live in
``test_codex_config_settings.py``.
"""

from __future__ import annotations

import itertools
import json
import string
import tomllib
import typing as typ

from codex_config_support import (
    CONFIG,
    EXISTING_BUDGET,
    harness_for,
    read_config,
    read_config_bytes,
    variables,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from pathlib import Path

pytest_plugins = ("codex_config_support",)

# The home fixture outlives an example, so every example resets the file it reads.
ROLE_SETTINGS: typ.Final = settings(
    max_examples=6,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
MANAGED_KEYS: typ.Final = frozenset({"env", "project_doc_max_bytes"})
_RUNS: typ.Final = itertools.count()


def _fresh_runner(tmp_path: Path) -> Path:
    """Return a runner directory no earlier example used."""
    return tmp_path / f"example-{next(_RUNS)}"


@ROLE_SETTINGS
@given(
    value=st.one_of(
        st.integers(),
        st.booleans(),
        st.floats(allow_nan=False, allow_infinity=False),
        st.sampled_from(["0", "-1", "45", "120G", 'say "hi"', "back\\slash"]),
        st.text(
            alphabet=string.ascii_letters + string.digits + ' _-./:"\\', max_size=12
        ),
    )
)
def test_every_tool_shell_value_is_written_as_its_text_form(
    tmp_path: Path, home: Path, value: object
) -> None:
    """Whatever type the site gives, Codex reads the value back as text.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    value : object
        A scalar the site might supply for an environment variable.
    """
    (home / ".codex/config.toml").write_text(CONFIG, encoding="utf-8")
    entries = [{"key": "EXAMPLE", "value": value}]

    result = harness_for(_fresh_runner(tmp_path), "sccache_user").converge(
        variables(home, sccache_user_env_vars=entries)
    )

    assert result.is_successful(), result
    written = tomllib.loads(read_config(home))["shell_environment_policy"]["set"]
    assert written == {"EXAMPLE": str(value)}, "the value must be its text form"


@ROLE_SETTINGS
@given(
    budget=st.one_of(st.integers(min_value=-3, max_value=3), st.integers()),
    has_budget=st.booleans(),
)
def test_the_budget_is_written_as_a_number_only_when_it_is_positive(
    tmp_path: Path, home: Path, budget: int, has_budget: bool
) -> None:
    """A positive budget is a top-level integer; anything else leaves the file.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    budget : int
        The site's byte budget, including zero and negative numbers.
    has_budget : bool
        Whether the file already holds a budget the site did not choose.
    """
    seed = f"{EXISTING_BUDGET}{CONFIG}" if has_budget else CONFIG
    (home / ".codex/config.toml").write_text(seed, encoding="utf-8")
    harness = harness_for(
        _fresh_runner(tmp_path), "agent_tools", "codex_instruction_budget"
    )

    result = harness.converge(
        variables(home, agent_tools_codex_project_doc_max_bytes=budget)
    )

    assert result.is_successful(), result
    if budget > 0:
        written = tomllib.loads(read_config(home))["project_doc_max_bytes"]
        assert written == budget, "a positive budget is written"
        assert type(written) is int, "a positive budget is a top-level integer"
    else:
        assert read_config_bytes(home) == seed.encode(), (
            "a budget of zero or less must not write"
        )


_SETTING_KEYS: typ.Final = st.from_regex(r"[a-z]{1,6}", fullmatch=True).filter(
    lambda key: key not in MANAGED_KEYS
)
_SETTING_VALUES: typ.Final = st.one_of(
    st.integers(min_value=-1000, max_value=1000),
    st.text(alphabet=string.ascii_letters + string.digits, max_size=8),
)
_COMMENTS: typ.Final = st.text(alphabet=string.ascii_letters + " ", max_size=20).map(
    str.strip
)


@ROLE_SETTINGS
@given(
    generated=st.tuples(
        st.dictionaries(_SETTING_KEYS, _SETTING_VALUES, max_size=4),
        st.dictionaries(_SETTING_KEYS, _SETTING_VALUES, max_size=3),
        st.lists(_COMMENTS.filter(bool), max_size=3),
    )
)
def test_other_settings_and_comments_survive_every_role_run(
    tmp_path: Path,
    home: Path,
    generated: tuple[dict[str, object], dict[str, object], list[str]],
) -> None:
    """Both roles leave every setting and comment they do not manage alone.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    generated : tuple[dict[str, object], dict[str, object], list[str]]
        Top-level settings, settings in a table, and comment lines placed ahead
        of them, none of which the roles manage.
    """
    top, table, comments = generated
    lines = [f"# {comment}" for comment in comments]
    lines += [f"{key} = {json.dumps(value)}" for key, value in top.items()]
    if table:
        lines.append("[other_table]")
        lines += [f"{key} = {json.dumps(value)}" for key, value in table.items()]
    original = "\n".join(lines) + "\n"
    (home / ".codex/config.toml").write_text(original, encoding="utf-8")

    harness_for(_fresh_runner(tmp_path), "sccache_user").idempotence(variables(home))
    harness_for(
        _fresh_runner(tmp_path), "agent_tools", "codex_instruction_budget"
    ).idempotence(variables(home, agent_tools_codex_project_doc_max_bytes=4096))

    text = read_config(home)
    document = tomllib.loads(text)
    for managed in ("shell_environment_policy", "project_doc_max_bytes"):
        document.pop(managed)
    assert document == tomllib.loads(original), "unmanaged settings survive"
    assert all(f"# {comment}" in text for comment in comments), "comments survive"
