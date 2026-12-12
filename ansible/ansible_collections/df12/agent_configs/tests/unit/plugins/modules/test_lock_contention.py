"""Prove the lock-wrapped module utilities read their document after locking.

Each test holds the sibling lock, changes the configuration file while the
worker waits, and asserts the worker observed the change. Reading before
locking loses the concurrent write and fails these tests.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import functools
import json
import tomllib
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_hook_groups,
    config_io,
    config_named_toml,
    hook_ops,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    codex_cli_hook,
    factory_droid_model,
    goose_custom_provider,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.lock_contention_support import (
    contend,
    observe_publication_lock,
)


def _json_hook_commands(path: Path, event: str) -> set[str]:
    """Return every command registered for one JSON hook event."""
    document = json.loads(path.read_text())
    return {
        hook["command"] for group in document["hooks"][event] for hook in group["hooks"]
    }


def test_named_json_entry_keeps_a_concurrent_write(tmp_path: Path) -> None:
    """A named JSON entry update must not lose a write made while it waited."""
    path = tmp_path / "settings.json"
    path.write_text("{}\n")

    def update() -> tuple[bool, common.ConfigurationMapping]:
        """Add the worker's entry through the locked transaction."""
        return common.manage_named_json_entry(
            FakeModule(),
            str(path),
            root_key="mcpServers",
            name="repo",
            desired={"command": "worker"},
            state="present",
        )

    def concurrent_write() -> None:
        """Commit a peer entry while the worker waits for the lock."""
        path.write_text(json.dumps({"mcpServers": {"peer": {"command": "peer"}}}))

    changed, data = contend(path, update, while_held=concurrent_write)

    assert changed is True, "the worker should report its own entry as a change"
    assert data == {
        "mcpServers": {"peer": {"command": "peer"}, "repo": {"command": "worker"}}
    }, "the worker should merge its entry into the document it read after locking"
    assert json.loads(path.read_text()) == data, "the merged document should persist"


def test_named_toml_entry_keeps_a_concurrent_write(tmp_path: Path) -> None:
    """A named TOML entry update must not lose a write made while it waited."""
    path = tmp_path / "config.toml"
    path.write_text("")

    def update() -> tuple[bool, common.TomlMapping]:
        """Add the worker's table through the locked transaction."""
        return config_named_toml.manage_named_toml_entry(
            FakeModule(),
            str(path),
            "mcp_servers",
            name="repo",
            desired={"command": "worker"},
            state="present",
        )

    def concurrent_write() -> None:
        """Commit a peer table while the worker waits for the lock."""
        path.write_text('[mcp_servers.peer]\ncommand = "peer"\n')

    changed, _data = contend(path, update, while_held=concurrent_write)

    document = tomllib.loads(path.read_text())
    assert changed is True, "the worker should report its own table as a change"
    assert document["mcp_servers"]["repo"]["command"] == "worker", (
        "the worker should add its table after locking"
    )
    assert document["mcp_servers"]["peer"]["command"] == "peer", (
        "the worker should preserve the table written while it waited"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class _LockedPublicationCase:
    """One locked transaction and the document its publication rewrites."""

    filename: str
    document: str
    manage: cabc.Callable[[FakeModule, str], object]
    module_params: dict[str, object] = dataclasses.field(default_factory=dict)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _LockedPublicationCase(
                filename="settings.json",
                document="{}\n",
                manage=functools.partial(
                    common.manage_named_json_entry,
                    root_key="mcpServers",
                    name="repo",
                    desired={"command": "worker"},
                    state="present",
                ),
            ),
            id="named-json",
        ),
        pytest.param(
            _LockedPublicationCase(
                filename="config.toml",
                document="",
                manage=functools.partial(
                    config_named_toml.manage_named_toml_entry,
                    root_key="mcp_servers",
                    name="repo",
                    desired={"command": "worker"},
                    state="present",
                ),
            ),
            id="named-toml",
        ),
        pytest.param(
            _LockedPublicationCase(
                filename="hooks.json",
                document="{}\n",
                manage=functools.partial(
                    config_hook_groups.manage_hook_json,
                    event="PreToolUse",
                    matcher="",
                    desired_hook={"type": "command", "command": "worker"},
                    state="present",
                    identity_keys=("type", "command"),
                ),
            ),
            id="hook-json",
        ),
        pytest.param(
            _LockedPublicationCase(
                filename="hooks.toml",
                document="",
                manage=functools.partial(
                    hook_ops.manage_hook_toml,
                    desired_hook={"event": "Stop", "command": "worker"},
                    state="present",
                ),
            ),
            id="hook-toml",
        ),
        pytest.param(
            _LockedPublicationCase(
                filename="settings.json",
                document="{}\n",
                manage=functools.partial(
                    factory_droid_model.manage_custom_model,
                    model="worker",
                    desired={"model": "worker"},
                    state="present",
                ),
            ),
            id="factory-droid-model",
        ),
        pytest.param(
            _LockedPublicationCase(
                filename="provider.json",
                document=json.dumps({"command": "old"}),
                manage=functools.partial(
                    goose_custom_provider.manage_custom_provider,
                    desired={"command": "new"},
                    state="present",
                ),
                module_params={"name": "goose"},
            ),
            id="goose-custom-provider",
        ),
        pytest.param(
            _LockedPublicationCase(
                filename="config.toml",
                document="",
                manage=codex_cli_hook.ensure_feature_flag,
            ),
            id="codex-cli-hook",
        ),
    ],
)
def test_locked_transaction_holds_the_lock_through_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _LockedPublicationCase,
) -> None:
    """The lock must still be held when the changed document is published."""
    path = tmp_path / case.filename
    path.write_text(case.document)
    lock_path = path.with_name(f"{path.name}.lock")
    lock_states: list[bool] = []

    monkeypatch.setattr(
        config_io,
        "atomic_write_text",
        observe_publication_lock(lock_path, lock_states, config_io.atomic_write_text),
    )

    case.manage(FakeModule(params=case.module_params), str(path))

    assert lock_states == [True], (
        "the transaction must hold the sibling lock while it publishes"
    )


def test_hook_json_keeps_a_concurrent_hook(tmp_path: Path) -> None:
    """A JSON hook update must not lose a hook added while it waited."""
    path = tmp_path / "hooks.json"
    config_hook_groups.manage_hook_json(
        FakeModule(),
        str(path),
        event="PreToolUse",
        matcher="",
        desired_hook={"type": "command", "command": "peer"},
        state="present",
        identity_keys=("type", "command"),
    )

    def update() -> tuple[bool, common.ConfigurationMapping]:
        """Add the worker's hook through the locked transaction."""
        return config_hook_groups.manage_hook_json(
            FakeModule(),
            str(path),
            event="PreToolUse",
            matcher="",
            desired_hook={"type": "command", "command": "worker"},
            state="present",
            identity_keys=("type", "command"),
        )

    def concurrent_write() -> None:
        """Append a peer hook while the worker waits for the lock."""
        document = json.loads(path.read_text())
        document["hooks"]["PreToolUse"].append({
            "matcher": "",
            "hooks": [{"type": "command", "command": "late"}],
        })
        path.write_text(json.dumps(document))

    changed, _data = contend(path, update, while_held=concurrent_write)

    assert changed is True, "the worker should report its own hook as a change"
    assert _json_hook_commands(path, "PreToolUse") == {"peer", "late", "worker"}, (
        "the worker should keep every hook present after it acquired the lock"
    )


def test_hook_toml_keeps_a_concurrent_hook(tmp_path: Path) -> None:
    """A TOML hook update must not lose a hook added while it waited."""
    path = tmp_path / "config.toml"
    hook_ops.manage_hook_toml(
        FakeModule(params={}),
        str(path),
        {"event": "Stop", "command": "peer"},
        "present",
    )

    def update() -> tuple[bool, dict[str, typ.Any], bool]:
        """Add the worker's hook through the locked transaction."""
        return hook_ops.manage_hook_toml(
            FakeModule(params={}),
            str(path),
            {"event": "Stop", "command": "worker"},
            "present",
        )

    def concurrent_write() -> None:
        """Append a peer hook while the worker waits for the lock."""
        path.write_text(
            path.read_text() + '\n[[hooks.hooks]]\nevent = "Stop"\ncommand = "late"\n'
        )

    changed, _data, _existed = contend(path, update, while_held=concurrent_write)

    document = tomllib.loads(path.read_text())
    commands = {hook["command"] for hook in document["hooks"]["hooks"]}
    assert changed is True, "the worker should report its own hook as a change"
    assert commands == {"peer", "late", "worker"}, (
        "the worker should keep every hook present after it acquired the lock"
    )


def test_codex_feature_flag_keeps_a_concurrent_feature(tmp_path: Path) -> None:
    """Enabling the hooks flag must not drop a feature added while it waited."""
    path = tmp_path / "config.toml"
    path.write_text("")

    def update() -> bool:
        """Enable the hooks feature through the locked transaction."""
        return codex_cli_hook.ensure_feature_flag(FakeModule(), str(path))

    def concurrent_write() -> None:
        """Add a peer feature while the worker waits for the lock."""
        path.write_text("[features]\npeer = true\n")

    changed = contend(path, update, while_held=concurrent_write)

    features = tomllib.loads(path.read_text())["features"]
    assert changed is True, "the worker should report the flag as a change"
    assert features["hooks"] is True, "the worker should enable the hooks flag"
    assert features["peer"] is True, (
        "the worker should preserve the feature written while it waited"
    )


def test_custom_model_keeps_a_concurrent_model(tmp_path: Path) -> None:
    """A custom-model update must not lose a model added while it waited."""
    path = tmp_path / "settings.json"
    factory_droid_model.manage_custom_model(
        FakeModule(),
        str(path),
        model="peer",
        desired={"model": "peer"},
        state="present",
    )

    def update() -> tuple[bool, common.ConfigurationMapping, object]:
        """Add the worker's model through the locked transaction."""
        return factory_droid_model.manage_custom_model(
            FakeModule(),
            str(path),
            model="worker",
            desired={"model": "worker"},
            state="present",
        )

    def concurrent_write() -> None:
        """Append a peer model while the worker waits for the lock."""
        document = json.loads(path.read_text())
        document["customModels"].append({"model": "late"})
        path.write_text(json.dumps(document))

    changed, _data, _effective = contend(path, update, while_held=concurrent_write)

    models = {entry["model"] for entry in json.loads(path.read_text())["customModels"]}
    assert changed is True, "the worker should report its own model as a change"
    assert models == {"peer", "late", "worker"}, (
        "the worker should keep every model present after it acquired the lock"
    )


def test_custom_provider_observes_a_concurrent_replacement(tmp_path: Path) -> None:
    """A provider replacement must compare against the document it read last."""
    path = tmp_path / "provider.json"
    path.write_text(json.dumps({"command": "old"}))
    desired = {"command": "new"}

    def update() -> tuple[bool, dict[str, typ.Any] | None]:
        """Replace the provider document through the locked transaction."""
        return goose_custom_provider.manage_custom_provider(
            FakeModule(params={"name": "goose"}),
            str(path),
            desired,
            "present",
        )

    def concurrent_write() -> None:
        """Commit the same document while the worker waits for the lock."""
        path.write_text(json.dumps(desired))

    changed, effective = contend(path, update, while_held=concurrent_write)

    assert changed is False, (
        "the worker should see the already-current document it read after locking"
    )
    assert effective == desired, "the worker should report the effective document"
    assert json.loads(path.read_text()) == desired, "the document should stay current"
