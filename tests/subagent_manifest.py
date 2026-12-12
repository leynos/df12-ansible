"""Shared access to the subagent manifest fixture for snapshot tests.

The snapshot suites render a subagent definition through the Codex and
Claude modules and pin the result. The canonical manifest now lives in
the public agent-helper-scripts repository (``agents/subagents.yml``),
where its content contracts are tested; the fixture copy under
``tests/fixtures/`` supplies realistic ``description`` and
``instructions`` bodies without duplicating them inline in each test
module.
"""

from __future__ import annotations

import yaml
from conftest import AGENT_TOOLS_SUBAGENT_MANIFEST


def _load_manifest_entries() -> list[object]:
    """Load and validate the manifest's raw subagent entries.

    Returns
    -------
    list[object]
        Raw entries from the manifest's ``agent_tools_subagents`` list.

    Raises
    ------
    TypeError
        If the manifest root is not a mapping or its entries are not a list.
    """
    data = yaml.safe_load(AGENT_TOOLS_SUBAGENT_MANIFEST.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        msg = "manifest must be a mapping"
        raise TypeError(msg)
    raw_entries = data.get("agent_tools_subagents")
    if not isinstance(raw_entries, list):
        msg = "'agent_tools_subagents' must be a list"
        raise TypeError(msg)
    return raw_entries


def _validated_entry(raw_entry: object) -> dict[str, object]:
    """Validate a raw manifest entry as a mapping.

    Returns
    -------
    dict[str, object]
        The validated manifest entry mapping.

    Raises
    ------
    TypeError
        If ``raw_entry`` is not a mapping.
    """
    if not isinstance(raw_entry, dict):
        msg = (
            "each 'agent_tools_subagents' entry must be a mapping, got "
            f"{type(raw_entry).__name__}"
        )
        raise TypeError(msg)
    return raw_entry


def load_subagent_entry(name: str) -> dict[str, object]:
    """Return the manifest entry whose ``name`` matches the supplied value.

    Returns
    -------
    dict[str, object]
        Validated manifest entry whose ``name`` matches ``name``.

    Raises
    ------
    OSError
        If the manifest file cannot be read (propagated from
        :func:`_load_manifest_entries`).
    yaml.YAMLError
        If the manifest file does not contain valid YAML (propagated from
        :func:`_load_manifest_entries`).
    TypeError
        If the manifest root is not a mapping, its ``agent_tools_subagents``
        value is missing or not a list, or any entry in that list is not a
        mapping.
    LookupError
        If no entry in the manifest has a ``name`` field equal to ``name``.
    """
    for raw_entry in _load_manifest_entries():
        entry = _validated_entry(raw_entry)
        if entry.get("name") == name:
            return entry
    msg = f"no subagent entry named {name!r}"
    raise LookupError(msg)


def load_provider(name: str, provider: str) -> dict[str, object]:
    """Return the named subagent's provider sub-mapping from the manifest.

    Returns
    -------
    dict[str, object]
        Named provider mapping from the validated subagent entry.

    Raises
    ------
    OSError
        If the manifest file cannot be read (propagated from
        :func:`load_subagent_entry`).
    yaml.YAMLError
        If the manifest file does not contain valid YAML (propagated from
        :func:`load_subagent_entry`).
    TypeError
        If the entry has no ``providers`` mapping or the named provider
        value is not a mapping. Also propagates the ``TypeError`` raised by
        :func:`load_subagent_entry` for a malformed manifest root.
    LookupError
        If the entry has no ``provider`` block. Also propagates the
        no-such-entry ``LookupError`` from :func:`load_subagent_entry`.
    """
    entry = load_subagent_entry(name)
    raw_providers = entry.get("providers")
    if not isinstance(raw_providers, dict):
        msg = f"subagent {name!r} must carry a 'providers' mapping"
        raise TypeError(msg)
    providers = raw_providers
    if provider not in providers:
        msg = f"subagent {name!r} has no {provider!r} provider block"
        raise LookupError(msg)
    provider_block = providers[provider]
    if not isinstance(provider_block, dict):
        msg = f"subagent {name!r} {provider!r} provider block must be a mapping"
        raise TypeError(msg)
    return provider_block
