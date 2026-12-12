"""Boundary tests for the mcp_cli registry reader."""

import collections.abc as cabc
import dataclasses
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


@pytest.fixture
def _isolate_registry_os(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep registry syscall mocks from changing pytest's shared OS module."""
    registry_os = ModuleType("registry_os")
    registry_os.__dict__.update(vars(os))
    monkeypatch.setattr(registry_document, "os", registry_os)


def test_mcp_cli_read_registry_reports_a_missing_registry(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A missing registry reports the existing absent-file contract."""
    assert registry_document.read_registry(tmp_path / "servers.json", 1024) == (
        {},
        False,
    ), "a missing registry must retain the documented empty, absent-file result"


def test_mcp_cli_read_registry_accepts_a_registry_at_the_size_limit(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A registry exactly at the byte limit remains readable."""
    registry = {"mcpServers": {}}
    content = json.dumps(registry, separators=(",", ":"))
    path = tmp_path / "servers.json"
    path.write_text(content, encoding="utf-8")

    assert registry_document.read_registry(path, len(content)) == (registry, True), (
        "a registry exactly at the configured size limit must remain readable"
    )


@pytest.mark.usefixtures("_isolate_registry_os")
def test_mcp_cli_read_registry_rejects_oversize_before_reading(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """The size guard prevents a full read of an oversized registry."""
    path = tmp_path / "servers.json"
    path.write_text("x" * 11, encoding="utf-8")

    def unexpected_read(*args: object, **kwargs: object) -> typ.Never:
        """Fail if the size guard attempts a full registry read."""
        pytest.fail("an oversized registry must not be read")

    monkeypatch.setattr(registry_document.os, "read", unexpected_read)

    with pytest.raises(registry_types.RegistryError, match=r"registry-too-large"):
        registry_document.read_registry(path, 10)


@dataclasses.dataclass(frozen=True, slots=True)
class _RegistryReadFailureCase:
    """One descriptor operation that must map denial to read-failed."""

    system_call: str
    operation: cabc.Callable[[ModuleType, int], object]


@pytest.mark.usefixtures("_isolate_registry_os")
@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _RegistryReadFailureCase(
                "fstat", lambda helper, descriptor: helper._registry_size(descriptor)
            ),
            id="registry_size",
        ),
        pytest.param(
            _RegistryReadFailureCase(
                "read",
                lambda helper, descriptor: helper._load_registry_json(descriptor, 1024),
            ),
            id="load_registry_json",
        ),
    ],
)
def test_mcp_cli_registry_operations_report_read_failures(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    case: _RegistryReadFailureCase,
    tmp_path: Path,
) -> None:
    """Denied descriptor operations retain the bounded read-failed category."""
    path = tmp_path / "servers.json"
    path.write_text("{}", encoding="utf-8")
    descriptor = os.open(path, os.O_RDONLY)
    try:

        def raise_permission_error(*args: object, **kwargs: object) -> typ.Never:
            """Simulate a denied registry descriptor operation."""
            raise PermissionError

        monkeypatch.setattr(
            registry_document.os, case.system_call, raise_permission_error
        )
        with pytest.raises(registry_types.RegistryError, match=r"read-failed"):
            case.operation(registry_document, descriptor)
    finally:
        os.close(descriptor)


def test_mcp_cli_load_registry_json_rejects_invalid_json(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Malformed JSON retains the bounded invalid-json error category."""
    path = tmp_path / "servers.json"
    path.write_text("{", encoding="utf-8")

    with pytest.raises(registry_types.RegistryError, match=r"invalid-json"):
        registry_document.read_registry(path, 1024)


def test_mcp_cli_load_registry_json_reports_invalid_utf8_as_a_read_failure(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """An invalid UTF-8 registry retains the read-failed category."""
    path = tmp_path / "servers.json"
    path.write_bytes(b"\xff")

    with pytest.raises(registry_types.RegistryError, match=r"read-failed"):
        registry_document.read_registry(path, 1024)


def test_mcp_cli_validate_registry_shape_rejects_non_mapping(
    registry_helper: ModuleType,
) -> None:
    """A non-mapping registry root retains the shape validation failure."""
    with pytest.raises(registry_types.RegistryError, match=r"invalid-registry-shape"):
        registry_document._validate_registry_shape([])


def test_mcp_cli_validate_registry_shape_rejects_non_mapping_servers(
    registry_helper: ModuleType,
) -> None:
    """A non-mapping mcpServers value retains the shape validation failure."""
    with pytest.raises(registry_types.RegistryError, match=r"invalid-registry-shape"):
        registry_document._validate_registry_shape({"mcpServers": []})


@pytest.mark.usefixtures("_isolate_registry_os")
def test_mcp_cli_read_registry_uses_the_descriptor_it_validated(
    monkeypatch: pytest.MonkeyPatch,
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """Replacing the path after fstat cannot bypass the bounded open descriptor."""
    path = tmp_path / "servers.json"
    original = {"mcpServers": {"operator": {"url": "https://old.invalid"}}}
    path.write_text(json.dumps(original), encoding="utf-8")
    replacement = tmp_path / "replacement.json"
    replacement.write_text("x" * 2048, encoding="utf-8")
    original_fstat = registry_document.os.fstat
    read_sizes: list[int] = []
    original_read = registry_document.os.read

    def replace_path_after_stat(descriptor: int) -> os.stat_result:
        """Swap the pathname after sizing the descriptor under test."""
        result = original_fstat(descriptor)
        replacement.replace(path)
        return result

    def record_bounded_read(descriptor: int, size: int) -> bytes:
        """Record the descriptor read bound before delegating to the OS."""
        read_sizes.append(size)
        return original_read(descriptor, size)

    monkeypatch.setattr(registry_document.os, "fstat", replace_path_after_stat)
    monkeypatch.setattr(registry_document.os, "read", record_bounded_read)

    assert registry_document.read_registry(path, 1024) == (original, True), (
        "the read must return the sized descriptor's content, not the replacement file"
    )
    assert read_sizes == [1025], (
        "the sized descriptor's read must remain bounded to max_bytes + 1"
    )


def test_mcp_cli_read_registry_returns_a_valid_registry_unchanged(
    registry_helper: ModuleType,
    tmp_path: Path,
) -> None:
    """A valid operator registry returns unchanged with an existing-state flag."""
    registry = {
        "serverAuth": {"provider": "bearer"},
        "mcpServers": {"operator": {"url": "https://mcp.example.org/mcp"}},
    }
    path = tmp_path / "servers.json"
    path.write_text(json.dumps(registry), encoding="utf-8")

    assert registry_document.read_registry(path, 1024) == (registry, True), (
        "a valid registry must return unchanged with its existing-state flag"
    )
