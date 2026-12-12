"""Test the MCP CLI registry Ansible module entrypoint contract.

These tests exercise the public module boundary for atomic registry updates,
input validation, check mode, and sensitive argument redaction.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.modules import (
    mcp_cli_registry,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
    run_module,
)


def _assert_missing_registry_check_mode(
    args: dict[str, object], check_path: Path
) -> None:
    """Assert check mode reports creation without changing a missing registry."""
    check_result = run_module(
        mcp_cli_registry,
        {
            **args,
            "path": str(check_path),
            "lock_path": str(check_path.with_suffix(".json.lock")),
            "_ansible_check_mode": True,
        },
    )
    assert check_result["changed"] is True, (
        "check mode must report that it would create the missing registry"
    )
    assert not check_path.exists(), "check mode must not write the registry"
    assert not check_path.with_suffix(".json.lock").exists(), (
        "check mode must not create the registry lock"
    )


def _assert_existing_registry_check_mode(
    args: dict[str, object], existing_check_path: Path, original_check_content: str
) -> None:
    """Assert check mode reports updates without changing an existing registry."""
    existing_check_path.write_text(original_check_content, encoding="utf-8")
    existing_check_result = run_module(
        mcp_cli_registry,
        {
            **args,
            "path": str(existing_check_path),
            "lock_path": str(existing_check_path.with_suffix(".json.lock")),
            "_ansible_check_mode": True,
        },
    )
    assert existing_check_result["changed"] is True, (
        "check mode must report an existing registry that would be updated"
    )
    assert existing_check_result["metrics"]["lock"]["outcome"] == "not-attempted", (
        "check mode must not attempt to acquire the registry lock"
    )
    assert existing_check_path.read_text(encoding="utf-8") == original_check_content, (
        "check mode must not change an existing registry"
    )
    assert not existing_check_path.with_suffix(".json.lock").exists(), (
        "check mode must not create a lock for an existing registry"
    )


def test_mcp_cli_registry_merges_servers_atomically_and_supports_check_mode(
    tmp_path: Path,
) -> None:
    """The registry module preserves operator data without returning it."""
    path = tmp_path / "servers.json"
    path.write_text(
        json.dumps({"mcpServers": {"operator": {"url": "https://operator.test"}}}),
        encoding="utf-8",
    )
    args: dict[str, object] = {
        "path": str(path),
        "lock_path": str(path.with_suffix(".json.lock")),
        "managed_servers": {"managed": {"command": "managed-mcp"}},
        "mode": "0600",
    }

    result = run_module(mcp_cli_registry, args)

    assert result["changed"] is True, "a changed managed server set must report changed"
    assert result["registry_state"] == "existing", (
        "an existing registry must report its pre-transaction state"
    )
    assert "mcpServers" not in result, "module results must not expose registry content"
    rendered = json.loads(path.read_text(encoding="utf-8"))
    assert rendered["mcpServers"] == {
        "operator": {"url": "https://operator.test"},
        "managed": {"command": "managed-mcp"},
    }, "the registry must preserve operator entries and add managed entries"
    assert run_module(mcp_cli_registry, args)["changed"] is False, (
        "an unchanged managed server set must converge idempotently"
    )

    _assert_missing_registry_check_mode(args, tmp_path / "check.json")

    original_check_content = json.dumps({
        "mcpServers": {"operator": {"url": "https://operator.test"}}
    })
    _assert_existing_registry_check_mode(
        args,
        tmp_path / "existing-check.json",
        original_check_content,
    )


@pytest.mark.parametrize(
    ("overrides", "category"),
    [
        ({"max_bytes": -1}, "[invalid-max-bytes]"),
        ({"lock_timeout": float("nan")}, "[invalid-lock-timeout]"),
        ({"lock_timeout": float("inf")}, "[invalid-lock-timeout]"),
        ({"lock_timeout": float("-inf")}, "[invalid-lock-timeout]"),
        ({"lock_timeout": 61}, "[invalid-lock-timeout]"),
        ({"mode": "0644"}, "[invalid-mode]"),
        ({"mode": "0777"}, "[invalid-mode]"),
    ],
)
def test_mcp_cli_registry_entrypoint_rejects_invalid_transaction_parameters(
    tmp_path: Path,
    overrides: dict[str, object],
    category: str,
) -> None:
    """The entrypoint rejects invalid bounds and non-private registry modes."""
    path = tmp_path / "servers.json"
    assert_module_fails(
        mcp_cli_registry,
        {
            "path": str(path),
            "lock_path": str(path.with_suffix(".json.lock")),
            "managed_servers": {"managed": {"command": "managed-mcp"}},
            **overrides,
        },
        category,
    )


@pytest.mark.parametrize(
    ("overrides", "category"),
    [
        ({"max_bytes": -1}, "[invalid-max-bytes]"),
        ({"lock_timeout": float("inf")}, "[invalid-lock-timeout]"),
        ({"lock_timeout": 61}, "[invalid-lock-timeout]"),
        ({"mode": "0644"}, "[invalid-mode]"),
    ],
)
def test_validate_transaction_parameters_is_pure_and_raises_registry_error(
    tmp_path: Path,
    overrides: dict[str, object],
    category: str,
) -> None:
    """The validator refuses bad bounds with a bracketed category and no module.

    The helper accepts plain values, so it is exercised here without an
    ``AnsibleModule`` fixture; ``main()`` is the only place that turns the
    raised ``RegistryError`` into a failed module result.
    """
    params: dict[str, object] = {
        "path": str(tmp_path / "servers.json"),
        "lock_path": str(tmp_path / "servers.json.lock"),
        "max_bytes": 1048576,
        "mode": "0600",
        "lock_timeout": 10,
        **overrides,
    }

    with pytest.raises(
        mcp_cli_registry.registry_types.RegistryError, match="\\[invalid-"
    ) as exc:
        mcp_cli_registry.validate_transaction_parameters(params, check_mode=False)

    assert str(exc.value) == category, (
        "the raised category must match the module boundary's message suffix"
    )


def test_validate_transaction_parameters_returns_a_transaction(
    tmp_path: Path,
) -> None:
    """Valid plain values produce a transaction carrying the supplied paths."""
    params = {
        "path": str(tmp_path / "servers.json"),
        "lock_path": str(tmp_path / "servers.json.lock"),
        "max_bytes": 2048,
        "mode": "0600",
        "lock_timeout": 5,
    }

    transaction = mcp_cli_registry.validate_transaction_parameters(
        params, check_mode=True
    )

    assert transaction.registry_path == tmp_path / "servers.json", (
        f"expected the registry path to carry through, got {transaction.registry_path!r}"
    )
    assert transaction.lock_path == tmp_path / "servers.json.lock", (
        f"expected the lock path to carry through, got {transaction.lock_path!r}"
    )
    assert transaction.max_bytes == 2048, (
        f"expected max_bytes to carry through, got {transaction.max_bytes!r}"
    )
    assert transaction.mode == 0o600, (
        f"expected the mode to be parsed as octal, got {oct(transaction.mode)}"
    )
    assert transaction.lock_timeout_seconds == 5, (
        f"expected the lock timeout to carry through, got "
        f"{transaction.lock_timeout_seconds!r}"
    )
    assert transaction.check_mode is True, (
        f"expected check_mode to carry through, got {transaction.check_mode!r}"
    )


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_mcp_cli_registry_entrypoint_rejects_nonfinite_managed_values(
    tmp_path: Path,
    value: float,
) -> None:
    """The entrypoint rejects values that cannot be serialized as JSON."""
    path = tmp_path / "servers.json"
    assert_module_fails(
        mcp_cli_registry,
        {
            "path": str(path),
            "lock_path": str(path.with_suffix(".json.lock")),
            "managed_servers": {"managed": {"timeout": value}},
        },
        "[invalid-managed-server-set]",
    )


def test_mcp_cli_registry_redacts_managed_servers_at_module_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The module marks caller-supplied server definitions as sensitive."""
    captured_spec: dict[str, object] = {}

    class CapturingAnsibleModule:
        """Capture the entrypoint specification without running a transaction."""

        check_mode = False

        def __init__(self, **kwargs: object) -> None:
            """Capture the keyword arguments passed to ``AnsibleModule``."""
            self.params: dict[str, object] = {}
            captured_spec.update(kwargs)

    def stop_after_capture(*_args: object, **_kwargs: object) -> typ.NoReturn:
        """Stop the entrypoint after it creates the Ansible module."""
        message = "argument specification captured"
        raise RuntimeError(message)

    monkeypatch.setattr(
        "ansible.module_utils.basic.AnsibleModule", CapturingAnsibleModule
    )
    monkeypatch.setattr(
        mcp_cli_registry, "validate_transaction_parameters", stop_after_capture
    )

    with pytest.raises(RuntimeError, match="argument specification captured"):
        mcp_cli_registry.main()

    argument_spec = captured_spec["argument_spec"]
    assert isinstance(argument_spec, dict), (
        "the entrypoint must declare an argument spec"
    )
    managed_servers_spec = argument_spec["managed_servers"]
    assert isinstance(managed_servers_spec, dict), (
        "managed_servers must retain its explicit dictionary specification"
    )
    assert managed_servers_spec["no_log"] is True, (
        "managed server definitions must be redacted at the module boundary"
    )
