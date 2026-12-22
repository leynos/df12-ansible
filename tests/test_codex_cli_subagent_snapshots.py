"""Snapshot tests for generated Codex CLI subagent configuration."""

import collections.abc as cabc
import tomllib
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    codex_subagent_helpers,
)
from ansible_collections.df12.agent_configs.plugins.modules import codex_cli_subagent
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_module_runner import run_module
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from subagent_manifest import load_provider, load_subagent_entry
from syrupy.assertion import SnapshotAssertion

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
        _ModuleEntryPoint,
    )


_SUPPORTED_SERVER_NAME = st.just("context_pack")
SNAPSHOT_HOME = "/home/example"
SNAPSHOT_HOME_PLACEHOLDER = "__HOME__"


def _scribe_args(config_path: Path, subagent_path: Path) -> dict[str, object]:
    """Return the standard Scribe module arguments used by these tests."""
    description = (
        "Documentation-focused sub-agent for targeted changes to READMEs, "
        "ADRs, design docs, comments, and other prose-heavy project materials."
    )
    return {
        "name": "scribe",
        "path": str(subagent_path),
        "config_path": str(config_path),
        "description": description,
        "developer_instructions": "You are scribe, a documentation editing agent.\n",
        "model": "gpt-5.3-codex-spark",
        "model_reasoning_effort": "medium",
        "sandbox_mode": "workspace-write",
    }


def _codex_args(name: str, config_path: Path, subagent_path: Path) -> dict[str, object]:
    """Build Codex module arguments from a manifest provider block."""
    entry = load_subagent_entry(name)
    codex = load_provider(name, "codex")
    args: dict[str, object] = {
        "name": name,
        "path": str(subagent_path),
        "config_path": str(config_path),
        "description": entry["description"],
        "developer_instructions": entry["instructions"],
        "model": codex["model"],
        "model_reasoning_effort": codex["reasoning_effort"],
        "sandbox_mode": codex["sandbox_mode"],
        "nickname_candidates": codex["nickname_candidates"],
    }
    if "mcp_servers" in codex:
        args["mcp_servers"] = codex["mcp_servers"]
    return args


def _load_toml(path: Path) -> dict[str, typ.Any]:
    """Load a generated TOML file as a mapping."""
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _assert_codex_module_fails(args: dict[str, object], message: str) -> None:
    """Assert the Codex subagent module fails with the expected message."""
    module_test_utils.assert_module_fails(
        typ.cast("_ModuleEntryPoint", codex_cli_subagent), args, message
    )


def _assert_no_generated_files(
    config_path: Path, subagent_path: Path, context: str
) -> None:
    """Assert neither the registry nor the subagent file was written in ``context``."""
    assert not config_path.exists(), f"module must not create config.toml {context}"
    assert not subagent_path.exists(), (
        f"module must not write the subagent file {context}"
    )


def _normalise_snapshot_home(generated: dict[str, str]) -> dict[str, str]:
    """Replace the controlled test home directory with a portable placeholder."""
    return {
        path: content.replace(SNAPSHOT_HOME, SNAPSHOT_HOME_PLACEHOLDER)
        for path, content in generated.items()
    }


def test_scribe_codex_subagent_generated_configuration_has_expected_properties(
    tmp_path: Path,
    snapshot: SnapshotAssertion,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify generated Scribe TOML files are well formed and idempotent."""
    args = _scribe_args(tmp_path / "unused-config.toml", tmp_path / "unused-agent.toml")
    _assert_codex_subagent_snapshot(tmp_path, args, snapshot, monkeypatch)


def _assert_codex_subagent_snapshot(
    tmp_path: Path,
    args: dict[str, object],
    snapshot: SnapshotAssertion,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Render a project-scoped Codex subagent and pin both generated files.

    The helper pins ``HOME`` so generated TOML is portable, asserts both
    output files round-trip through the structured result, and verifies
    idempotence without baking the developer's home directory into snapshots.
    """
    slug = str(args["name"])
    monkeypatch.setenv("HOME", SNAPSHOT_HOME)
    args.pop("config_path")
    args.pop("path")
    args["project_dir"] = str(tmp_path)
    args["scope"] = "project"

    result = run_module(codex_cli_subagent, args)
    assert result["changed"], (
        "run_module should report the subagent as changed on first run"
    )
    config_path = tmp_path / ".codex/config.toml"
    subagent_path = tmp_path / f".codex/agents/{slug}.toml"
    assert result["path"] == str(subagent_path), (
        "project scope should resolve the generated subagent path"
    )
    assert result["config_path"] == str(config_path), (
        "project scope should resolve the generated Codex registry path"
    )
    assert subagent_path.is_file(), "module should create the subagent TOML file"
    assert config_path.is_file(), "module should create the Codex registry TOML file"

    generated = {
        f"agents/{slug}.toml": subagent_path.read_text(encoding="utf-8"),
        "config.toml": config_path.read_text(encoding="utf-8"),
    }

    parsed_subagent = _load_toml(subagent_path)
    parsed_config = _load_toml(config_path)
    registry_entry = parsed_config["agents"][slug]

    assert parsed_subagent == result["subagent"], (
        "subagent file must parse back to the module's structured subagent result"
    )
    assert registry_entry == result["registry"], (
        "registry file must parse back to the module's structured registry result"
    )
    assert registry_entry["config_file"] == f"agents/{slug}.toml", (
        "registry should store a stable path relative to config.toml"
    )
    assert str(tmp_path) not in generated["config.toml"], (
        "registry TOML must not bake temporary absolute paths into config_file"
    )

    idempotent_result = run_module(codex_cli_subagent, args)
    assert not idempotent_result["changed"], (
        "second run with identical inputs should be idempotent"
    )
    assert _normalise_snapshot_home(generated) == snapshot, (
        f"rendered {slug} TOML must match the snapshot"
    )


def test_alchemist_codex_subagent_generated_configuration_has_expected_properties(
    tmp_path: Path,
    snapshot: SnapshotAssertion,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify generated alchemist TOML files are well formed and idempotent."""
    args = _codex_args(
        "alchemist", tmp_path / "unused-config.toml", tmp_path / "unused-agent.toml"
    )
    _assert_codex_subagent_snapshot(tmp_path, args, snapshot, monkeypatch)


def test_scrutineer_codex_subagent_generated_configuration_has_expected_properties(
    tmp_path: Path,
    snapshot: SnapshotAssertion,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify generated scrutineer TOML files pin the context_pack MCP wiring."""
    args = _codex_args(
        "scrutineer", tmp_path / "unused-config.toml", tmp_path / "unused-agent.toml"
    )
    _assert_codex_subagent_snapshot(tmp_path, args, snapshot, monkeypatch)


@pytest.mark.parametrize(
    ("mutate", "expected_error", "no_file_context"),
    [
        pytest.param(
            lambda args: args.pop("developer_instructions"),
            "developer_instructions is required when state=present",
            "after required-field validation fails",
            id="missing_required_field",
        ),
        pytest.param(
            lambda args: args.update({"model": "   "}),
            "model must not be empty when provided",
            "after model validation fails",
            id="blank_model_identifier",
        ),
        pytest.param(
            lambda args: args.update({"model_reasoning_effort": "   "}),
            "model_reasoning_effort must not be empty when provided",
            "after reasoning-effort validation fails",
            id="blank_reasoning_effort",
        ),
        pytest.param(
            lambda args: args.update({"sandbox_mode": "   "}),
            "sandbox_mode must not be empty when provided",
            "after sandbox-mode validation fails",
            id="blank_sandbox_mode",
        ),
    ],
)
def test_codex_subagent_rejects_invalid_present_args(
    tmp_path: Path,
    mutate: cabc.Callable[[dict[str, object]], object],
    expected_error: str,
    no_file_context: str,
) -> None:
    """Verify present subagents fail before writing TOML when args are invalid."""
    config_path = tmp_path / "config.toml"
    subagent_path = tmp_path / "agents/scribe.toml"
    args = _scribe_args(config_path, subagent_path)
    mutate(args)

    _assert_codex_module_fails(args, expected_error)
    _assert_no_generated_files(config_path, subagent_path, no_file_context)


@pytest.mark.parametrize(
    ("field", "error_fragment"),
    [
        ("model", "model must not be empty when provided"),
        (
            "model_reasoning_effort",
            "model_reasoning_effort must not be empty when provided",
        ),
        ("sandbox_mode", "sandbox_mode must not be empty when provided"),
    ],
)
@given(
    whitespace=st.text(
        alphabet=st.characters(whitelist_categories=("Zs", "Cc")), min_size=1
    ).filter(lambda value: not value.strip())
)
@settings(
    deadline=None,  # each example does file work
    max_examples=50,
    suppress_health_check=[
        HealthCheck.filter_too_much,
        HealthCheck.function_scoped_fixture,
    ],
)
def test_codex_subagent_rejects_all_whitespace_values(
    tmp_path: Path,
    field: str,
    error_fragment: str,
    whitespace: str,
) -> None:
    """Whitespace-only values for optional string fields must be rejected."""
    config_path = tmp_path / "config.toml"
    subagent_path = tmp_path / "agents/scribe.toml"
    args = _scribe_args(config_path, subagent_path)
    args[field] = whitespace

    validation_errors = codex_cli_subagent.validate_subagent_definition_params(args)
    assert validation_errors == [error_fragment], (
        f"{field!r} whitespace validation must return {[error_fragment]!r}, got "
        f"{validation_errors!r}"
    )
    _assert_codex_module_fails(
        args,
        error_fragment,
    )
    _assert_no_generated_files(
        config_path, subagent_path, f"when {field!r} is all-whitespace"
    )


@given(server_names=st.lists(_SUPPORTED_SERVER_NAME, max_size=12))
def test_build_mcp_server_config_preserves_supported_servers(
    server_names: list[str],
) -> None:
    """Supported MCP servers render as Codex's map-shaped config table."""
    assert (
        result := codex_subagent_helpers.build_mcp_server_config(server_names)
    ) is not None, (
        "MCP server table rendering should not omit an explicit supported "
        "server selection"
    )
    assert list(result) == list(dict.fromkeys(server_names)), (
        "MCP server table rendering should preserve first-seen selected server order"
    )
    assert all(
        server_config["command"] == "mcp-context-pack"
        for server_config in result.values()
    ), (
        "MCP server table rendering should use the registered context_pack "
        "command for every selected server"
    )


def test_codex_subagent_absent_removes_file_and_registry_entry(tmp_path: Path) -> None:
    """Verify absent subagents remove both managed Codex surfaces."""
    config_path = tmp_path / "config.toml"
    subagent_path = tmp_path / "agents/scribe.toml"
    present_args = _scribe_args(config_path, subagent_path)
    present_result = run_module(codex_cli_subagent, present_args)
    assert present_result["changed"], (
        "setup run should create the subagent before absent removal"
    )

    absent_result = run_module(
        codex_cli_subagent,
        {
            "name": "scribe",
            "path": str(subagent_path),
            "config_path": str(config_path),
            "state": "absent",
        },
    )

    assert absent_result["changed"], "absent run should report removal changes"
    assert not subagent_path.exists(), "absent run should remove the subagent file"
    assert "scribe" not in _load_toml(config_path).get("agents", {}), (
        "absent run should remove the registry entry"
    )


def test_codex_subagent_check_mode_reports_change_without_writing(
    tmp_path: Path,
) -> None:
    """Verify check mode reports planned changes without writing TOML files."""
    config_path = tmp_path / "config.toml"
    subagent_path = tmp_path / "agents/scribe.toml"
    args = _scribe_args(config_path, subagent_path)
    args["_ansible_check_mode"] = True

    result = run_module(codex_cli_subagent, args)

    assert result["changed"], "check mode should report the pending subagent change"
    _assert_no_generated_files(config_path, subagent_path, "in check mode")


def test_codex_subagent_extra_cannot_override_managed_fields(tmp_path: Path) -> None:
    """Verify extra values cannot replace validated managed subagent fields."""
    config_path = tmp_path / "config.toml"
    subagent_path = tmp_path / "agents/scribe.toml"
    args = _scribe_args(config_path, subagent_path)
    args["extra"] = {
        "developer_instructions": None,
        "model": "   ",
        "unmanaged_setting": "kept",
    }

    result = run_module(codex_cli_subagent, args)
    subagent = typ.cast("dict[str, object]", result["subagent"])

    assert subagent["developer_instructions"] == args["developer_instructions"], (
        "extra must not override managed developer instructions"
    )
    assert subagent["model"] == args["model"], (
        "extra must not override the validated model identifier"
    )
    assert subagent["unmanaged_setting"] == "kept", (
        "extra should preserve unmanaged keys that do not conflict"
    )


def test_codex_subagent_rejects_non_table_registry_root(tmp_path: Path) -> None:
    """Verify invalid existing registry structure fails without partial writes."""
    config_path = tmp_path / "config.toml"
    config_path.write_text('agents = "not-a-table"\n', encoding="utf-8")
    subagent_path = tmp_path / "agents/scribe.toml"

    _assert_codex_module_fails(
        _scribe_args(config_path, subagent_path),
        "Expected 'agents' to be a table",
    )
    assert config_path.read_text(encoding="utf-8") == 'agents = "not-a-table"\n', (
        "module must restore the original registry file after registry validation fails"
    )
    assert not subagent_path.exists(), (
        "module must roll back the subagent file when registry validation fails"
    )
