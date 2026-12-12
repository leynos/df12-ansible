"""Unit tests for Cursor CLI skill-directory resolution.

The tests exercise the utility that resolves user-scoped, project-scoped, and
explicit Cursor skill paths.  ``resolve_directory`` accepts a plain parameter
mapping and raises ``ValueError``, so no ``AnsibleModule`` instance or test
fixture stands in for one.  Pytest fixtures provide isolated temporary
directories and deterministic ``HOME`` handling for path assertions and
validation failures.

Run this focused unit-test module with::

    pytest ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_cursor_cli_skill_unit.py
"""

from __future__ import annotations

import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules.cursor_cli_skill import (
    resolve_directory,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.modules.cursor_cli_skill import (
        CursorCliSkillParams,
    )

_MISSING_PROJECT_DIR_MSG = "project_dir is required when scope is not 'user'"


def test_resolve_directory_uses_expanded_user_scope_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolve a user-scoped skill beneath the configured home directory.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Provides an isolated temporary home directory.
    monkeypatch : pytest.MonkeyPatch
        Sets ``HOME`` so tilde expansion is deterministic.

    Asserted behaviour
    ------------------
    The returned path is ``<HOME>/.cursor/skills/review-skill`` and does not
    require a ``project_dir`` parameter.
    """
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    params: CursorCliSkillParams = {"name": "Review Skill", "scope": "user"}

    assert resolve_directory(params) == str(
        home / ".cursor" / "skills" / "review-skill"
    ), "user scope should resolve below the configured home"


def test_resolve_directory_reports_missing_project_directory() -> None:
    """Report the exact failure when project scope lacks its directory.

    Asserted behaviour
    ------------------
    ``resolve_directory`` raises ``ValueError`` with the message
    ``project_dir is required when scope is not 'user'``.
    """
    params: CursorCliSkillParams = {"name": "Review Skill", "scope": "project"}

    with pytest.raises(ValueError, match=f"^{_MISSING_PROJECT_DIR_MSG}$"):
        resolve_directory(params)


def test_resolve_directory_uses_project_scope_path(tmp_path: Path) -> None:
    """Resolve a project-scoped skill beneath the supplied project directory.

    Parameters
    ----------
    tmp_path : pathlib.Path
        Provides an isolated project directory for deterministic path checks.

    Asserted behaviour
    ------------------
    The returned path is ``<project_dir>/.cursor/skills/review-skill``.
    """
    project_dir = tmp_path / "project"
    params: CursorCliSkillParams = {
        "name": "Review Skill",
        "scope": "project",
        "project_dir": str(project_dir),
    }

    assert resolve_directory(params) == str(
        project_dir / ".cursor" / "skills" / "review-skill"
    ), "project scope should resolve below the supplied project"


def test_resolve_directory_prefers_explicit_path() -> None:
    """Prefer an explicit path over scope-based directory resolution.

    Asserted behaviour
    ------------------
    The exact supplied path is returned without resolving user or project
    scope values.
    """
    params: CursorCliSkillParams = {
        "name": "Review Skill",
        "path": "~/custom-cursor-skill",
    }

    assert resolve_directory(params) == "~/custom-cursor-skill", (
        "an explicit path should bypass scope resolution"
    )
