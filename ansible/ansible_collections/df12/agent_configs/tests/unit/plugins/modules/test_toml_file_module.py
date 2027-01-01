"""Test the TOML structured-file module."""

from __future__ import annotations

import tomllib
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_mode,
)
from ansible_collections.df12.agent_configs.plugins.modules import toml_file
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    AnsibleFailJsonError,
    assert_idempotent_then_absent,
    assert_module_fails,
    run_module,
)


def test_toml_file_updates_nested_value_idempotently_and_removes(
    tmp_path: Path,
) -> None:
    """Verify toml_file writes a nested value, reruns idempotently, and removes it."""
    path = tmp_path / "config.toml"
    path.write_text('[features]\nhooks = true\n\n[env]\nSCCACHE_DIR = "/old"\n')
    args = {
        "path": str(path),
        "key": "env.SCCACHE_DIR",
        "value": "/home/alice/.cache/sccache",
    }

    result = run_module(toml_file, args)

    assert result["changed"] is True, (
        f"expected result['changed'] to be True, got {result['changed']!r}"
    )
    rendered = path.read_text()
    # Keep focused preserved-field checks rather than snapshotting unrelated TOML.
    # See site issue 281.
    # pylint: disable-next=unknown-option-value;reason=DF12-only-rule-see-issue-281
    # pylint: disable-next=prefer-snapshot-substring;reason=See-issue-281
    assert "[features]" in rendered, (
        f"expected existing TOML tables to be preserved, got {rendered!r}"
    )
    assert "hooks = true" in rendered, (
        f"expected existing TOML values to be preserved, got {rendered!r}"
    )
    assert 'SCCACHE_DIR = "/home/alice/.cache/sccache"' in rendered, (
        f"expected TOML env value to be written, got {rendered!r}"
    )

    assert_idempotent_then_absent(
        toml_file,
        args,
        {"path": str(path), "key": "env.SCCACHE_DIR", "state": "absent"},
    )
    assert "SCCACHE_DIR" not in path.read_text(), (
        f"expected TOML env value to be removed, got {path.read_text()!r}"
    )


def test_toml_file_mode_idempotency(tmp_path: Path) -> None:
    """Applying the same mode twice must report changed=False on the second run."""
    for mode_str in ("0644", "1777", "4755"):
        target = str(tmp_path / f"cfg_{mode_str}.toml")
        args = {
            "path": target,
            "key": "x",
            "value": 1,
            "state": "present",
            "mode": mode_str,
        }

        first = run_module(toml_file, args)
        assert first["changed"] is True, (
            f"mode {mode_str}: expected changed=True on first run"
        )
        second = run_module(toml_file, args)
        assert second["changed"] is False, (
            f"mode {mode_str}: expected idempotent mode rerun to report "
            f"changed=False, got {second['changed']!r}"
        )


def test_toml_file_removes_legacy_sccache_block_before_writing(
    tmp_path: Path,
) -> None:
    """Verify toml_file repairs the obsolete sccache block that duplicated [env]."""
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir()
    path.write_text(
        '[env]\nPATH = "/usr/bin"\n\n'
        "# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
        "[env]\n"
        'SCCACHE_DIR = "/old/cache"\n'
        "# END ANSIBLE MANAGED BLOCK - sccache env\n"
    )

    result = run_module(
        toml_file,
        {
            "path": str(path),
            "key": "env.SCCACHE_DIR",
            "value": "/home/alice/.cache/sccache",
        },
    )

    rendered = path.read_text()
    parsed = tomllib.loads(rendered)
    assert result["changed"] is True, (
        f"expected legacy-block repair to report changed=True, got {result['changed']!r}"
    )
    assert "# BEGIN ANSIBLE MANAGED BLOCK - sccache env" not in rendered, (
        f"expected obsolete sccache block to be removed, got {rendered!r}"
    )
    assert rendered.count("[env]") == 1, (
        f"expected one repaired [env] table, got {rendered!r}"
    )
    assert parsed["env"]["PATH"] == "/usr/bin", (
        f"expected existing PATH to survive legacy repair, got {parsed['env']!r}"
    )
    assert parsed["env"]["SCCACHE_DIR"] == "/home/alice/.cache/sccache", (
        "expected repaired SCCACHE_DIR to use the requested value, "
        f"got {parsed['env']!r}"
    )


def test_toml_file_absent_with_missing_parent_reports_no_change(
    tmp_path: Path,
) -> None:
    """Verify state=absent does not create empty tables when the parent is absent."""
    path = tmp_path / "config.toml"
    path.write_text("[features]\nhooks = true\n")

    result = run_module(
        toml_file,
        {"path": str(path), "key": "env.SCCACHE_DIR", "state": "absent"},
    )

    assert result["changed"] is False, (
        f"expected changed=False when parent table is absent, got {result['changed']!r}"
    )
    rendered = path.read_text()
    parsed = tomllib.loads(rendered)
    assert "env" not in parsed, (
        f"expected no spurious [env] table in output, got {rendered!r}"
    )


def test_toml_file_absent_with_legacy_block_and_missing_key_reports_change(
    tmp_path: Path,
) -> None:
    """Verify state=absent with legacy block removal reports changed=True without empty tables."""
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir()
    path.write_text(
        "[features]\nhooks = true\n\n"
        "# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
        "[env]\n"
        'SCCACHE_DIR = "/old/cache"\n'
        "# END ANSIBLE MANAGED BLOCK - sccache env\n"
    )

    result = run_module(
        toml_file,
        {"path": str(path), "key": "env.NONEXISTENT_KEY", "state": "absent"},
    )

    assert result["changed"] is True, (
        f"expected changed=True when legacy block was removed, got {result['changed']!r}"
    )
    rendered = path.read_text()
    assert "# BEGIN ANSIBLE MANAGED BLOCK - sccache env" not in rendered, (
        f"expected legacy block to be stripped, got {rendered!r}"
    )
    parsed = tomllib.loads(rendered)
    assert "env" not in parsed, (
        f"expected no spurious empty [env] table, got {rendered!r}"
    )


def test_toml_file_check_mode_toml_legacy_block_reports_changed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the CheckModeToml path reports changed=True when a legacy block is present."""
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir()
    path.write_text(
        '[env]\nPATH = "/usr/bin"\n\n'
        "# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
        "[env]\n"
        'SCCACHE_DIR = "/old/cache"\n'
        "# END ANSIBLE MANAGED BLOCK - sccache env\n"
    )
    monkeypatch.setattr(
        toml_file,
        "import_tomlkit",
        lambda _module: (toml_file.CheckModeToml, tomllib.TOMLDecodeError),
    )

    contents_before = path.read_text()
    result = run_module(
        toml_file,
        {
            "_ansible_check_mode": True,
            "path": str(path),
            "key": "env.SCCACHE_DIR",
            "value": "/home/alice/.cache/sccache",
        },
    )

    assert result["changed"] is True, (
        "expected check mode to report the pending legacy-block repair, "
        f"got {result['changed']!r}"
    )
    assert path.read_text() == contents_before, "check mode must not write to disk"


def test_toml_file_check_mode_toml_absent_missing_key_reports_no_change(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the CheckModeToml path reports changed=False when state=absent and key is absent."""
    path = tmp_path / "config.toml"
    path.write_text("[features]\nhooks = true\n")
    monkeypatch.setattr(
        toml_file,
        "import_tomlkit",
        lambda _module: (toml_file.CheckModeToml, tomllib.TOMLDecodeError),
    )

    contents_before = path.read_text()
    result = run_module(
        toml_file,
        {
            "_ansible_check_mode": True,
            "path": str(path),
            "key": "env.SCCACHE_DIR",
            "state": "absent",
        },
    )

    assert result["changed"] is False, (
        "expected absent missing key in check mode to remain unchanged, "
        f"got {result['changed']!r}"
    )
    assert path.read_text() == contents_before, "check mode must not write to disk"


def test_toml_file_reports_write_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify toml_file surfaces an atomic-write failure through fail_json."""

    def fail_write(path: str, content: str) -> None:
        """Raise a write failure for TOML write error coverage."""
        message = "disk denied"
        raise OSError(message)

    monkeypatch.setattr(file_mode, "atomic_write_text", fail_write)
    assert_module_fails(
        toml_file,
        {
            "path": str(tmp_path / "config.toml"),
            "key": "env.SCCACHE_DIR",
            "value": "/home/alice/.cache/sccache",
        },
        "Failed to write TOML file",
    )


def test_toml_file_reports_parse_errors(tmp_path: Path) -> None:
    """Verify toml_file converts a TOML parse error into a fail_json message."""

    class DummyModule:
        """Minimal module object that raises captured Ansible failures."""

        def fail_json(self, **kwargs: object) -> typ.NoReturn:
            """Raise the captured parse failure payload."""
            raise AnsibleFailJsonError(kwargs)

    path = tmp_path / "config.toml"
    path.write_text("[env\n")
    tomlkit, parse_error = toml_file.import_tomlkit(DummyModule())

    with pytest.raises(AnsibleFailJsonError) as exc:
        toml_file.load_document(DummyModule(), tomlkit, parse_error, str(path))

    actual_message = exc.value.args[0]["msg"]
    assert "Failed to parse TOML file" in actual_message, (
        "expected TOML parse failure to retain its actionable error message, "
        f"got {actual_message!r}"
    )


def test_toml_file_does_not_mask_unexpected_parse_errors(tmp_path: Path) -> None:
    """Verify toml_file propagates unexpected parser exceptions without masking."""

    class DummyModule:
        """Minimal module object that raises captured Ansible failures."""

        def fail_json(self, **kwargs: object) -> typ.NoReturn:
            """Raise the captured parse failure payload."""
            raise AnsibleFailJsonError(kwargs)

    class BrokenTomlkit:
        """Fake TOML implementation that raises an unexpected parse error."""

        @staticmethod
        def document() -> dict:
            """Return an empty TOML-like document."""
            return {}

        @staticmethod
        def parse(content: str) -> typ.NoReturn:
            """Raise the unexpected parser error under test."""
            message = "unexpected parser failure"
            raise RuntimeError(message)

    path = tmp_path / "config.toml"
    path.write_text("[env]\n")
    _, parse_error = toml_file.import_tomlkit(DummyModule())

    with pytest.raises(RuntimeError, match="unexpected parser failure"):
        toml_file.load_document(DummyModule(), BrokenTomlkit, parse_error, str(path))


@pytest.mark.parametrize(
    "relative", ["rust-analyzer.toml", "config.toml", ".cargo/config.toml"]
)
def test_toml_file_keeps_the_same_block_in_other_files(
    tmp_path: Path, relative: str
) -> None:
    """Only Codex's ``config.toml`` ever held the block this module retires.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.
    relative : str
        A file that is not Codex's configuration.
    """
    path = tmp_path / relative
    path.parent.mkdir(exist_ok=True)
    block = (
        "# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n"
        "[env]\n"
        'SCCACHE_DIR = "/mine"\n'
        "# END ANSIBLE MANAGED BLOCK - sccache env\n"
    )
    path.write_text(f"numThreads = 2\n{block}", encoding="utf-8")
    args: dict[str, object] = {"path": str(path), "key": "numThreads", "value": 2}

    unchanged = run_module(toml_file, args)

    assert unchanged["changed"] is False, unchanged
    run_module(toml_file, {**args, "value": 3})
    assert block in path.read_text(encoding="utf-8"), "the block is the user's"
