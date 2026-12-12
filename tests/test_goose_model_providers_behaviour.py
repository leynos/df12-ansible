"""Behaviour tests for goose model-provider configuration modules."""

import json
from pathlib import Path

import yaml
from ansible_collections.df12.agent_configs.plugins.modules import (
    goose_custom_provider,
    goose_secret,
)
from ansible_module_runner import run_module


def _deepseek_provider_args(path: Path) -> dict[str, object]:
    """Return module args for the DeepSeek anthropic-compatible provider."""
    return {
        "path": str(path),
        "name": "deepseek",
        "engine": "anthropic",
        "display_name": "DeepSeek",
        "api_key_env": "DEEPSEEK_API_KEY",
        "base_url": "https://api.deepseek.com/anthropic",
        "models": [
            {"name": "deepseek-v4-pro", "context_limit": 131072},
            {"name": "deepseek-v4-pro[1m]", "context_limit": 1000000},
            {"name": "deepseek-v4-flash", "context_limit": 131072},
        ],
    }


class TestCustomProviderDocument:
    """Exercise the custom provider document contract."""

    def test_custom_provider_writes_anthropic_document(self, tmp_path: Path) -> None:
        """The DeepSeek provider renders the native custom-provider JSON shape."""
        path = tmp_path / "custom_providers" / "deepseek.json"
        result = run_module(goose_custom_provider, _deepseek_provider_args(path))

        assert result["changed"] is True, result
        rendered = json.loads(path.read_text())
        expected_provider = {
            "name": "deepseek",
            "engine": "anthropic",
            "display_name": "DeepSeek",
            "api_key_env": "DEEPSEEK_API_KEY",
            "base_url": "https://api.deepseek.com/anthropic",
            "models": [
                {"name": "deepseek-v4-pro", "context_limit": 131072},
                {"name": "deepseek-v4-pro[1m]", "context_limit": 1000000},
                {"name": "deepseek-v4-flash", "context_limit": 131072},
            ],
        }
        assert rendered == expected_provider, (
            f"unexpected provider document: {rendered}"
        )

    def test_custom_provider_writes_openai_document(self, tmp_path: Path) -> None:
        """The OpenRouter provider renders the openai engine and both slugs."""
        path = tmp_path / "custom_providers" / "openrouter.json"
        result = run_module(
            goose_custom_provider,
            {
                "path": str(path),
                "name": "openrouter",
                "engine": "openai",
                "display_name": "OpenRouter",
                "api_key_env": "OPENROUTER_API_KEY",
                "base_url": "https://openrouter.ai/api/v1",
                "models": [
                    {"name": "minimax/minimax-m3"},
                    {"name": "nvidia/nemotron-3-ultra-550b-a55b"},
                ],
            },
        )

        assert result["changed"] is True, result
        rendered = json.loads(path.read_text())
        assert rendered["engine"] == "openai", rendered
        assert rendered["base_url"] == "https://openrouter.ai/api/v1", rendered
        model_names = [model["name"] for model in rendered["models"]]
        assert model_names == [
            "minimax/minimax-m3",
            "nvidia/nemotron-3-ultra-550b-a55b",
        ], rendered
        # OpenRouter context limits are omitted until confirmed.
        assert all("context_limit" not in model for model in rendered["models"]), (
            rendered
        )

    def test_custom_provider_is_idempotent(self, tmp_path: Path) -> None:
        """Re-running the provider with identical args reports no change."""
        path = tmp_path / "custom_providers" / "deepseek.json"
        args = _deepseek_provider_args(path)
        first = run_module(goose_custom_provider, args)
        second = run_module(goose_custom_provider, args)

        assert first["changed"] is True, first
        assert second["changed"] is False, second

    def test_custom_provider_update_rewrites_document(self, tmp_path: Path) -> None:
        """Changing the base_url updates the existing provider document."""
        path = tmp_path / "custom_providers" / "deepseek.json"
        run_module(goose_custom_provider, _deepseek_provider_args(path))

        updated_args = _deepseek_provider_args(path)
        updated_args["base_url"] = "https://api.deepseek.com/anthropic/v2"
        result = run_module(goose_custom_provider, updated_args)

        assert result["changed"] is True, result
        rendered = json.loads(path.read_text())
        assert rendered["base_url"] == "https://api.deepseek.com/anthropic/v2", rendered

    def test_custom_provider_absent_removes_document(self, tmp_path: Path) -> None:
        """state=absent removes the provider file and reports the change once."""
        path = tmp_path / "custom_providers" / "deepseek.json"
        run_module(goose_custom_provider, _deepseek_provider_args(path))
        assert path.exists(), "Assertion condition failed"

        removed = run_module(
            goose_custom_provider,
            {"path": str(path), "name": "deepseek", "state": "absent"},
        )
        assert removed["changed"] is True, removed
        assert not path.exists(), "Assertion condition failed"

        again = run_module(
            goose_custom_provider,
            {"path": str(path), "name": "deepseek", "state": "absent"},
        )
        assert again["changed"] is False, again


class TestProviderSecret:
    """Exercise the provider secret contract."""

    def test_secret_upserts_and_redacts(self, tmp_path: Path) -> None:
        """goose_secret writes a flat key->value entry and redacts the value."""
        path = tmp_path / "secrets.yaml"
        result = run_module(
            goose_secret,
            {"path": str(path), "name": "DEEPSEEK_API_KEY", "value": "sk-secret"},
        )

        assert result["changed"] is True, result
        assert result["value"] == "REDACTED", result
        rendered = yaml.safe_load(path.read_text())
        assert rendered == {"DEEPSEEK_API_KEY": "sk-secret"}, rendered

    def test_secret_preserves_sibling_keys(self, tmp_path: Path) -> None:
        """Upserting a second secret leaves operator-managed keys intact."""
        path = tmp_path / "secrets.yaml"
        run_module(
            goose_secret,
            {"path": str(path), "name": "DEEPSEEK_API_KEY", "value": "sk-one"},
        )
        run_module(
            goose_secret,
            {"path": str(path), "name": "OPENROUTER_API_KEY", "value": "sk-two"},
        )

        rendered = yaml.safe_load(path.read_text())
        assert rendered == {
            "DEEPSEEK_API_KEY": "sk-one",
            "OPENROUTER_API_KEY": "sk-two",
        }, rendered

    def test_secret_is_idempotent(self, tmp_path: Path) -> None:
        """Re-running with the same value reports no change."""
        path = tmp_path / "secrets.yaml"
        args: dict[str, object] = {
            "path": str(path),
            "name": "DEEPSEEK_API_KEY",
            "value": "sk-secret",
        }
        first = run_module(goose_secret, args)
        second = run_module(goose_secret, args)

        assert first["changed"] is True, first
        assert second["changed"] is False, second

    def test_secret_absent_removes_key(self, tmp_path: Path) -> None:
        """state=absent removes the key and is idempotent on a missing key."""
        path = tmp_path / "secrets.yaml"
        run_module(
            goose_secret,
            {"path": str(path), "name": "DEEPSEEK_API_KEY", "value": "sk-secret"},
        )

        removed = run_module(
            goose_secret,
            {"path": str(path), "name": "DEEPSEEK_API_KEY", "state": "absent"},
        )
        assert removed["changed"] is True, removed
        assert yaml.safe_load(path.read_text()) in (None, {}), path.read_text()

        again = run_module(
            goose_secret,
            {"path": str(path), "name": "DEEPSEEK_API_KEY", "state": "absent"},
        )
        assert again["changed"] is False, again
