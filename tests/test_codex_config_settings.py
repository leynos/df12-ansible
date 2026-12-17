"""Run the role tasks that write Codex's own settings.

Codex refuses to start when a setting has the wrong type: the
project-instruction budget must be a number, and a tool-shell variable must be
text. It also ignores a top-level ``[env]`` table, with a warning in every
session. These tests run the roles against a temporary home and read back what
Codex would.
"""

from __future__ import annotations

import itertools
import json
import string
import tomllib
import typing as typ

import pytest
from conftest import REPO_ROOT
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path

CONFIG: typ.Final = """\
# Chosen by the owner.
model = "example-model"

[features]
goals = true

[mcp_servers.example]
command = "example"
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return a home holding a Codex configuration and the helper checkout.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.

    Returns
    -------
    Path
        The home directory the roles are pointed at.
    """
    path = tmp_path / "owner"
    (path / ".codex").mkdir(parents=True)
    (path / ".codex/config.toml").write_text(CONFIG, encoding="utf-8")
    (path / ".claude").mkdir()
    helper = path / "git/agent-helper-scripts/notdeadyet"
    helper.parent.mkdir(parents=True)
    helper.write_text("#!/bin/sh\n", encoding="utf-8")
    return path


def _harness(tmp_path: Path, role: str, tasks_from: str | None = None) -> RoleHarness:
    """Return a harness with the native Jinja types the collections require."""
    return RoleHarness(
        tmp_path / "runner",
        f"df12.workstation.{role}",
        config=RoleHarnessConfig(
            collections_path=REPO_ROOT / "ansible/ansible_collections",
            extra_envvars={"ANSIBLE_JINJA2_NATIVE": "True"},
            tasks_from=tasks_from,
        ),
    )


def _variables(home: Path, **overrides: object) -> dict[str, object]:
    """Return the host facts the roles read, with any *overrides*."""
    return {"ansible_env": {"HOME": str(home)}, **overrides}


def _read(home: Path) -> str:
    """Return the Codex configuration under *home*."""
    return (home / ".codex/config.toml").read_text(encoding="utf-8")


def test_the_budget_is_a_top_level_number_and_the_rest_survives(
    tmp_path: Path, home: Path
) -> None:
    """Codex reads the new limit, and every other setting stays as it was.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    harness = _harness(tmp_path, "agent_tools", "codex_instruction_budget")

    harness.idempotence(_variables(home, agent_tools_codex_project_doc_max_bytes=65536))

    text = _read(home)
    document = tomllib.loads(text)
    assert document.pop("project_doc_max_bytes") == 65536, text
    assert document == tomllib.loads(CONFIG), "other settings survive"
    assert "# Chosen by the owner." in text, "comments survive"


def test_the_budget_is_unmanaged_by_default(tmp_path: Path, home: Path) -> None:
    """Without a site value the role leaves Codex's own limit alone.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    harness = _harness(tmp_path, "agent_tools", "codex_instruction_budget")

    result = harness.converge(_variables(home))

    assert result.is_successful(), result
    assert _read(home) == CONFIG, "the file must not change"


def test_tool_shells_get_the_values_as_text_and_the_env_table_goes(
    tmp_path: Path, home: Path
) -> None:
    """The values move to the table Codex reads, and the ignored one goes.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    (home / ".codex/config.toml").write_text(
        CONFIG
        + '\n[env]\nRUSTC_HEARTBEAT_SECS = 45\nSCCACHE_CACHE_SIZE = "120G"\n'
        + '\n[shell_environment_policy.set]\nMOLD_JOBS = "1"\n',
        encoding="utf-8",
    )

    _harness(tmp_path, "sccache_user").idempotence(_variables(home))

    text = _read(home)
    document = tomllib.loads(text)
    policy = document.pop("shell_environment_policy")
    assert document == tomllib.loads(CONFIG), "env goes and nothing else does"
    expected = {
        "MOLD_JOBS": "1",
        "RUSTC_WRAPPER": f"{home}/.local/bin/notdeadyet",
        "RUSTC_HEARTBEAT_SECS": "45",
        "SCCACHE_DIR": f"{home}/.cache/sccache",
        "SCCACHE_CACHE_SIZE": "120G",
    }
    assert policy == {"set": expected}, text


def test_the_wrapper_stays_with_its_other_writer(tmp_path: Path, home: Path) -> None:
    """A role that owns RUSTC_WRAPPER keeps it, and the old table still goes.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    config = home / ".codex/config.toml"
    config.write_text(CONFIG + '\n[env]\nOLD = "1"\n', encoding="utf-8")

    result = _harness(tmp_path, "sccache_user").converge(
        _variables(home, sccache_user_manages_rustc_wrapper=False)
    )

    assert result.is_successful(), result
    document = tomllib.loads(_read(home))
    policy_set = document["shell_environment_policy"]["set"]
    assert "RUSTC_WRAPPER" not in policy_set, "another role writes this key"
    assert "env" not in document, document


@pytest.mark.parametrize(
    ("head", "tail"),
    [
        ("", '\n[env]\nOLD = 1\nOTHER = "2"\n'),
        ('env = { OLD = 1, OTHER = "2" }\n', ""),
        ('env.OLD = 1\nenv.OTHER = "2"\n', ""),
        ("", "\n[env]\n" + "".join(f"KEY_{n} = {n}\n" for n in range(30))),
    ],
    ids=("header-table", "inline-table", "dotted-keys", "long-table"),
)
def test_every_spelling_of_the_ignored_env_table_goes(
    tmp_path: Path, home: Path, head: str, tail: str
) -> None:
    """The role removes the legacy table however the file wrote it.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    head : str
        Legacy settings written ahead of the first table, where an inline table
        or dotted keys are top-level.
    tail : str
        A legacy header table, appended after the other tables, including one
        longer than twenty lines.
    """
    (home / ".codex/config.toml").write_text(head + CONFIG + tail, encoding="utf-8")

    result = _harness(tmp_path, "sccache_user").converge(_variables(home))

    assert result.is_successful(), result
    document = tomllib.loads(_read(home))
    assert "env" not in document, document
    document.pop("shell_environment_policy")
    assert document == tomllib.loads(CONFIG), "nothing else is removed"


# Each example runs a role, so the counts stay small, as in the admission guard
# property tests. The home fixture outlives an example, so every example resets
# the file it reads.
ROLE_SETTINGS: typ.Final = settings(
    max_examples=6,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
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

    result = _harness(_fresh_runner(tmp_path), "sccache_user").converge(
        _variables(home, sccache_user_env_vars=entries)
    )

    assert result.is_successful(), result
    written = tomllib.loads(_read(home))["shell_environment_policy"]["set"]
    assert written == {"EXAMPLE": str(value)}, "the value must be its text form"


@ROLE_SETTINGS
@given(budget=st.one_of(st.integers(min_value=-3, max_value=3), st.integers()))
def test_the_budget_is_written_as_a_number_only_when_it_is_positive(
    tmp_path: Path, home: Path, budget: int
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
    """
    (home / ".codex/config.toml").write_text(CONFIG, encoding="utf-8")
    harness = _harness(
        _fresh_runner(tmp_path), "agent_tools", "codex_instruction_budget"
    )

    result = harness.converge(
        _variables(home, agent_tools_codex_project_doc_max_bytes=budget)
    )

    assert result.is_successful(), result
    if budget > 0:
        written = tomllib.loads(_read(home))["project_doc_max_bytes"]
        assert written == budget, "a positive budget is a top-level integer"
    else:
        assert _read(home) == CONFIG, "a budget of zero or less must not write"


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

    _harness(_fresh_runner(tmp_path), "sccache_user").idempotence(_variables(home))
    _harness(
        _fresh_runner(tmp_path), "agent_tools", "codex_instruction_budget"
    ).idempotence(_variables(home, agent_tools_codex_project_doc_max_bytes=4096))

    text = _read(home)
    document = tomllib.loads(text)
    for managed in ("shell_environment_policy", "project_doc_max_bytes"):
        document.pop(managed)
    assert document == tomllib.loads(original), "unmanaged settings survive"
    assert all(f"# {comment}" in text for comment in comments), "comments survive"
