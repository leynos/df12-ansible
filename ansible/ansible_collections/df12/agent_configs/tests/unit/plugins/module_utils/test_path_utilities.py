"""Tests for scoped config path resolution and executable validation.

The executable checks are exercised through the pure ``validate_executable``
helper, so these tests need no Ansible module fixture. Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_path_utilities.py
"""

from __future__ import annotations

import pwd
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)


def test_resolve_scoped_config_path_requires_project_dir_for_project_scope() -> None:
    """Project-scoped config paths should require a project directory."""
    with pytest.raises(ValueError, match="project_dir is required"):
        common.resolve_scoped_config_path(
            path=None,
            scope="project",
            project_dir=None,
            user_path="~/.config/tool.json",
            project_relative_path=".tool/config.json",
        )


def test_validate_executable_is_a_no_op_when_validation_is_off() -> None:
    """The helper returns before it inspects the path when validation is off."""
    common.validate_executable("", validate=False)
    common.validate_executable("/nonexistent/tool", validate=False)


def test_validate_executable_requires_a_value(tmp_path: Path) -> None:
    """An empty executable must be refused with the operator-facing message."""
    with pytest.raises(ValueError, match="agent_executable is required"):
        common.validate_executable("", validate=True)


def test_validate_executable_rejects_a_missing_path(tmp_path: Path) -> None:
    """A path that does not exist must be refused, quoting the resolved path."""
    missing = tmp_path / "missing"
    with pytest.raises(ValueError, match="Executable not found:") as exc:
        common.validate_executable(str(missing), validate=True)

    assert str(missing) in str(exc.value), (
        "validate_executable should quote the unresolved path"
    )
    assert str(exc.value).startswith("Executable not found: "), (
        "validate_executable should keep the operator-facing prefix"
    )


def test_validate_executable_checks_path(tmp_path: Path) -> None:
    """validate_executable should reject non-executable paths."""
    executable = tmp_path / "tool"
    executable.write_text("#!/bin/sh\n")
    executable.chmod(0o644)

    with pytest.raises(ValueError, match="Path is not executable"):
        common.validate_executable(str(executable), validate=True)

    executable.chmod(0o755)
    common.validate_executable(str(executable), validate=True)


def test_expand_path_keeps_an_unknown_user_marker_literal(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Unknown accounts retain the historical lexical expanduser fallback."""

    def missing_user(name: str) -> typ.NoReturn:
        """Simulate a missing passwd entry without relying on host accounts."""
        raise KeyError(name)

    monkeypatch.setattr(pwd, "getpwnam", missing_user)
    monkeypatch.chdir(tmp_path)

    assert common.expand_path("~missing-agent/config") == str(
        tmp_path / "~missing-agent" / "config"
    ), "an unknown user marker must remain an ordinary relative path component"


def test_expand_path_normalizes_parents_without_resolving_symlinks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Lexical parent normalization preserves the previous abspath semantics."""
    elsewhere = tmp_path / "outside" / "nested"
    elsewhere.mkdir(parents=True)
    (tmp_path / "link").symlink_to(elsewhere)
    monkeypatch.chdir(tmp_path)

    assert common.expand_path("link/../config") == str(tmp_path / "config"), (
        "normalization must collapse parent components without traversing symlinks"
    )
