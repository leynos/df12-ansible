"""Test Factory Droid agent configuration modules."""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    factory_droid_droid,
    factory_droid_model,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    _redact_module_result,
    assert_module_fails,
    run_module,
)

if typ.TYPE_CHECKING:
    from syrupy.assertion import SnapshotAssertion

_INVALID_SLUGS = (
    "../escape",
    str(Path("/") / "tmp" / "escape"),
    ".",
    "..",
    "nested/name",
    "-scribe",
    "_scribe",
    "scribe.",
)
_EXPECTED_REMAINING_FACTORY_DROID_SETTINGS = {
    "theme": "dark",
    "customModels": [
        {
            "model": "existing-model",
            "displayName": "Existing",
            "provider": "anthropic",
        }
    ],
}


@pytest.mark.parametrize(
    "arguments",
    [
        *(
            pytest.param(
                {"slug": slug, "state": state},
                id=f"user-{state}-{slug.replace('/', '-')}",
            )
            for slug in _INVALID_SLUGS
            for state in ("present", "absent")
        ),
        pytest.param(
            {
                "slug": "../escape",
                "scope": "project",
                "project_dir": "/project",
            },
            id="project-traversal",
        ),
    ],
)
def test_factory_droid_droid_rejects_invalid_slugs(
    arguments: dict[str, str],
) -> None:
    """Factory Droid rejects slugs that cannot name managed Droid files."""
    assert_module_fails(
        factory_droid_droid,
        {
            "name": "Reviewer",
            "body": "Review changes.",
            **arguments,
        },
        "slug must be a filename",
    )


def test_factory_droid_droid_check_mode_reports_without_writing(
    tmp_path: Path,
) -> None:
    """Factory Droid check mode predicts creation without writing a file."""
    path = tmp_path / "reviewer.md"
    result = run_module(
        factory_droid_droid,
        {
            "name": "Reviewer",
            "path": str(path),
            "body": "Review changes.",
            "_ansible_check_mode": True,
        },
    )

    assert result["changed"] is True, "check mode should predict file creation"
    assert not path.exists(), "check mode must not write the predicted droid file"


def test_factory_droid_droid_uses_safe_user_scope_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Factory Droid maps manifest fields into its user-scoped Markdown file."""
    monkeypatch.setenv("HOME", str(tmp_path))
    result = run_module(
        factory_droid_droid,
        {
            "name": "Scribe",
            "slug": "scribe",
            "description": "Edit documentation.",
            "body": "Keep edits focused.",
        },
    )
    path = tmp_path / ".factory/droids/scribe.md"

    assert result["path"] == str(path), (
        "user scope should resolve under ~/.factory/droids"
    )
    expected_document = (
        "---\n"
        'name: "Scribe"\n'
        'description: "Edit documentation."\n'
        "---\n"
        "\n"
        "Keep edits focused.\n"
    )
    assert path.read_text(encoding="utf-8") == expected_document, (
        "the rendered droid should preserve mapped manifest fields"
    )


@pytest.mark.parametrize("failing_path_name", ["droids", "scribe.md"])
def test_factory_droid_droid_reports_path_resolution_failures(
    monkeypatch: pytest.MonkeyPatch,
    failing_path_name: str,
) -> None:
    """Factory Droid reports filesystem failures while resolving managed paths."""
    original_resolve = Path.resolve

    def fail_selected_resolution(path: Path, *args: object, **kwargs: object) -> Path:
        """Raise an OS error only for the selected Factory Droid path component."""
        if path.name == failing_path_name:
            message = "path lookup denied"
            raise OSError(message)
        return original_resolve(path, *args, **kwargs)

    monkeypatch.setattr(factory_droid_droid.Path, "resolve", fail_selected_resolution)
    assert_module_fails(
        factory_droid_droid,
        {"name": "Scribe", "slug": "scribe", "body": "Edit documentation."},
        "could not resolve Factory Droid path",
    )


@pytest.mark.parametrize("slug", ["scribe", "reviewer.v2", "agent_1", "agent-2"])
def test_factory_droid_droid_accepts_contained_project_slugs(
    tmp_path: Path,
    slug: str,
) -> None:
    """Valid slugs resolve directly inside the project droids directory."""
    result = run_module(
        factory_droid_droid,
        {
            "name": "Reviewer",
            "slug": slug,
            "scope": "project",
            "project_dir": str(tmp_path),
            "body": "Review changes.",
        },
    )
    expected_path = tmp_path / ".factory/droids" / f"{slug}.md"

    assert result["path"] == str(expected_path), (
        "valid project slugs should remain inside .factory/droids"
    )
    assert expected_path.is_file(), "valid project slugs should create one droid file"


def _assert_initial_custom_model_file(path: Path) -> None:
    """Assert the initial Factory Droid model persisted file."""
    expected_stored_model = {
        "model": "deepseek-v4-pro",
        "displayName": "DeepSeek V4 Pro",
        "baseUrl": "https://api.deepseek.com/anthropic",
        "apiKey": "secret-token",
        "provider": "anthropic",
        "maxOutputTokens": 8192,
        "noImageSupport": True,
    }
    rendered = json.loads(path.read_text())
    assert rendered["theme"] == "dark", (
        f"expected persisted theme to remain 'dark', got {rendered['theme']!r}"
    )
    assert rendered["customModels"] == [
        {
            "model": "existing-model",
            "displayName": "Existing",
            "provider": "anthropic",
        },
        expected_stored_model,
    ], (
        f"expected persisted customModels to preserve and append models, got {rendered['customModels']!r}"
    )


def test_factory_droid_model_manages_custom_model_list(
    tmp_path: Path,
    snapshot: SnapshotAssertion,
) -> None:
    """Verify Factory Droid custom model entries are keyed by model id."""
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps({
            "theme": "dark",
            "customModels": [
                {
                    "model": "existing-model",
                    "displayName": "Existing",
                    "provider": "anthropic",
                }
            ],
        })
        + "\n"
    )
    args = {
        "path": str(path),
        "model": "deepseek-v4-pro",
        "display_name": "DeepSeek V4 Pro",
        "provider": "anthropic",
        "base_url": "https://api.deepseek.com/anthropic",
        "api_key": "secret-token",
        "max_output_tokens": 8192,
        "extra": {"noImageSupport": True},
    }

    result = run_module(factory_droid_model, args)
    assert _redact_module_result(result, tmp_path) == snapshot, (
        "expected created Factory Droid model result to match snapshot"
    )
    _assert_initial_custom_model_file(path)

    rerun_result = run_module(factory_droid_model, args)
    assert _redact_module_result(rerun_result, tmp_path) == snapshot, (
        "expected idempotent Factory Droid model result to match snapshot"
    )

    updated = run_module(
        factory_droid_model,
        {
            **args,
            "display_name": "DeepSeek V4 Pro Updated",
            "max_output_tokens": 16384,
        },
    )
    assert _redact_module_result(updated, tmp_path) == snapshot, (
        "expected updated Factory Droid model result to match snapshot"
    )

    absent = run_module(
        factory_droid_model,
        {"path": str(path), "model": "deepseek-v4-pro", "state": "absent"},
    )
    assert _redact_module_result(absent, tmp_path) == snapshot, (
        "expected removed Factory Droid model result to match snapshot"
    )
    absent_json = json.loads(path.read_text())
    assert absent_json == _EXPECTED_REMAINING_FACTORY_DROID_SETTINGS, (
        f"expected removal to leave only the existing model, got {absent_json!r}"
    )
