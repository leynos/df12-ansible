"""Read, validate, merge, and atomically replace bounded MCP registry JSON.

These primitives require callers to own serialization across a whole update;
registry_transaction supplies that boundary and its check-mode policy.
"""

from __future__ import annotations

import contextlib
import json
import os
import string
import tempfile
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_types,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _registry_size(descriptor: int) -> int:
    """Return the open registry descriptor's size.

    Returns
    -------
    int
        Registry size in bytes.

    Raises
    ------
    registry_types.RegistryError
        If the descriptor cannot be inspected.
    """
    try:
        return os.fstat(descriptor).st_size
    except OSError as exc:
        raise registry_types.RegistryError(registry_types.READ_FAILED) from exc


def _validate_registry_size(size: int, max_bytes: int) -> None:
    """Reject registries that exceed the configured byte limit.

    Raises
    ------
    registry_types.RegistryError
        If the registry exceeds the configured byte limit.
    """
    if size > max_bytes:
        raise registry_types.RegistryError(registry_types.REGISTRY_TOO_LARGE)


def _decode_registry_content(content: bytes) -> str:
    """Decode registry bytes as UTF-8.

    Returns
    -------
    str
        Decoded registry content.

    Raises
    ------
    registry_types.RegistryError
        If the content is not valid UTF-8.
    """
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise registry_types.RegistryError(registry_types.READ_FAILED) from exc


def _parse_registry_json(content: str) -> registry_types.JsonValue:
    """Parse decoded registry JSON.

    Returns
    -------
    registry_types.JsonValue
        Parsed registry value.

    Raises
    ------
    registry_types.RegistryError
        If the content is not valid JSON.
    """
    try:
        return typ.cast("registry_types.JsonValue", json.loads(content))
    except json.JSONDecodeError as exc:
        raise registry_types.RegistryError(registry_types.INVALID_JSON) from exc


def _load_registry_json(descriptor: int, max_bytes: int) -> registry_types.JsonValue:
    """Read at most one byte beyond the limit and parse the registry JSON.

    Returns
    -------
    registry_types.JsonValue
        Parsed registry value.

    Raises
    ------
    registry_types.RegistryError
        If the registry cannot be read or exceeds the byte limit.
    """
    try:
        content = os.read(descriptor, max_bytes + 1)
    except OSError as exc:
        raise registry_types.RegistryError(registry_types.READ_FAILED) from exc
    if len(content) > max_bytes:
        raise registry_types.RegistryError(registry_types.REGISTRY_TOO_LARGE)
    return _parse_registry_json(_decode_registry_content(content))


def _validate_registry_shape(
    data: registry_types.JsonValue,
) -> registry_types.JsonObject:
    """Return a registry whose root and optional server mapping are objects.

    Returns
    -------
    registry_types.JsonObject
        Validated registry mapping.

    Raises
    ------
    registry_types.RegistryError
        If the root or server mapping has an invalid shape.
    """
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise registry_types.RegistryError(registry_types.INVALID_REGISTRY_SHAPE)
    return data


def read_registry(path: Path, max_bytes: int) -> tuple[registry_types.JsonObject, bool]:
    """Read and validate bounded registry JSON under the caller's lock.

    Parameters
    ----------
    path : Path
        Registry file to read. A missing file represents an empty registry.
    max_bytes : int
        Non-negative byte limit; the same open descriptor is sized and read.

    Returns
    -------
    tuple[registry_types.JsonObject, bool]
        Validated registry mapping and whether the file existed. A missing
        registry returns ``({}, False)``.

    Raises
    ------
    registry_types.RegistryError
        If the file cannot be opened, read, decoded, parsed, or validated,
        including a file exceeding ``max_bytes``. Only a bounded category
        appears in the error message.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        return {}, False
    except OSError as exc:
        raise registry_types.RegistryError(registry_types.READ_FAILED) from exc
    try:
        _validate_registry_size(_registry_size(descriptor), max_bytes)
        return _validate_registry_shape(
            _load_registry_json(descriptor, max_bytes)
        ), True
    finally:
        os.close(descriptor)


def registry_mode_changed(path: Path, expected_mode: int) -> bool:
    """Compare existing registry permissions with the requested mode.

    Parameters
    ----------
    path : Path
        Registry file whose permission bits should be inspected.
    expected_mode : int
        Expected permission bits, normally the validated private mode ``0600``.

    Returns
    -------
    bool
        Whether the file's low nine permission bits differ. A missing file
        returns ``False``; the transaction's content comparison detects its
        required creation separately.

    Raises
    ------
    registry_types.RegistryError
        If file metadata cannot be read, with the ``[read-failed]`` category.
    """
    try:
        return path.stat().st_mode & 0o777 != expected_mode
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise registry_types.RegistryError(registry_types.READ_FAILED) from exc


def merge_registry(
    current: registry_types.JsonObject,
    managed_servers: cabc.Mapping[str, registry_types.JsonValue],
) -> registry_types.JsonObject:
    """Preserve operator data while replacing managed entries wholesale.

    Parameters
    ----------
    current : registry_types.JsonObject
        Validated registry containing an optional object-valued ``mcpServers``.
    managed_servers : Mapping[str, registry_types.JsonValue]
        Caller-owned server definitions to replace or add by name.

    Returns
    -------
    registry_types.JsonObject
        A new top-level registry and server mapping. Unmanaged entries and
        unrelated top-level values are retained; neither input is mutated.

    Notes
    -----
    Nested server definitions are replaced rather than deep-merged, so stale
    keys in an existing managed entry do not survive.
    """
    merged = dict(current)
    current_servers = typ.cast(
        "registry_types.JsonObject", current.get("mcpServers", {})
    )
    merged["mcpServers"] = {**current_servers, **managed_servers}
    return merged


def render_registry(registry: registry_types.JsonObject) -> str:
    """Render canonical JSON without accepting nonfinite managed values.

    Parameters
    ----------
    registry : registry_types.JsonObject
        Registry mapping to serialize; no content is logged or returned by the
        surrounding Ansible transaction.

    Returns
    -------
    str
        JSON with sorted keys, two-space indentation, and a final newline.

    Raises
    ------
    registry_types.RegistryError
        If a value is not JSON-serializable or is nonfinite, with the bounded
        ``[invalid-managed-server-set]`` category.
    """
    try:
        return json.dumps(registry, allow_nan=False, indent=2, sort_keys=True) + "\n"
    except (TypeError, ValueError) as exc:
        raise registry_types.RegistryError(
            registry_types.INVALID_MANAGED_SERVER_SET
        ) from exc


def atomic_write(path: Path, content: str, mode: int) -> None:
    """Atomically replace a registry and flush its file and directory.

    Parameters
    ----------
    path : Path
        Target registry in an existing directory. The caller must hold its
        registry lock across the complete read, merge, and write transaction.
    content : str
        UTF-8 JSON text already validated and rendered by ``render_registry``.
    mode : int
        Validated permission bits to apply before publishing the temporary
        file, normally the private registry mode ``0600``.

    Raises
    ------
    registry_types.RegistryError
        If creation, writing, replacement, or synchronization fails, with the
        bounded ``[write-failed]`` category.

    Notes
    -----
    A sibling temporary file prevents readers from seeing partial content.
    Descriptor ownership is tracked through ``fdopen`` so pre-transfer failure
    closes the descriptor, and failed writes remove the temporary file.
    """
    try:
        descriptor, temporary_path = tempfile.mkstemp(
            prefix=f".{path.name}.", dir=path.parent
        )
    except OSError as exc:
        raise registry_types.RegistryError(registry_types.WRITE_FAILED) from exc
    has_transferred_descriptor_ownership = False
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "w", encoding="utf-8") as temporary_file:
            has_transferred_descriptor_ownership = True
            temporary_file.write(content)
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        Path(temporary_path).replace(path)
        directory_descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except OSError as exc:
        if not has_transferred_descriptor_ownership:
            with contextlib.suppress(OSError):
                os.close(descriptor)
        with contextlib.suppress(FileNotFoundError):
            Path(temporary_path).unlink()
        raise registry_types.RegistryError(registry_types.WRITE_FAILED) from exc


def parse_mode(value: str) -> int:
    """Parse either supported octal spelling of the private registry mode.

    Parameters
    ----------
    value : str
        Three or four octal digits supplied by the Ansible ``mode`` option.

    Returns
    -------
    int
        The private permission value ``0o600``.

    Raises
    ------
    registry_types.RegistryError
        If the spelling is invalid or the value is not ``0600``, with the
        bounded ``[invalid-mode]`` category.

    Examples
    --------
    >>> parse_mode("0600") == parse_mode("600") == 0o600
    True
    """
    if len(value) not in {3, 4} or any(
        character not in string.octdigits for character in value
    ):
        raise registry_types.RegistryError(registry_types.INVALID_MODE)
    mode = int(value, 8)
    if mode != registry_types.PRIVATE_MODE:
        raise registry_types.RegistryError(registry_types.INVALID_MODE)
    return mode
