"""Prove the lock-wrapped structured-file modules read after locking.

Each test holds the sibling lock from the test thread, changes the
configuration file while the worker waits, and then asserts that the module
observed the change. An implementation that reads before acquiring the lock
loses the concurrent write and fails these tests.
"""

from __future__ import annotations

import dataclasses
import json
import tomllib
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_io,
    file_mode,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    codex_cli_subagent,
    json_file,
    toml_file,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.lock_contention_support import (
    contend,
    observe_publication_lock,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    _ModuleEntryPoint,
    assert_module_fails,
    run_module,
)


@dataclasses.dataclass(frozen=True, slots=True)
class _PublicationCase:
    """One structured-file module and the document its publication rewrites."""

    module: _ModuleEntryPoint
    filename: str
    document: str
    key: str


@dataclasses.dataclass(frozen=True, slots=True)
class _KeyContentionCase:
    """One structured-file module and the root table it writes a key under."""

    module: _ModuleEntryPoint
    filename: str
    seed: str
    late: str


def _parse_document(filename: str, text: str) -> dict[str, object]:
    """Parse a JSON or TOML document according to its suffix."""
    return json.loads(text) if filename.endswith(".json") else tomllib.loads(text)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _KeyContentionCase(
                module=json_file,
                filename="settings.json",
                seed=json.dumps({"a": {"SEED": "kept"}}),
                late=json.dumps({"a": {"SEED": "kept", "LATE": "kept"}}),
            ),
            id="json",
        ),
        pytest.param(
            _KeyContentionCase(
                module=toml_file,
                filename="config.toml",
                seed='[a]\nSEED = "kept"\n',
                late='[a]\nSEED = "kept"\nLATE = "kept"\n',
            ),
            id="toml",
        ),
    ],
)
def test_structured_module_keeps_a_concurrent_key(
    tmp_path: Path,
    case: _KeyContentionCase,
) -> None:
    """A structured-file module must not lose a key written while it waited."""
    path = tmp_path / case.filename
    path.write_text(case.seed)

    def update() -> dict[str, object]:
        """Write the worker's key through the module entry point."""
        return run_module(
            case.module,
            {"path": str(path), "key": "a.WORKER", "value": "written"},
        )

    def concurrent_write() -> None:
        """Add a peer key while the worker waits for the lock."""
        path.write_text(case.late)

    result = contend(path, update, while_held=concurrent_write)

    assert result["changed"] is True, "the module should report its key as a change"
    assert _parse_document(case.filename, path.read_text())["a"] == {
        "SEED": "kept",
        "LATE": "kept",
        "WORKER": "written",
    }, "the module should merge its key into the document it read after locking"


def test_codex_cli_subagent_keeps_a_concurrent_registry_entry(tmp_path: Path) -> None:
    """A subagent registration must not drop a registry entry written while it waited."""
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[agents.peer]\ndescription = "Peer"\nconfig_file = "agents/peer.toml"\n'
    )
    path = tmp_path / "agents" / "reviewer.toml"
    args = {
        "name": "Reviewer",
        "path": str(path),
        "config_path": str(config_path),
        "description": "Review changes.",
        "developer_instructions": "Inspect the diff.",
    }

    def update() -> dict[str, object]:
        """Register the worker subagent through the locked transaction."""
        return run_module(codex_cli_subagent, args)

    def concurrent_write() -> None:
        """Register a peer subagent while the worker waits for the lock."""
        config_path.write_text(
            config_path.read_text()
            + '\n[agents.late]\ndescription = "Late"\n'
            + 'config_file = "agents/late.toml"\n'
        )

    result = contend(config_path, update, while_held=concurrent_write)

    assert result["changed"] is True, "the module should report its entry as a change"
    registry = tomllib.loads(config_path.read_text())["agents"]
    assert set(registry) == {"peer", "late", "reviewer"}, (
        "the module should keep every registry entry present after it acquired the lock"
    )


def test_codex_cli_subagent_holds_the_registry_lock_through_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The paired transaction must hold the registry lock while publishing it."""
    config_path = tmp_path / "config.toml"
    subagent_path = tmp_path / "agents" / "reviewer.toml"
    subagent_path.parent.mkdir()
    subagent_path.write_text('name = "Reviewer"\n')
    lock_path = config_path.with_name("config.toml.lock")
    lock_states: list[bool] = []
    real_write = config_io.atomic_write_text
    probe_registry = observe_publication_lock(lock_path, lock_states, real_write)

    def publish(target: str, content: str) -> None:
        """Probe only the registry write; the subagent file is not the lock's."""
        if Path(target) == config_path:
            probe_registry(target, content)
        else:
            real_write(target, content)

    monkeypatch.setattr(config_io, "atomic_write_text", publish)

    run_module(
        codex_cli_subagent,
        {
            "name": "Reviewer",
            "path": str(subagent_path),
            "config_path": str(config_path),
            "description": "Review changes.",
            "developer_instructions": "Inspect the diff.",
        },
    )

    assert lock_states == [True], (
        "the paired transaction must hold the registry lock while it publishes"
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            _PublicationCase(
                module=json_file,
                filename="settings.json",
                document=json.dumps({"env": {"SEED": "kept"}}),
                key="env.WORKER",
            ),
            id="json",
        ),
        pytest.param(
            _PublicationCase(
                module=toml_file,
                filename="config.toml",
                document='[env]\nSEED = "kept"\n',
                key="env.WORKER",
            ),
            id="toml",
        ),
    ],
)
def test_structured_module_holds_the_lock_through_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: _PublicationCase,
) -> None:
    """The lock must still be held when the changed document is published."""
    path = tmp_path / case.filename
    path.write_text(case.document)
    lock_path = path.with_name(f"{path.name}.lock")
    lock_states: list[bool] = []

    monkeypatch.setattr(
        file_mode,
        "atomic_write_text",
        observe_publication_lock(lock_path, lock_states, file_mode.atomic_write_text),
    )

    run_module(case.module, {"path": str(path), "key": case.key, "value": "written"})

    assert lock_states == [True], (
        "the transaction must hold the sibling lock while it publishes"
    )


def test_json_file_check_mode_creates_no_lock_state(tmp_path: Path) -> None:
    """Check mode must not create a sibling lock for an existing document."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"a": "kept"}))

    result = run_module(
        json_file,
        {
            "path": str(path),
            "key": "a",
            "value": "changed",
            "_ansible_check_mode": True,
        },
    )

    assert result["changed"] is True, "check mode should still report the change"
    assert not path.with_name("settings.json.lock").exists(), (
        "check mode must not create lock-file state"
    )


def test_json_file_reports_lock_failure_through_the_module(tmp_path: Path) -> None:
    """A lock that cannot be opened fails the module with its I/O error."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"a": "kept"}))
    path.with_name("settings.json.lock").mkdir()

    assert_module_fails(
        json_file,
        {"path": str(path), "key": "a", "value": "changed"},
        "file_lock failed",
    )
