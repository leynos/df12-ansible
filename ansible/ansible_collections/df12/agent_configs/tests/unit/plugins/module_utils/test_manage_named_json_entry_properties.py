"""Property tests for named JSON entry management invariants.

Purpose
-------
Exercise idempotency and structural preservation for the dictionary-keyed JSON
entry management utility across generated server names and configurations.

Utility
-------
These properties cover varied stdio and HTTP server entries that fixed
examples may miss while keeping the tests focused on the utility's data
contract.

Invocation
----------
Run this module with pytest from the repository root, for example:
``pytest ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_manage_named_json_entry_properties.py``.
"""

from __future__ import annotations

import json
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils.agent_config_common import (
    manage_named_json_entry,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils.config_types import (
        ConfigModule,
        ConfigurationMapping,
    )
    from hypothesis.strategies import SearchStrategy

SAFE_TEXT: SearchStrategy[str] = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"),
        whitelist_characters="-_",
    ),
    min_size=1,
    max_size=20,
)
SERVER_NAME_STRATEGY: SearchStrategy[str] = SAFE_TEXT.filter(bool)
STRING_VALUE_STRATEGY: SearchStrategy[str] = SAFE_TEXT
STDIO_CONFIG_STRATEGY: SearchStrategy[ConfigurationMapping] = st.fixed_dictionaries({
    "command": SAFE_TEXT.map(lambda value: f"/usr/bin/{value}"),
    "args": st.lists(STRING_VALUE_STRATEGY, max_size=4),
    "env": st.dictionaries(SERVER_NAME_STRATEGY, STRING_VALUE_STRATEGY, max_size=4),
})
HTTP_CONFIG_STRATEGY: SearchStrategy[ConfigurationMapping] = st.fixed_dictionaries({
    "url": SAFE_TEXT.map(lambda value: f"https://{value}.example.test/mcp"),
    "headers": st.dictionaries(SERVER_NAME_STRATEGY, STRING_VALUE_STRATEGY, max_size=4),
})
SERVER_CONFIG_STRATEGY: SearchStrategy[ConfigurationMapping] = st.one_of(
    STDIO_CONFIG_STRATEGY, HTTP_CONFIG_STRATEGY
)


def _write_named_entries(
    module: ConfigModule, path: Path, servers: dict[str, ConfigurationMapping]
) -> None:
    """Write generated named server configurations."""
    for name, config in servers.items():
        changed, _ = manage_named_json_entry(
            module,
            str(path),
            root_key="mcpServers",
            name=name,
            desired=config,
            state="present",
        )
        assert changed is True, "each generated named server must be inserted"


# These functional atomic-file-I/O properties are not latency benchmarks.
@given(SERVER_NAME_STRATEGY, SERVER_CONFIG_STRATEGY)
@settings(
    max_examples=50,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_manage_named_json_entry_is_idempotent(
    tmp_path: Path, name: str, desired: ConfigurationMapping
) -> None:
    """Verify applying the same named server twice is idempotent.

    Parameters
    ----------
    tmp_path : Path
        Pytest-provided temporary directory for the generated MCP file.
    name : str
        Hypothesis-generated key for the managed server entry.
    desired : ConfigurationMapping
        Hypothesis-generated server configuration to apply twice.

    Notes
    -----
    The second application must report no change and preserve the file bytes
    produced by the first application.
    """
    path = tmp_path / "mcp.json"
    path.unlink(missing_ok=True)
    module = typ.cast("ConfigModule", FakeModule(check_mode=False))

    changed, _ = manage_named_json_entry(
        module,
        str(path),
        root_key="mcpServers",
        name=name,
        desired=desired,
        state="present",
    )
    assert changed is True, "the initial named server insertion must change the file"
    initial_content = path.read_bytes()

    changed, _ = manage_named_json_entry(
        module,
        str(path),
        root_key="mcpServers",
        name=name,
        desired=desired,
        state="present",
    )

    assert changed is False, "an identical named server insertion must be idempotent"
    assert path.read_bytes() == initial_content, (
        "an idempotent named server insertion must preserve file content"
    )


@given(
    data=st.data(),
    servers=st.dictionaries(
        SERVER_NAME_STRATEGY, SERVER_CONFIG_STRATEGY, min_size=2, max_size=6
    ),
)
@settings(
    max_examples=50,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
def test_manage_named_json_entry_preserves_unrelated_entries(
    tmp_path: Path,
    data: st.DataObject,
    servers: dict[str, ConfigurationMapping],
) -> None:
    """Verify removing or inserting one server preserves unrelated entries.

    Parameters
    ----------
    tmp_path : Path
        Pytest-provided temporary directory for generated MCP files.
    data : st.DataObject
        Hypothesis data object used to select the server removed from the map.
    servers : dict[str, ConfigurationMapping]
        Hypothesis-generated named server configurations to preserve.

    Notes
    -----
    Both removal and insertion must retain every unrelated server
    configuration in the persisted mapping.
    """
    module = typ.cast("ConfigModule", FakeModule(check_mode=False))
    removed_name = data.draw(st.sampled_from(sorted(servers)))
    remaining_servers = {
        name: config for name, config in servers.items() if name != removed_name
    }

    removal_path = tmp_path / "remove-mcp.json"
    removal_path.unlink(missing_ok=True)
    _write_named_entries(module, removal_path, servers)

    changed, _ = manage_named_json_entry(
        module,
        str(removal_path),
        root_key="mcpServers",
        name=removed_name,
        desired=None,
        state="absent",
    )
    assert changed is True, "removing the selected named server must change the file"
    assert json.loads(removal_path.read_text())["mcpServers"] == remaining_servers, (
        "removing one named server must preserve all remaining server values"
    )

    insertion_path = tmp_path / "insert-mcp.json"
    insertion_path.unlink(missing_ok=True)
    _write_named_entries(module, insertion_path, servers)
    inserted_name = "inserted-server"
    while inserted_name in servers:
        inserted_name = f"{inserted_name}-extra"
    inserted_config: ConfigurationMapping = {
        "command": "/usr/bin/inserted",
        "args": [],
        "env": {},
    }

    changed, _ = manage_named_json_entry(
        module,
        str(insertion_path),
        root_key="mcpServers",
        name=inserted_name,
        desired=inserted_config,
        state="present",
    )
    assert changed is True, "inserting a new named server must change the file"
    persisted_servers = json.loads(insertion_path.read_text())["mcpServers"]
    assert persisted_servers == {**servers, inserted_name: inserted_config}, (
        "inserting one named server must preserve existing servers and persist the "
        "inserted configuration"
    )
