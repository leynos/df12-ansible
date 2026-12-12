"""TOML key traversal and dependency-free check-mode document adapter.

These helpers belong to ``toml_file`` and preserve its escaped-key and missing
parent contracts. Shared agent TOML configuration APIs remain in ``config_toml_read``.
"""

from __future__ import annotations

import tomllib
import typing as typ

from .key_paths import split_key_path as split_key_path

if typ.TYPE_CHECKING:
    import types

    from ansible.module_utils.basic import AnsibleModule


class CheckModeToml:
    """Minimal TOML adapter for dry runs before target dependencies exist."""

    @staticmethod
    def document() -> dict:
        """Return an empty TOML-like document.

        Returns
        -------
        dict
            An empty TOML-like mapping.
        """
        return {}

    @staticmethod
    def table() -> dict:
        """Return an empty TOML-like table.

        Returns
        -------
        dict
            An empty TOML-like table.
        """
        return {}

    @staticmethod
    def parse(content: str) -> dict:
        """Parse TOML with the standard library for check-mode decisions.

        Returns
        -------
        dict
            The TOML mapping parsed from the supplied text.
        """
        return tomllib.loads(content)


class _ParentOptions(typ.TypedDict):
    """Optional table-creation policy for a key-path traversal."""

    create_missing: typ.NotRequired[bool]


class ParentTraversalOptions(_ParentOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    parts : list[str]
        Selected resource content or identity, alongside the inherited options.
    """

    parts: list[str]


def get_parent(
    module: AnsibleModule,
    tomlkit: types.ModuleType | type[CheckModeToml],
    document: dict,
    **options: typ.Unpack[ParentTraversalOptions],
) -> dict | None:
    """Return the parent TOML table for a key path.

    Parameters
    ----------
    module : AnsibleModule
        Module used to report non-table intermediate values.
    tomlkit : module or type[CheckModeToml]
        TOML engine used to create intermediate tables.
    document : dict
        Parsed TOML mapping.
    parts : list[str]
        Path components; the final component is the leaf and is not traversed.
    create_missing : bool
        Optional options flag, defaulting to true. When false, return None if an
        intermediate table is absent.

    Returns
    -------
    dict | None
        The parent table, or None when create_missing is false and an intermediate
        table is absent.
    """
    parts = options["parts"]
    create_missing = options.get("create_missing", True)
    parent = document
    for part in parts[:-1]:
        child = parent.get(part)
        if child is None:
            if not create_missing:
                return None
            child = tomlkit.table()
            parent[part] = child
        if not hasattr(child, "get") or not hasattr(child, "__setitem__"):
            module.fail_json(msg=f"Expected '{part}' to be a TOML table")
        parent = child
    return parent
