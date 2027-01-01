"""Tests for the shared TOML rendering, loading, and writing helpers.

Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_toml_helpers.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import tomlkit
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
    ModuleFailureError,
    RecordingModule,
    assert_equal,
)


def test_dump_toml_handles_nested_tables_and_arrays() -> None:
    """dump_toml should render nested tables and array tables."""
    rendered = common.dump_toml({
        "features": {"hooks": True},
        "mcp_servers": {
            "repo-tools": {
                "command": "mcp-context-pack",
                "args": ["--stdio"],
                "env": {"LOG_LEVEL": "info"},
            }
        },
        "profiles": [
            {"name": "fast", "settings": {"timeout": 10}},
            {"name": "slow", "settings": {"timeout": 30}},
        ],
    })

    for expected in (
        "[features]\nhooks = true",
        "[mcp_servers.repo-tools]",
        'command = "mcp-context-pack"',
        'args = ["--stdio"]',
        "[mcp_servers.repo-tools.env]",
        'LOG_LEVEL = "info"',
        "[[profiles]]",
        "[profiles.settings]",
    ):
        assert expected in rendered, f"common.dump_toml missing {expected!r}"


@pytest.mark.parametrize(
    "value",
    [float("nan"), float("inf"), float("-inf")],
)
def test_dump_toml_rejects_nan_and_infinity(value: float) -> None:
    """dump_toml should reject floating values unsupported by TOML."""
    with pytest.raises(TypeError, match="TOML does not support NaN or infinity"):
        common.dump_toml({"field": value})


def test_dump_toml_rejects_unsupported_values() -> None:
    """dump_toml should reject unsupported scalar values."""
    with pytest.raises(TypeError, match="Unsupported TOML scalar type"):
        common.dump_toml({"bad": object()})


def test_load_toml_file_absent_returns_empty_document(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """An absent file yields an empty document and no legacy-block flag."""
    document, removed = common.load_toml_file(
        fake_module, str(tmp_path / "missing.toml")
    )

    assert not dict(document), "absent file should produce an empty document"
    assert removed is False, "absent file cannot have stripped a legacy block"


def test_load_toml_file_strips_legacy_block_and_returns_tuple(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """load_toml_file returns a (document, removed_legacy_block) tuple."""
    config_path = tmp_path / ".codex" / "config.toml"
    config_path.parent.mkdir()
    config_path.write_text(
        "# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
        "[env]\n"
        'RUSTC_WRAPPER = "sccache"\n'
        "# END ANSIBLE MANAGED BLOCK - sccache env\n"
        "[other]\nkeep = true\n",
        encoding="utf-8",
    )

    document, removed = common.load_toml_file(fake_module, str(config_path))

    assert removed is True, "the legacy sccache block must be reported as stripped"
    assert "other" in document, "unrelated tables must remain after stripping"
    assert "env" not in document, "the legacy managed block must be removed"


def test_load_toml_file_parse_error_fails_module(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """Malformed TOML fails the module with a parse error message."""
    config_path = tmp_path / "config.toml"
    config_path.write_text("not = = valid", encoding="utf-8")

    with pytest.raises(ModuleFailureError) as exc:
        common.load_toml_file(fake_module, str(config_path))
    assert "Failed to parse TOML file" in str(exc.value.args[0]["msg"]), (
        "expected str(exc.value.args[0]['msg']) to contain 'Failed to parse TOML file'"
    )


def test_load_toml_file_read_error_fails_module(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """An unreadable path (a directory) surfaces an I/O failure."""
    directory = tmp_path / "config.toml"
    directory.mkdir()

    with pytest.raises(ModuleFailureError):
        common.load_toml_file(fake_module, str(directory))


def test_check_mode_tomlkit_adapter_behaviour() -> None:
    """The check-mode adapter parses with the stdlib and dumps deterministically."""
    adapter = common._CheckModeTomlkit
    assert adapter.document() == {}, "an absent document should be empty"
    parsed = adapter.parse("[a]\nx = 1\n")
    assert parsed == {"a": {"x": 1}}, "parse should use the standard library"
    assert adapter.dumps({"a": {"x": 1}}) == common.dump_toml({"a": {"x": 1}}), (
        "check-mode dumps should match the deterministic writer"
    )


def test_import_tomlkit_returns_real_engine(fake_module: FakeModule) -> None:
    """When tomlkit is installed the real engine and parse error are returned."""
    engine, parse_error = common.import_tomlkit(fake_module)
    assert engine is tomlkit, "the real tomlkit module should be returned"
    assert isinstance(engine.parse("x = 1"), tomlkit.TOMLDocument), (
        "expected isinstance(engine.parse('x = 1'), tomlkit.TOMLDocument) to be true"
    )
    assert issubclass(parse_error, Exception), "a parse error type is expected"


def test_import_tomlkit_check_mode_fallback_without_tomlkit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Check mode falls back to the read-only adapter when tomlkit is absent."""
    monkeypatch.setitem(sys.modules, "tomlkit", None)
    engine, _parse_error = common.import_tomlkit(FakeModule(check_mode=True))
    assert engine is common._CheckModeTomlkit, "expected the check-mode adapter"


def test_import_tomlkit_logs_and_fails_without_tomlkit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Outside check mode a missing tomlkit logs the failure then fails the module."""
    monkeypatch.setitem(sys.modules, "tomlkit", None)
    module = RecordingModule(check_mode=False)

    with pytest.raises(ModuleFailureError) as exc:
        common.import_tomlkit(module)
    assert "tomlkit" in str(exc.value.args[0]["msg"]), "failure should name tomlkit"
    assert any("import_tomlkit_failed" in line for line in module.logs), (
        "the failure must be logged before fail_json, matching fail_with_io_error"
    )


def test_render_toml_dispatches_on_value_type() -> None:
    """Tomlkit documents render preservingly; plain mappings use dump_toml."""
    document = tomlkit.parse("# banner\n[a]\nx = 1\n")
    assert "# banner" in common._render_toml(document), (
        "a tomlkit document must be rendered through tomlkit to keep comments"
    )
    assert common._render_toml({"a": {"x": 1}}) == common.dump_toml({"a": {"x": 1}}), (
        "a plain mapping must be rendered with the deterministic writer"
    )


def test_unwrap_toml_returns_plain_json_serializable_data() -> None:
    """unwrap_toml converts tomlkit documents to plain JSON-serializable data."""
    document = tomlkit.parse('[a]\nx = 1\nitems = ["one", "two"]\n')
    unwrapped = common.unwrap_toml(document)
    # An exact-type check is required: tomlkit tables subclass dict, so
    # isinstance would not prove the value was unwrapped to a plain dict.
    assert type(unwrapped) is dict, "unwrap should yield a plain dict"  # pylint: disable=unidiomatic-typecheck
    assert json.loads(json.dumps(unwrapped)) == {
        "a": {"x": 1, "items": ["one", "two"]}
    }, "expected json.loads(json.dumps(unwrapped)) to match expected output"
    plain = {"already": "plain"}
    assert common.unwrap_toml(plain) is plain, "a plain mapping is returned unchanged"


def test_write_toml_if_changed_no_op_when_content_unchanged(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """An identical rewrite is a no-op that leaves the file untouched."""
    config_path = tmp_path / "config.toml"
    mapping = {"env": {"EDITOR": "vim"}}
    config_path.write_text(common.dump_toml(mapping), encoding="utf-8")
    original = config_path.read_text(encoding="utf-8")

    changed = common.write_toml_if_changed(fake_module, str(config_path), mapping)

    assert_equal(changed, False, "rewriting identical content should report no change")
    assert_equal(
        config_path.read_text(encoding="utf-8"),
        original,
        "an unchanged write must leave the file byte-for-byte identical",
    )


def test_write_toml_if_changed_writes_and_reports_changed(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """Writing to an absent file creates it and reports the change."""
    config_path = tmp_path / "config.toml"

    changed = common.write_toml_if_changed(
        fake_module, str(config_path), {"key": "value"}
    )

    assert_equal(changed, True, "writing a new file should report a change")
    assert config_path.is_file(), "the target file must be created"
    assert_equal(
        config_path.read_text(encoding="utf-8"),
        common.dump_toml({"key": "value"}),
        "the written content should match the deterministic rendering",
    )


def test_write_toml_if_changed_preserves_tomlkit_formatting(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """A tomlkit document is written back with its comments preserved."""
    config_path = tmp_path / "config.toml"
    document = tomlkit.parse('# banner comment\n[env]\nEDITOR = "vim"\n')

    changed = common.write_toml_if_changed(fake_module, str(config_path), document)

    rendered = config_path.read_text(encoding="utf-8")
    assert_equal(changed, True, "writing a new file should report a change")
    assert "# banner comment" in rendered, (
        "a tomlkit document must keep operator comments when written"
    )


def test_write_toml_if_changed_plain_mapping_uses_deterministic_renderer(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """A plain mapping is rendered by the deterministic dump_toml writer."""
    config_path = tmp_path / "config.toml"
    plain = {"features": {"hooks": True}, "name": "demo"}

    common.write_toml_if_changed(fake_module, str(config_path), plain)

    assert_equal(
        config_path.read_text(encoding="utf-8"),
        common.dump_toml(plain),
        "a plain mapping must serialize exactly as dump_toml renders it",
    )


def test_write_toml_if_changed_check_mode_reports_change_without_writing(
    tmp_path: Path,
) -> None:
    """Check mode reports the pending change without creating the file."""
    config_path = tmp_path / "config.toml"
    module = FakeModule(check_mode=True)

    changed = common.write_toml_if_changed(module, str(config_path), {"key": "value"})

    assert_equal(changed, True, "check mode must still report the pending change")
    assert not config_path.exists(), "check mode must not create the file"
