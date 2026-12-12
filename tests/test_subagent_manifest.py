"""Error-path tests for the subagent_manifest helper module.

The happy paths are exercised indirectly by the snapshot and manifest
regression suites; these tests pin the fallibility documented in the
``load_subagent_entry`` and ``load_provider`` docstrings so the
``TypeError`` and ``LookupError`` contracts cannot regress silently.
"""

from __future__ import annotations

import collections.abc as cabc
from pathlib import Path

import pytest
import subagent_manifest
from subagent_manifest import load_provider, load_subagent_entry


@pytest.fixture
def manifest_at(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> cabc.Callable[[str], None]:
    """Return a factory that redirects the module's manifest path.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Fixture used to redirect the module's manifest path.
    tmp_path : Path
        Temporary directory in which to write the replacement manifest.

    Returns
    -------
    Callable[[str], None]
        A function that writes *content* to a temporary manifest file and
        points ``subagent_manifest.AGENT_TOOLS_SUBAGENT_MANIFEST`` at it.
    """

    def _point_manifest_at(content: str) -> None:
        """Redirect the module's manifest path at a temporary file.

        Parameters
        ----------
        content : str
            The YAML manifest body to write to the temporary file.
        """
        manifest = tmp_path / "subagents.yml"
        manifest.write_text(content, encoding="utf-8")
        monkeypatch.setattr(
            subagent_manifest, "AGENT_TOOLS_SUBAGENT_MANIFEST", manifest
        )

    return _point_manifest_at


class TestLoadSubagentEntry:
    """Exercise the load subagent entry contract."""

    def test_load_subagent_entry_rejects_non_mapping_root(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """A manifest whose root is not a mapping fails with a clear TypeError."""
        manifest_at("- just\n- a\n- list\n")
        with pytest.raises(TypeError, match="manifest must be a mapping"):
            load_subagent_entry("wyvern")

    def test_load_subagent_entry_rejects_non_list_entries(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """A non-list ``agent_tools_subagents`` value fails with a clear TypeError."""
        manifest_at("agent_tools_subagents: not-a-list\n")
        with pytest.raises(TypeError, match="'agent_tools_subagents' must be a list"):
            load_subagent_entry("wyvern")

    def test_load_subagent_entry_rejects_non_mapping_entry(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """A list item that is not a mapping fails with a clear TypeError."""
        manifest_at("agent_tools_subagents:\n  - just-a-string\n")
        with pytest.raises(TypeError, match="entry must be a mapping"):
            load_subagent_entry("wyvern")

    def test_load_subagent_entry_raises_lookup_error_for_unknown_name(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """An absent subagent name surfaces as a LookupError naming the slug."""
        manifest_at("agent_tools_subagents:\n  - name: wyvern\n")
        with pytest.raises(LookupError, match="no subagent entry named 'ghost'"):
            load_subagent_entry("ghost")


class TestLoadProvider:
    """Exercise the load provider contract."""

    def test_load_provider_preserves_claude_and_codex_mcp_fields(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """Claude mcpServers and Codex mcp_servers remain provider-specific."""
        manifest_at(
            "agent_tools_subagents:\n"
            "  - name: wyvern\n"
            "    providers:\n"
            "      codex:\n"
            "        enabled: true\n"
            "        mcp_servers: [context_pack]\n"
            "      claude:\n"
            "        enabled: true\n"
            "        extra_frontmatter:\n"
            "          mcpServers: [context_pack, {codegraph: {command: codegraph-mcp}}]\n"
        )

        codex = load_provider("wyvern", "codex")
        claude = load_provider("wyvern", "claude")

        assert codex["mcp_servers"] == ["context_pack"], (
            "Codex mcp_servers must pass through from its provider block"
        )
        assert "mcpServers" not in codex, (
            "Claude MCP front matter must not leak into Codex parameters"
        )
        assert "extra_frontmatter" not in codex, (
            "Claude extra_frontmatter must not leak into Codex parameters"
        )
        assert claude.get("extra_frontmatter") == {
            "mcpServers": [
                "context_pack",
                {"codegraph": {"command": "codegraph-mcp"}},
            ]
        }, "Claude mcpServers must remain in extra_frontmatter"
        assert "mcp_servers" not in claude, (
            "Codex mcp_servers must not leak into Claude parameters"
        )

    def test_load_provider_rejects_entry_without_providers_mapping(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """An entry lacking a providers mapping fails with a clear TypeError."""
        manifest_at("agent_tools_subagents:\n  - name: wyvern\n")
        with pytest.raises(TypeError, match="must carry a 'providers' mapping"):
            load_provider("wyvern", "claude")

    def test_load_provider_raises_lookup_error_for_missing_provider(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """A missing provider key surfaces as a LookupError naming the provider."""
        content = (
            "agent_tools_subagents:\n"
            "  - name: wyvern\n"
            "    providers:\n"
            "      codex:\n"
            "        enabled: true\n"
        )
        manifest_at(content)
        with pytest.raises(LookupError, match="has no 'claude' provider block"):
            load_provider("wyvern", "claude")

    def test_load_provider_rejects_non_mapping_provider_block(
        self, manifest_at: cabc.Callable[[str], None]
    ) -> None:
        """A provider block that is not a mapping fails with a clear TypeError."""
        content = (
            "agent_tools_subagents:\n"
            "  - name: wyvern\n"
            "    providers:\n"
            "      claude: not-a-mapping\n"
        )
        manifest_at(content)
        with pytest.raises(TypeError, match="provider block must be a mapping"):
            load_provider("wyvern", "claude")
