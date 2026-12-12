"""Behavioural tests for the mcp_cli locked registry transaction."""

import json
import os
import typing as typ
from pathlib import Path
from types import ModuleType

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_document,
    registry_types,
)
from conftest import McpCliRegistryTransactionOptions, update_mcp_cli_registry
from hypothesis import given
from hypothesis import strategies as st
from syrupy.assertion import SnapshotAssertion
from test_yaml_task_utils import load_yaml_mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
MCP_CLI_ROLE = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/mcp_cli"
MCP_CLI_DEFAULTS = MCP_CLI_ROLE / "defaults/main.yml"

JSON_SCALAR = (
    st.none()
    | st.booleans()
    | st.integers(min_value=-1_000_000, max_value=1_000_000)
    | st.text(max_size=20)
)
JSON_VALUE = st.recursive(
    JSON_SCALAR,
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(st.text(max_size=12), children, max_size=3)
    ),
    max_leaves=10,
)
OPERATOR_KEY = st.text(min_size=1, max_size=12).map(lambda key: f"operator_{key}")
REGISTRY_STATE = st.tuples(
    st.dictionaries(OPERATOR_KEY, JSON_VALUE, max_size=3),
    st.dictionaries(OPERATOR_KEY, JSON_VALUE, max_size=3),
)


@pytest.fixture(scope="module")
def defaults() -> dict[str, object]:
    """Return the parsed role defaults."""
    return load_yaml_mapping(MCP_CLI_DEFAULTS)


def test_mcp_cli_merge_seeds_a_host_without_a_registry(
    defaults: dict[str, object],
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A host with no registry file gets exactly the managed servers."""
    servers = typ.cast("registry_types.JsonObject", defaults["mcp_cli_servers"])

    result = update_mcp_cli_registry(
        registry_helper, tmp_path / "servers.json", servers
    )

    assert result["changed"] is True, "a seeded registry transaction must change"
    assert result["registry_state"] == "new", (
        "a missing registry must report the new registry state"
    )
    assert json.loads((tmp_path / "servers.json").read_text(encoding="utf-8")) == {
        "mcpServers": servers
    }, "the written registry must contain exactly the managed server set"


def test_mcp_cli_transaction_reports_bounded_timing_metrics(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A successful transaction returns fixed-label, secret-free telemetry."""
    timing = registry_types.LockTimingDependencies(
        monotonic_clock=lambda: 10.0,
        sleeper=lambda _: pytest.fail("an uncontended transaction must not sleep"),
    )

    result = update_mcp_cli_registry(
        registry_helper,
        tmp_path / "servers.json",
        {"managed": {"command": "managed"}},
        options=McpCliRegistryTransactionOptions(timing=timing),
    )

    expected_metrics = {
        "lock": {"outcome": "acquired", "retries": 0, "duration_ms": 0},
        "read_merge_write": {"outcome": "updated", "duration_ms": 0},
        "transaction": {"outcome": "updated", "duration_ms": 0},
    }
    assert result["metrics"] == expected_metrics, (
        "the helper must expose only fixed labels and bounded durations"
    )


def test_mcp_cli_merge_preserves_unrelated_operator_configuration(
    defaults: dict[str, object],
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Operator-added servers and unrelated top-level keys survive a converge."""
    path = tmp_path / "servers.json"
    path.write_text(
        json.dumps({
            "mcpServers": {"operator": {"url": "https://mcp.example.org/mcp"}},
            "serverAuth": {"provider": "bearer"},
        }),
        encoding="utf-8",
    )
    servers = typ.cast("registry_types.JsonObject", defaults["mcp_cli_servers"])

    update_mcp_cli_registry(registry_helper, path, servers)

    merged = json.loads(path.read_text(encoding="utf-8"))
    assert merged["serverAuth"] == {"provider": "bearer"}, (
        "operator-owned top-level authentication configuration must survive"
    )
    assert merged["mcpServers"]["operator"] == {"url": "https://mcp.example.org/mcp"}, (
        "operator-added servers must survive the managed registry merge"
    )


def test_mcp_cli_merge_replaces_a_stale_managed_entry(
    defaults: dict[str, object],
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A managed entry is replaced wholesale, not deep-merged with stale keys."""
    path = tmp_path / "servers.json"
    path.write_text(
        json.dumps({
            "mcpServers": {"deepwiki": {"command": "stale-deepwiki", "args": []}}
        }),
        encoding="utf-8",
    )
    servers = typ.cast("registry_types.JsonObject", defaults["mcp_cli_servers"])

    update_mcp_cli_registry(registry_helper, path, servers)

    merged = json.loads(path.read_text(encoding="utf-8"))
    assert merged["mcpServers"]["deepwiki"] == servers["deepwiki"], (
        "a stale DeepWiki transport must be replaced wholesale"
    )


@given(registry_state=REGISTRY_STATE)
def test_mcp_cli_merge_preserves_operator_values_and_converges(
    defaults: dict[str, object],
    registry_helper: ModuleType,
    registry_state: tuple[registry_types.JsonObject, registry_types.JsonObject],
) -> None:
    """Preserve unrelated values, replace managed entries, and converge."""
    operator_top_level, operator_servers = registry_state
    existing: registry_types.JsonObject = {
        **operator_top_level,
        "mcpServers": {
            **operator_servers,
            "deepwiki": {"command": "stale-deepwiki", "args": []},
            "codegraph": {"url": "https://stale.example/mcp"},
        },
    }
    servers = typ.cast("registry_types.JsonObject", defaults["mcp_cli_servers"])

    merged = registry_document.merge_registry(existing, servers)
    second = registry_document.merge_registry(merged, servers)

    assert second == merged, "a second merge must be idempotent"
    merged_servers = merged["mcpServers"]
    assert isinstance(merged_servers, dict), (
        "the merged server set must remain an object"
    )
    for name, value in operator_top_level.items():
        assert merged[name] == value, f"merge must preserve top-level key {name!r}"
    for name, value in operator_servers.items():
        assert merged_servers[name] == value, (
            f"merge must preserve operator server {name!r}"
        )
    for name, value in servers.items():
        assert merged_servers[name] == value, (
            f"merge must replace managed server {name!r} wholesale"
        )


def test_mcp_cli_rejects_registry_larger_than_the_configured_limit(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """The size bound fails before a full operator registry read."""
    path = tmp_path / "servers.json"
    path.write_text("x" * 11, encoding="utf-8")

    with pytest.raises(registry_types.RegistryError, match=r"registry-too-large"):
        update_mcp_cli_registry(
            registry_helper,
            path,
            {},
            options=McpCliRegistryTransactionOptions(max_bytes=10),
        )


def test_mcp_cli_transaction_rejects_an_invalid_managed_server_set(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """The helper emits its bounded category for a non-mapping server set."""
    with pytest.raises(
        registry_types.RegistryError, match=r"invalid-managed-server-set"
    ):
        update_mcp_cli_registry(registry_helper, tmp_path / "servers.json", [])


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_mcp_cli_rejects_nonfinite_managed_server_values(
    registry_helper: ModuleType,
    tmp_path: Path,
    value: float,
) -> None:
    """The registry rejects values that cannot be encoded as standard JSON."""
    registry_path = tmp_path / "servers.json"
    original = '{"mcpServers": {"operator": {"url": "https://operator.test"}}}\n'
    registry_path.write_text(original, encoding="utf-8")

    with pytest.raises(
        registry_types.RegistryError, match=r"invalid-managed-server-set"
    ):
        update_mcp_cli_registry(
            registry_helper,
            registry_path,
            {"managed": {"timeout": value}},
        )

    assert registry_path.read_text(encoding="utf-8") == original, (
        "an invalid managed value must leave the existing registry unchanged"
    )


def test_mcp_cli_renders_the_merged_registry_once_per_write(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A changed transaction reuses its rendered merged content for the write."""
    calls: list[registry_types.JsonObject] = []
    original_render = registry_document.render_registry

    def record_render(registry: registry_types.JsonObject) -> str:
        """Record each render while preserving normal serialization."""
        calls.append(registry)
        return original_render(registry)

    monkeypatch.setattr(registry_document, "render_registry", record_render)

    update_mcp_cli_registry(
        registry_helper,
        tmp_path / "servers.json",
        {"managed": {"command": "managed-mcp"}},
    )

    merged_render_count = 0
    for registry in calls:
        servers = registry.get("mcpServers")
        if isinstance(servers, dict) and servers.get("managed") == {
            "command": "managed-mcp"
        }:
            merged_render_count += 1
    assert merged_render_count == 1, (
        "a changed transaction must render the merged registry once and reuse it"
    )


def test_mcp_cli_transaction_reports_atomic_write_failures(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Temporary-file creation failures preserve the bounded write category."""

    def fail_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
        """Simulate an unavailable filesystem for the atomic replacement."""
        msg = "temporary file unavailable"
        raise OSError(msg)

    monkeypatch.setattr(registry_document.tempfile, "mkstemp", fail_mkstemp)

    with pytest.raises(registry_types.RegistryError, match=r"write-failed"):
        update_mcp_cli_registry(
            registry_helper,
            tmp_path / "servers.json",
            {"managed": {"command": "managed"}},
        )


def test_mcp_cli_atomic_write_closes_descriptor_when_mode_setting_fails(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A failed temporary-file mode restriction closes the owned descriptor."""
    temporary_path = tmp_path / ".servers.json.temporary"
    descriptor = os.open(temporary_path, os.O_CREAT | os.O_RDWR, 0o600)
    closed_descriptors: list[int] = []
    original_close = os.close

    def fail_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
        """Return a known descriptor so its failure cleanup is observable."""
        return descriptor, str(temporary_path)

    def fail_fchmod(received_descriptor: int, mode: int) -> None:
        """Simulate failure before ownership transfers to fdopen."""
        msg = "temporary mode failure"
        raise OSError(msg)

    def record_close(received_descriptor: int) -> None:
        """Record descriptor cleanup while preserving the real close operation."""
        closed_descriptors.append(received_descriptor)
        original_close(received_descriptor)

    monkeypatch.setattr(registry_document.tempfile, "mkstemp", fail_mkstemp)
    monkeypatch.setattr(registry_document.os, "fchmod", fail_fchmod)
    monkeypatch.setattr(registry_document.os, "close", record_close)

    with pytest.raises(registry_types.RegistryError, match=r"write-failed"):
        registry_document.atomic_write(tmp_path / "servers.json", "{}\n", 0o600)

    assert closed_descriptors == [descriptor], (
        "a mode-setting failure before fdopen must close the temporary descriptor"
    )
    assert not temporary_path.exists(), (
        "a failed temporary write must remove its unlinked staging file"
    )


def test_mcp_cli_transaction_maps_mode_metadata_errors_to_read_failures(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Registry mode metadata failures retain the bounded read category."""
    path = tmp_path / "servers.json"
    path.write_text('{\n  "mcpServers": {}\n}\n', encoding="utf-8")
    original_stat = Path.stat

    def fail_registry_stat(candidate: Path) -> os.stat_result:
        """Simulate a metadata read failure for the managed registry only."""
        if candidate == path:
            msg = "registry metadata unavailable"
            raise OSError(msg)
        return original_stat(candidate)

    monkeypatch.setattr(Path, "stat", fail_registry_stat)

    with pytest.raises(registry_types.RegistryError, match=r"read-failed"):
        update_mcp_cli_registry(registry_helper, path, {})


def test_mcp_cli_merged_registry_json_snapshot(
    defaults: dict[str, object],
    registry_helper: ModuleType,
    snapshot: SnapshotAssertion,
    tmp_path: Path,
) -> None:
    """Pin the stable, credential-redacted registry JSON written by the role."""
    path = tmp_path / "servers.json"
    path.write_text(
        json.dumps({
            "operatorSetting": {"enabled": True},
            "serverAuth": {"token": "<redacted>"},
            "mcpServers": {"operator": {"url": "https://operator.example/mcp"}},
        }),
        encoding="utf-8",
    )
    update_mcp_cli_registry(
        registry_helper,
        path,
        typ.cast("registry_types.JsonObject", defaults["mcp_cli_servers"]),
    )

    assert path.read_text(encoding="utf-8") == snapshot, (
        "merged registry JSON must retain the approved stable output shape"
    )
