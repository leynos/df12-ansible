"""Test Goose module entry-point path resolution."""

from __future__ import annotations

import dataclasses
import types
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    goose_custom_provider,
    goose_extension,
    goose_hints,
    goose_plugin,
    goose_recipe,
    goose_secret,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)


@dataclasses.dataclass(frozen=True, slots=True)
class _GooseModuleCase:
    """One module's entry point and expected user/project resource paths."""

    name: str
    module: types.ModuleType
    result_path_key: str
    args: dict[str, object]
    user_relative_path: Path
    project_relative_path: Path


_GOOSE_MODULE_CASES = (
    _GooseModuleCase(
        name="custom-provider",
        module=goose_custom_provider,
        result_path_key="path",
        args={"name": "example"},
        user_relative_path=Path(".config/goose/custom_providers/example.json"),
        project_relative_path=Path(".goose/custom_providers/example.json"),
    ),
    _GooseModuleCase(
        name="extension",
        module=goose_extension,
        result_path_key="path",
        args={"name": "example"},
        user_relative_path=Path(".config/goose/config.yaml"),
        project_relative_path=Path(".goose/config.yaml"),
    ),
    _GooseModuleCase(
        name="hints",
        module=goose_hints,
        result_path_key="path",
        args={},
        user_relative_path=Path(".config/goose/.goosehints"),
        project_relative_path=Path(".goosehints"),
    ),
    _GooseModuleCase(
        name="plugin",
        module=goose_plugin,
        result_path_key="directory",
        args={"name": "Example", "slug": "example"},
        user_relative_path=Path(".agents/plugins/example"),
        project_relative_path=Path(".agents/plugins/example"),
    ),
    _GooseModuleCase(
        name="recipe",
        module=goose_recipe,
        result_path_key="path",
        args={"name": "Example", "slug": "example"},
        user_relative_path=Path(".config/goose/recipes/example.yaml"),
        project_relative_path=Path(".goose/recipes/example.yaml"),
    ),
    _GooseModuleCase(
        name="secret",
        module=goose_secret,
        result_path_key="path",
        args={"name": "example"},
        user_relative_path=Path(".config/goose/secrets.yaml"),
        project_relative_path=Path(".goose/secrets.yaml"),
    ),
)


@pytest.mark.parametrize("case", _GOOSE_MODULE_CASES, ids=lambda case: case.name)
def test_goose_entry_point_honours_an_explicit_path(
    case: _GooseModuleCase, tmp_path: Path
) -> None:
    """An explicit path takes precedence over the selected project scope."""
    explicit_path = tmp_path / "explicit" / "resource"
    result = run_module(
        case.module,
        {
            **case.args,
            "path": str(explicit_path),
            "scope": "project",
            "project_dir": str(tmp_path / "project"),
            "state": "absent",
        },
    )

    assert result[case.result_path_key] == str(explicit_path), (
        f"{case.name} must prefer its explicit path over project scope"
    )


@pytest.mark.parametrize("case", _GOOSE_MODULE_CASES, ids=lambda case: case.name)
def test_goose_entry_point_resolves_user_scope(
    case: _GooseModuleCase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each entry point resolves its resource below the configured home."""
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    result = run_module(
        case.module,
        {**case.args, "scope": "user", "state": "absent"},
    )

    assert result[case.result_path_key] == str(home / case.user_relative_path), (
        f"{case.name} must resolve user scope below HOME"
    )


@pytest.mark.parametrize("case", _GOOSE_MODULE_CASES, ids=lambda case: case.name)
def test_goose_entry_point_resolves_project_scope(
    case: _GooseModuleCase, tmp_path: Path
) -> None:
    """Each entry point resolves its resource below the supplied project root."""
    project_dir = tmp_path / "project"
    result = run_module(
        case.module,
        {
            **case.args,
            "scope": "project",
            "project_dir": str(project_dir),
            "state": "absent",
        },
    )

    assert result[case.result_path_key] == str(
        project_dir / case.project_relative_path
    ), f"{case.name} must resolve project scope below project_dir"


@pytest.mark.parametrize("case", _GOOSE_MODULE_CASES, ids=lambda case: case.name)
def test_goose_entry_point_rejects_an_invalid_scope(case: _GooseModuleCase) -> None:
    """Each entry point rejects scope values outside its declared choices."""
    assert_module_fails(
        case.module,
        {**case.args, "scope": "invalid", "state": "absent"},
        "must be one of: user, project",
    )


@pytest.mark.parametrize("case", _GOOSE_MODULE_CASES, ids=lambda case: case.name)
def test_goose_entry_point_requires_project_dir_for_project_scope(
    case: _GooseModuleCase,
) -> None:
    """Project scope fails with the shared diagnostic when its root is absent."""
    assert_module_fails(
        case.module,
        {**case.args, "scope": "project", "state": "absent"},
        "project_dir is required when scope is not 'user'",
    )
