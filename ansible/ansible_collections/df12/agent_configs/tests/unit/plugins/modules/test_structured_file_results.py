"""Check the results ``toml_file`` and ``json_file`` hand back to Ansible.

The other module tests replace ``exit_json``, so they never see what Ansible
does with a result: it rebuilds every container as ``type(value)()``, which a
``tomlkit`` array or table does not support. These tests run each module
through Ansible's real ``exit_json`` and read the JSON it prints.
"""

from __future__ import annotations

import dataclasses
import sys
import tomllib
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import json_file, toml_file
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module_to_its_output,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@dataclasses.dataclass(frozen=True, slots=True)
class Case:
    """One document, the key to manage in it and the value wanted there."""

    before: str
    key: str
    value: object
    after: str


CHANGED = {
    "list": Case(
        before='# mine\n[scan]\nroots = ["/old"] # keep\ndepth = 2\n',
        key="scan.roots",
        value=["~/a", "~/b"],
        after='# mine\n[scan]\nroots = ["~/a", "~/b"] # keep\ndepth = 2\n',
    ),
    "nested-list": Case(
        before="# mine\n[grid]\nsize = 2\n",
        key="grid.rows",
        value=[[1, 2], ["x"]],
        after='# mine\n[grid]\nsize = 2\nrows = [[1, 2], ["x"]]\n',
    ),
    "table": Case(
        before="# mine\nkeep = true\n",
        key="env",
        value={"A": "1", "deep": {"B": [1]}},
        after='# mine\nkeep = true\n\n[env]\nA = "1"\n\n[env.deep]\nB = [1]\n',
    ),
    "list-of-tables": Case(
        before="# mine\nkeep = true\n",
        key="servers",
        value=[{"name": "a", "args": ["x"]}],
        after='# mine\nkeep = true\n\n[[servers]]\nname = "a"\nargs = ["x"]\n',
    ),
}

# The wanted value is already there, so the result comes from the parsed file.
UNCHANGED = {
    "list": '[t]\nv = [\n  "a", # first\n]\n',
    "inline-table": "[t]\nv = { a = [1] }\n",
    "table": "[t.v]\na = [1]\n",
    "list-of-tables": "[[t.v]]\na = [1]\n",
    "split-table": "[t.v]\na = [1]\n[other]\nx = 1\n[t.v.b]\nc = 2\n",
}


@pytest.fixture
def without_tomlkit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``import tomlkit`` fail, as on a target that does not have it.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Fixture used to mark the package as absent.
    """
    monkeypatch.setitem(sys.modules, "tomlkit", None)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check"])
@pytest.mark.parametrize("case", CHANGED.values(), ids=CHANGED.keys())
def test_toml_file_reports_a_written_container(
    case: Case, *, check_mode: bool, tmp_path: Path
) -> None:
    """A changed list or table is reported as plain data.

    Parameters
    ----------
    case : Case
        Document, key and value under test.
    check_mode : bool
        Whether the module runs in check mode.
    tmp_path : Path
        Per-test directory.
    """
    path = tmp_path / "config.toml"
    path.write_text(case.before, encoding="utf-8")
    arguments = {
        "path": str(path),
        "key": case.key,
        "value": case.value,
        "_ansible_check_mode": check_mode,
    }

    result = run_module_to_its_output(toml_file, arguments)

    assert not result.get("failed"), f"the module failed: {result}"
    assert result["changed"] is True, f"no change reported: {result}"
    assert result["value"] == case.value, f"wrong value reported: {result}"
    expected = case.before if check_mode else case.after
    assert path.read_text(encoding="utf-8") == expected, "wrong file contents"


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check"])
@pytest.mark.parametrize("document", UNCHANGED.values(), ids=UNCHANGED.keys())
def test_toml_file_reports_a_container_already_present(
    document: str, *, check_mode: bool, tmp_path: Path
) -> None:
    """A list or table read from the file is reported as plain data.

    Parameters
    ----------
    document : str
        TOML that already holds the value at ``t.v``.
    check_mode : bool
        Whether the module runs in check mode.
    tmp_path : Path
        Per-test directory.
    """
    path = tmp_path / "config.toml"
    path.write_text(document, encoding="utf-8")
    value = tomllib.loads(document)["t"]["v"]
    arguments = {
        "path": str(path),
        "key": "t.v",
        "value": value,
        "_ansible_check_mode": check_mode,
    }

    result = run_module_to_its_output(toml_file, arguments)

    assert not result.get("failed"), f"the module failed: {result}"
    assert result["changed"] is False, f"a change was reported: {result}"
    assert result["value"] == value, f"wrong value reported: {result}"
    assert path.read_text(encoding="utf-8") == document, "the file was rewritten"


@pytest.mark.usefixtures("without_tomlkit")
@pytest.mark.parametrize("case", CHANGED.values(), ids=CHANGED.keys())
def test_check_mode_without_tomlkit_reports_a_container(
    case: Case, tmp_path: Path
) -> None:
    """The standard-library stand-in reports the same plain data.

    Parameters
    ----------
    case : Case
        Document, key and value under test.
    tmp_path : Path
        Per-test directory.
    """
    path = tmp_path / "config.toml"
    path.write_text(case.before, encoding="utf-8")
    arguments = {
        "path": str(path),
        "key": case.key,
        "value": case.value,
        "_ansible_check_mode": True,
    }

    result = run_module_to_its_output(toml_file, arguments)

    assert not result.get("failed"), f"the module failed: {result}"
    assert result["value"] == case.value, f"wrong value reported: {result}"
    assert path.read_text(encoding="utf-8") == case.before, "check mode wrote"


@pytest.mark.usefixtures("without_tomlkit")
def test_real_run_without_tomlkit_fails_with_its_reason(tmp_path: Path) -> None:
    """A real run cannot write without ``tomlkit``, and says so.

    Parameters
    ----------
    tmp_path : Path
        Per-test directory.
    """
    path = tmp_path / "config.toml"
    arguments = {"path": str(path), "key": "scan.roots", "value": ["a"]}

    result = run_module_to_its_output(toml_file, arguments)

    assert result["failed"] is True, f"the module did not fail: {result}"
    assert "requires the tomlkit" in str(result["msg"]), f"wrong reason: {result}"
    assert not path.exists(), "a failed run wrote the file"


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check"])
@pytest.mark.parametrize("case", CHANGED.values(), ids=CHANGED.keys())
def test_json_file_reports_a_written_container(
    case: Case, *, check_mode: bool, tmp_path: Path
) -> None:
    """``json_file`` shares the reporting path, so it is held to the same.

    Parameters
    ----------
    case : Case
        Key and value under test.
    check_mode : bool
        Whether the module runs in check mode.
    tmp_path : Path
        Per-test directory.
    """
    path = tmp_path / "settings.json"
    arguments = {
        "path": str(path),
        "key": case.key,
        "value": case.value,
        "_ansible_check_mode": check_mode,
    }

    result = run_module_to_its_output(json_file, arguments)

    assert not result.get("failed"), f"the module failed: {result}"
    assert result["value"] == case.value, f"wrong value reported: {result}"
    assert path.exists() is not check_mode, "check mode and a real run differ"
