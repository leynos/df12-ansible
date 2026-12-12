"""Provide shared pytest fixtures for Ansible module unit tests.

This conftest.py module patches ``AnsibleModule.exit_json`` and
``AnsibleModule.fail_json`` for every test in the modules test package so
custom Ansible modules can be executed in-process. Tests use the helpers from
``module_test_utils`` to run a module and then assert against the captured
result instead of allowing Ansible to terminate the interpreter.

Example test usage::

    result = run_module(my_module, {"name": "ruff", "state": "present"})
    assert result["changed"] is True
"""

from __future__ import annotations

import os
import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def patch_ansible_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """Patch AnsibleModule exits so unit tests can run modules in-process."""
    monkeypatch.setattr(basic.AnsibleModule, "exit_json", module_test_utils.exit_json)
    monkeypatch.setattr(basic.AnsibleModule, "fail_json", module_test_utils.fail_json)
    monkeypatch.setattr(basic, "_ANSIBLE_ARGS", None)


@pytest.fixture
def git_config_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate Git's global configuration for one test.

    The shared host injects runtime ``GIT_CONFIG_*`` entries and user-wide
    attributes; both must be cleared so a test repository sees only the files
    it creates itself. An exported ``GIT_DIR``, ``GIT_WORK_TREE`` or
    ``GIT_COMMON_DIR`` is cleared as well, because each would point Git at a
    repository other than the one a test creates, while ``GIT_INDEX_FILE`` and
    ``GIT_ATTR_SOURCE`` would point it at different attributes.

    Parameters
    ----------
    tmp_path
        Per-test temporary directory holding the isolated home.
    monkeypatch
        Fixture used to adjust the process environment.

    Returns
    -------
    Path
        The isolated ``$XDG_CONFIG_HOME/git`` directory.
    """
    for key in list(os.environ):
        if key.startswith("GIT_CONFIG_") or key in {
            "GIT_ATTR_SOURCE",
            "GIT_COMMON_DIR",
            "GIT_DIR",
            "GIT_INDEX_FILE",
            "GIT_WORK_TREE",
        }:
            monkeypatch.delenv(key, raising=False)
    home = tmp_path / "home"
    config = home / ".config" / "git"
    config.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_ATTR_NOSYSTEM", "1")
    return config


def _wyvern_args(path: Path) -> dict[str, object]:
    """Return canonical module arguments for the wyvern fixture.

    Parameters
    ----------
    path
        Destination path for the managed agent definition.

    Returns
    -------
    dict[str, object]
        Arguments accepted by the wyvern agent module.
    """
    return {
        "name": "wyvern",
        "path": str(path),
        "description": "Fast reconnaissance sub-agent for read-heavy exploration.",
        "model": "sonnet",
        "tools": ["Read", "Grep", "Glob"],
        "prompt": "You are wyvern, a fast reconnaissance agent.\n",
    }
