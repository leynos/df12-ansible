"""Validate and construct DeepSeek hook TOML containers.

Container adaptation is reused only by DeepSeek hook updates; provisioning and
write decisions remain in hook_ops.
"""

from __future__ import annotations

import collections.abc as cabc
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)


def ensure_hook_toml_shape(
    path: str, data: object
) -> cabc.MutableMapping[str, typ.Any]:
    """Return a mutable TOML root object or raise a contextual validation error.

    Returns
    -------
    cabc.MutableMapping[str, Any]
        The validated mutable TOML root mapping.

    Raises
    ------
    TypeError
        If the TOML value has the wrong container type.
    """
    if not isinstance(data, cabc.MutableMapping):
        msg = f"Expected TOML root object path={path!r}"
        raise TypeError(msg)
    return data


def ensure_hooks_root(
    path: str,
    data: cabc.MutableMapping[str, typ.Any],
) -> cabc.MutableMapping[str, typ.Any]:
    """Return the mutable DeepSeek-TUI hooks table.

    Returns
    -------
    cabc.MutableMapping[str, Any]
        The validated mutable hooks table in the TOML document.

    Raises
    ------
    TypeError
        If the TOML value has the wrong container type.
    """
    hooks_root = data.setdefault("hooks", {})
    if not isinstance(hooks_root, cabc.MutableMapping):
        msg = f"Expected 'hooks' to be a table path={path!r}"
        raise TypeError(msg)
    return hooks_root


def _is_tomlkit_container(obj: object) -> bool:
    """Return whether *obj* is a tomlkit document node rather than a plain value.

    A formatting-preserving load returns tomlkit containers; check mode
    without tomlkit returns plain ``dict``/``list`` objects. Keying off the
    defining module avoids importing tomlkit internals just to type-check.

    Returns
    -------
    bool
        Whether the value is a container supplied by tomlkit.
    """
    return type(obj).__module__.split(".")[0] == "tomlkit"


def _unwrap_hook(hook: object) -> object:
    """Return a plain mapping view of *hook*, unwrapping tomlkit containers.

    tomlkit wrapper types subclass ``dict``/``list`` but their item-level
    wrappers can interfere with identity and equality checks, so callers
    compare against the unwrapped value.

    Returns
    -------
    object
        The plain Python value represented by the hook entry.
    """
    return (
        _agent_config_common.unwrap_toml(hook) if _is_tomlkit_container(hook) else hook
    )


def _new_hook_entry_list(
    hooks_root: cabc.MutableMapping[str, typ.Any],
) -> cabc.MutableSequence[object]:
    """Return an empty hook-entry container matching the document engine.

    A tomlkit-backed document gets an array-of-tables so entries render as
    ``[[hooks.hooks]]`` rather than an inline array of inline tables. A plain
    mapping gets a plain list rendered later by the deterministic writer.

    Returns
    -------
    cabc.MutableSequence[object]
        An empty list container compatible with the active TOML document
        engine.
    """
    if _is_tomlkit_container(hooks_root):
        import tomlkit

        return tomlkit.aot()
    return []


def _as_hook_entry(
    hook_entries: cabc.MutableSequence[object], hook: dict[str, typ.Any]
) -> object:
    """Convert *hook* to a tomlkit table when the container is tomlkit-backed.

    Assigning a plain mapping into a tomlkit array renders it as an inline
    table; wrapping it in a real table keeps the array-of-tables layout.

    Returns
    -------
    object
        The hook entry in a representation compatible with the active TOML
        document engine.
    """
    if _is_tomlkit_container(hook_entries):
        import tomlkit

        entry = tomlkit.table()
        for key, value in hook.items():
            entry[key] = value
        return entry
    return hook


def ensure_hook_entries(
    path: str,
    hooks_root: cabc.MutableMapping[str, typ.Any],
) -> cabc.MutableSequence[object]:
    """Return the mutable hook entry list, creating it as an array-of-tables.

    Returns
    -------
    cabc.MutableSequence[object]
        The mutable hook-entry sequence, created when it is absent.

    Raises
    ------
    TypeError
        If the TOML value has the wrong container type.
    """
    if "hooks" not in hooks_root:
        hooks_root["hooks"] = _new_hook_entry_list(hooks_root)
    hook_entries = hooks_root["hooks"]
    if not isinstance(hook_entries, cabc.MutableSequence):
        msg = f"Expected 'hooks.hooks' to be a list path={path!r}"
        raise TypeError(msg)
    return hook_entries
