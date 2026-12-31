"""Test the module that manages the environment of Codex tool shells."""

from __future__ import annotations

import sys
import tomllib
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_env
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path

_OTHER: typ.Final = """\
# Chosen by the owner.
model = "example-model"

[mcp_servers.example]
command = "example"

[mcp_servers.example.env]
TOKEN_FILE = "/x"
"""


def _document(path: Path) -> dict[str, typ.Any]:
    """Return the stored configuration as Codex would read it."""
    return tomllib.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def config(tmp_path: Path) -> Path:
    """Return a configuration holding settings the module must not touch.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.

    Returns
    -------
    Path
        The configuration file.
    """
    path = tmp_path / "config.toml"
    path.write_text(_OTHER, encoding="utf-8")
    return path


def test_variables_are_written_as_text_once_and_the_rest_survives(
    config: Path,
) -> None:
    """Numbers become text, a second run is unchanged and nothing else moves.

    Parameters
    ----------
    config : Path
        The configuration under test.
    """
    args = {"path": str(config), "variables": {"HEARTBEAT": 45, "SIZE": "120G"}}

    first = run_module(codex_cli_env, args)
    second = run_module(codex_cli_env, args)

    assert (first["changed"], second["changed"]) == (True, False), (first, second)
    document = _document(config)
    policy = document.pop("shell_environment_policy")
    assert policy == {"set": {"HEARTBEAT": "45", "SIZE": "120G"}}, policy
    assert document == tomllib.loads(_OTHER), document
    text = config.read_text(encoding="utf-8")
    assert text.startswith("# Chosen by the owner."), text


@pytest.mark.parametrize(
    ("head", "tail"),
    [
        ("", '\n[env]\nOLD = 1\n\n[env.deep]\nB = "2"\n'),
        ("env = { OLD = 1 }\n", ""),
        ("env.OLD = 1\n", ""),
        ("", "\n[env]\n"),
    ],
    ids=("header-table", "inline-table", "dotted-keys", "empty-table"),
)
@pytest.mark.parametrize("state", ["present", "absent"])
def test_every_spelling_of_the_env_table_is_removed(
    config: Path, head: str, tail: str, state: str
) -> None:
    """The ignored table goes even when no variable is named.

    Parameters
    ----------
    config : Path
        The configuration under test.
    head : str
        Legacy settings ahead of the first table.
    tail : str
        A legacy table after the other settings.
    state : str
        The requested state, which does not change the removal.
    """
    config.write_text(head + _OTHER + tail, encoding="utf-8")

    args = {"path": str(config), "state": state}

    first = run_module(codex_cli_env, args)
    second = run_module(codex_cli_env, args)

    assert first["env_removed"] is True, first
    assert second["changed"] is False, second
    assert _document(config) == tomllib.loads(_OTHER), config.read_text("utf-8")


def test_absent_removes_only_the_named_variables(config: Path) -> None:
    """Siblings of a removed variable and of the set table stay.

    Parameters
    ----------
    config : Path
        The configuration under test.
    """
    config.write_text(
        _OTHER + "\n[shell_environment_policy]\nignore_default_excludes = true\n"
        '\n[shell_environment_policy.set]\nGONE = "1"\nKEPT = "2"\n',
        encoding="utf-8",
    )
    args = {"path": str(config), "state": "absent", "variables": {"GONE": ""}}

    first = run_module(codex_cli_env, args)
    second = run_module(codex_cli_env, args)

    assert (first["changed"], second["changed"]) == (True, False), (first, second)
    policy = _document(config)["shell_environment_policy"]
    assert policy == {"ignore_default_excludes": True, "set": {"KEPT": "2"}}, policy


def test_check_mode_reports_the_difference_without_writing(config: Path) -> None:
    """A dry run names the changes and leaves the bytes alone.

    Parameters
    ----------
    config : Path
        The configuration under test.
    """
    seed = _OTHER + '\n[env]\nOLD = "1"\n'
    config.write_text(seed, encoding="utf-8")

    result = run_module(
        codex_cli_env,
        {"path": str(config), "variables": {"A": "1"}, "_ansible_check_mode": True},
    )

    assert result["changed"] is True, result
    assert result["diff"] == {"before": {"env": ["OLD"]}, "after": {"A": "1"}}, result
    assert config.read_text(encoding="utf-8") == seed, "check mode wrote the file"


def test_check_mode_works_before_tomlkit_is_installed(
    config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first dry run plans new tables with the dependency-free adapter.

    Parameters
    ----------
    config : Path
        The configuration under test.
    monkeypatch : pytest.MonkeyPatch
        Pytest's fixture, used to make ``tomlkit`` unimportable.
    """
    seed = _OTHER + '\n[shell_environment_policy.set]\nA = "old"\n'
    config.write_text(seed, encoding="utf-8")
    monkeypatch.setitem(sys.modules, "tomlkit", None)

    result = run_module(
        codex_cli_env,
        {
            "path": str(config),
            "variables": {"A": "1", "B": "2"},
            "_ansible_check_mode": True,
        },
    )

    assert result["changed"] is True, result
    expected = {"before": {"A": "old"}, "after": {"A": "1", "B": "2"}}
    assert result["diff"] == expected, result
    assert config.read_text(encoding="utf-8") == seed, "check mode wrote the file"


def test_a_project_configuration_is_addressed_by_scope(tmp_path: Path) -> None:
    """Project scope writes below the project's ``.codex`` directory.

    Parameters
    ----------
    tmp_path : Path
        The project root.
    """
    result = run_module(
        codex_cli_env,
        {"scope": "project", "project_dir": str(tmp_path), "variables": {"A": "1"}},
    )

    path = tmp_path / ".codex/config.toml"
    assert result["path"] == str(path), result
    written = _document(path)
    assert written == {"shell_environment_policy": {"set": {"A": "1"}}}, written
    mode = path.stat().st_mode & 0o777
    assert mode == 0o600, oct(mode)


@pytest.mark.parametrize("state", ["present", "absent"])
def test_nothing_is_created_when_there_is_nothing_to_write(
    tmp_path: Path, state: str
) -> None:
    """A missing file stays missing without values to add.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    state : str
        The requested state.
    """
    path = tmp_path / "absent/config.toml"

    result = run_module(codex_cli_env, {"path": str(path), "state": state})

    assert result["changed"] is False, result
    assert not path.parent.exists(), "no directory or lock file is wanted"


@pytest.mark.parametrize("value", [None, ["a"], {"a": "b"}])
def test_a_value_codex_cannot_take_is_refused(config: Path, value: object) -> None:
    """Lists, mappings and nulls have no text form a tool shell could use.

    Parameters
    ----------
    config : Path
        The configuration under test.
    value : object
        A value that must be refused.
    """
    assert_module_fails(
        codex_cli_env,
        {"path": str(config), "variables": {"A": value}},
        "must be a single value",
    )

    assert config.read_text(encoding="utf-8") == _OTHER, "the file must not change"


def test_a_setting_that_is_not_a_table_fails_the_run(config: Path) -> None:
    """A scalar where a table belongs is reported, not replaced.

    Parameters
    ----------
    config : Path
        The configuration under test.
    """
    seed = 'shell_environment_policy = "none"\n'
    config.write_text(seed, encoding="utf-8")

    assert_module_fails(
        codex_cli_env,
        {"path": str(config), "variables": {"A": "1"}},
        "to be a TOML table",
    )

    assert config.read_text(encoding="utf-8") == seed, "the file must not change"
