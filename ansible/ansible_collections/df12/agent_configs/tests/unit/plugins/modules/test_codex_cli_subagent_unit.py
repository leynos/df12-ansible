"""Unit tests for Codex CLI subagent lifecycle and MCP selection."""

import tomllib
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_subagent
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)

_OMITTED = object()


def _assert_subagent_written(
    result: dict,
    path: Path,
    config_path: Path,
) -> None:
    """Assert that a present-state subagent run wrote all expected artefacts."""
    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    assert result["subagent"]["developer_instructions"] == "Inspect the diff.", (
        "expected developer instructions to be 'Inspect the diff.', "
        f"got {result['subagent']['developer_instructions']!r}"
    )
    rendered = path.read_text()
    assert 'name = "Reviewer"' in rendered, (
        "expected rendered TOML to include subagent name"
    )
    assert 'model_reasoning_effort = "medium"' in rendered, (
        "expected rendered TOML to include reasoning effort"
    )
    assert "[mcp_servers.context_pack]" in rendered, (
        "expected rendered TOML to include MCP server config table"
    )
    assert 'command = "mcp-context-pack"' in rendered, (
        "expected rendered TOML to include a valid context_pack MCP transport"
    )
    rendered_config = config_path.read_text()
    assert "[agents.reviewer]" in rendered_config, (
        "expected rendered config to include reviewer agent registry"
    )
    assert 'description = "Review changes."' in rendered_config, (
        "expected rendered config to include agent description"
    )
    assert 'config_file = "agents/reviewer.toml"' in rendered_config, (
        "expected rendered config to include subagent config file"
    )
    assert 'nickname_candidates = ["reviewer"]' in rendered_config, (
        "expected rendered config to include nickname candidates"
    )


def _assert_subagent_removed(
    absent: dict,
    path: Path,
    config_path: Path,
) -> None:
    """Assert that an absent-state subagent run removed all expected artefacts."""
    assert absent["changed"] is True, (
        f"expected absent result['changed'] to be True, got {absent['changed']!r}"
    )
    assert "agents" not in absent, "expected absent result to use documented fields"
    assert absent["registry"] is None, "expected absent result registry to be None"
    assert not path.exists(), f"expected {path} to be removed"
    rendered_config_after_absent = config_path.read_text()
    # Removing the sole registry entry leaves an empty TOML document. The
    # formatting-preserving writer renders that as an empty file rather than a
    # lone newline.
    assert not rendered_config_after_absent, (
        f"expected config TOML file to be exactly empty after removal, "
        f"got {rendered_config_after_absent!r}"
    )
    assert "[agents" not in rendered_config_after_absent, (
        "expected the agents registry table to be removed entirely"
    )


def _minimal_present_subagent_args(path: Path, config_path: Path) -> dict[str, object]:
    """Return the smallest valid present-state Codex subagent args."""
    return {
        "name": "Reviewer",
        "path": str(path),
        "config_path": str(config_path),
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
    }


def _assert_mcp_servers_omitted(
    result: dict[str, object],
    rendered: str,
    parsed: dict[str, object],
    *,
    case_name: str,
) -> None:
    """Assert that an unset MCP selection is absent from every output surface."""
    subagent = result["subagent"]
    assert isinstance(subagent, dict), (
        f"expected {case_name} MCP selection module result to expose a subagent map"
    )
    assert "mcp_servers" not in subagent, (
        f"expected {case_name} MCP selection to be absent from the module result"
    )
    assert "mcp_servers" not in parsed, (
        f"expected {case_name} MCP selection to be absent from parsed TOML"
    )
    assert "[mcp_servers" not in rendered, (
        f"expected {case_name} MCP selection not to render an mcp_servers table"
    )


def _run_minimal_present_subagent(
    tmp_path: Path,
    *,
    mcp_servers: object = _OMITTED,
) -> tuple[dict[str, object], str, dict[str, object]]:
    """Run the Codex subagent module with minimal present-state arguments."""
    config_path = tmp_path / "config.toml"
    path = tmp_path / "agents/reviewer.toml"
    args = _minimal_present_subagent_args(path, config_path)
    if mcp_servers is not _OMITTED:
        args["mcp_servers"] = mcp_servers

    result = run_module(codex_cli_subagent, args)
    rendered = path.read_text()
    parsed = tomllib.loads(rendered)
    return result, rendered, parsed


def test_codex_cli_subagent_writes_toml_and_removes_entry(tmp_path: Path) -> None:
    """Verify the subagent module writes a TOML file and removes its registry entry."""
    config_path = tmp_path / "config.toml"
    path = tmp_path / "agents/reviewer.toml"
    args = {
        "name": "Reviewer",
        "path": str(path),
        "config_path": str(config_path),
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
        "nickname_candidates": ["reviewer"],
        "model": "gpt-5.4-mini",
        "model_reasoning_effort": "medium",
        "sandbox_mode": "read-only",
        "mcp_servers": ["context_pack"],
    }

    _assert_subagent_written(run_module(codex_cli_subagent, args), path, config_path)

    rerun_result = run_module(codex_cli_subagent, args)
    assert rerun_result["changed"] is False, (
        f"expected idempotent rerun to report changed=False, "
        f"got {rerun_result['changed']!r}"
    )

    _assert_subagent_removed(
        run_module(
            codex_cli_subagent,
            {
                "name": "Reviewer",
                "path": str(path),
                "config_path": str(config_path),
                "state": "absent",
            },
        ),
        path,
        config_path,
    )


def test_codex_cli_subagent_preserves_empty_mcp_selection(tmp_path: Path) -> None:
    """Verify an explicit empty MCP selection renders as an empty TOML table."""
    result, rendered, parsed = _run_minimal_present_subagent(
        tmp_path,
        mcp_servers=[],
    )

    assert result["subagent"]["mcp_servers"] == {}, (
        "expected explicit empty MCP selection to remain an empty mapping in "
        "the module result"
    )
    assert parsed["mcp_servers"] == {}, (
        "expected explicit empty MCP selection to remain an empty mapping in "
        "parsed TOML"
    )
    assert "[mcp_servers]" in rendered, (
        "expected explicit empty selection to render an empty mcp_servers table"
    )
    assert "[mcp_servers." not in rendered, (
        "expected no per-server MCP tables for an explicit empty selection"
    )


@pytest.mark.parametrize(
    ("case_name", "mcp_servers"),
    [
        pytest.param("omitted", _OMITTED, id="omitted_mcp_servers"),
        pytest.param("None", None, id="none_mcp_servers"),
    ],
)
def test_codex_cli_subagent_omits_unset_mcp_selection(
    tmp_path: Path,
    case_name: str,
    mcp_servers: object,
) -> None:
    """Verify omitted and ``None`` MCP selections do not render the table."""
    result, rendered, parsed = _run_minimal_present_subagent(
        tmp_path,
        mcp_servers=mcp_servers,
    )

    _assert_mcp_servers_omitted(
        result,
        rendered,
        parsed,
        case_name=case_name,
    )


def test_codex_cli_subagent_rejects_unsupported_mcp_server(tmp_path: Path) -> None:
    """Verify unsupported MCP names fail through the module wrapper."""
    assert_module_fails(
        codex_cli_subagent,
        {
            **_minimal_present_subagent_args(
                tmp_path / "agents/reviewer.toml",
                tmp_path / "config.toml",
            ),
            "mcp_servers": ["repo-tools"],
        },
        "Unsupported Codex subagent MCP server 'repo-tools'; "
        "supported names: context_pack",
    )
