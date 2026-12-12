"""Test shared structured-file module contracts."""

from __future__ import annotations

import dataclasses
import json
import tomllib
import types
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_mode,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    json_file,
    toml_file,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    FakeModule,
    assert_module_fails,
    run_module,
)


@dataclasses.dataclass(frozen=True, slots=True)
class PreservedModeCase:
    """One structured-file existing-mode preservation expectation."""

    module: types.ModuleType
    filename: str
    initial_content: str
    expected_value: str


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            PreservedModeCase(
                module=json_file,
                filename="config.json",
                initial_content='{"env": {"RUSTC_WRAPPER": "old"}}\n',
                expected_value="new",
            ),
            id="json-file",
        ),
        pytest.param(
            PreservedModeCase(
                module=toml_file,
                filename="config.toml",
                initial_content='[env]\nRUSTC_WRAPPER = "old"\n',
                expected_value="new",
            ),
            id="toml-file",
        ),
    ],
)
def test_structured_file_modules_preserve_existing_mode_without_mode_argument(
    tmp_path: Path,
    case: PreservedModeCase,
) -> None:
    """Structured writes without mode should preserve an existing file mode."""
    path = tmp_path / case.filename
    path.write_text(case.initial_content)
    path.chmod(0o754)

    result = run_module(
        case.module,
        {
            "path": str(path),
            "key": "env.RUSTC_WRAPPER",
            "value": case.expected_value,
        },
    )

    assert result["changed"] is True, (
        f"expected {case.module.__name__} to update the structured value, "
        f"got {result['changed']!r}"
    )
    assert path.stat().st_mode & 0o7777 == 0o754, (
        "expected the existing mode 0o754 to be preserved, "
        f"got {path.stat().st_mode & 0o7777:#o}"
    )


def test_sccache_environment_modules_write_expected_structures(tmp_path: Path) -> None:
    """Verify sccache env vars are written to the expected JSON and TOML structures."""
    expected_env = {
        "RUSTC_WRAPPER": "/home/alice/.local/bin/notdeadyet",
        "RUSTC_HEARTBEAT_SECS": "45",
        "SCCACHE_DIR": "/home/alice/.cache/sccache",
        "SCCACHE_CACHE_SIZE": "120G",
    }
    codex_path = tmp_path / "config.toml"
    claude_path = tmp_path / "settings.json"

    for key, value in expected_env.items():
        run_module(
            toml_file,
            {"path": str(codex_path), "key": f"env.{key}", "value": value},
        )
        run_module(
            json_file,
            {"path": str(claude_path), "key": f"env.{key}", "value": value},
        )

    codex = tomllib.loads(codex_path.read_text())
    claude = json.loads(claude_path.read_text())
    assert codex == {"env": expected_env}, (
        f"expected Codex TOML env table to match sccache settings, got {codex!r}"
    )
    assert claude == {"env": expected_env}, (
        f"expected Claude JSON env object to match sccache settings, got {claude!r}"
    )


@pytest.mark.parametrize("module", [json_file, toml_file])
def test_structured_file_modules_require_value_when_present(
    tmp_path: Path, module
) -> None:
    """Verify both structured-file modules reject state=present without a value."""
    assert_module_fails(
        module,
        {"path": str(tmp_path / "config"), "key": "env.RUSTC_WRAPPER"},
        "value is required",
    )


@pytest.mark.parametrize("module", [json_file, toml_file])
def test_structured_file_modules_reject_non_octal_modes(tmp_path: Path, module) -> None:
    """Verify both structured-file modules reject a non-octal mode string."""
    path = tmp_path / "config"

    assert_module_fails(
        module,
        {
            "path": str(path),
            "key": "env.RUSTC_WRAPPER",
            "value": "/home/alice/.local/bin/notdeadyet",
            "mode": "u=rw",
        },
        "mode must be an octal string",
    )
    assert not path.exists(), "expected invalid mode to fail before writing the file"


@pytest.mark.parametrize(
    ("module", "message"),
    [
        (json_file, "Failed to chmod JSON file"),
        (toml_file, "Failed to chmod TOML file"),
    ],
)
def test_structured_file_modules_report_chmod_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    module,
    message: str,
) -> None:
    """Verify both modules surface a Path.chmod failure through fail_json."""
    path = tmp_path / "config"
    path.write_text("{}\n" if module is json_file else "\n")

    def fail_chmod(path: Path, mode: int) -> None:
        """Raise a chmod failure for structured file module coverage."""
        message = "chmod denied"
        raise OSError(message)

    monkeypatch.setattr(Path, "chmod", fail_chmod)
    assert_module_fails(
        module,
        {
            "path": str(path),
            "key": "env.RUSTC_WRAPPER",
            "value": "/home/alice/.local/bin/notdeadyet",
            "mode": "0644",
        },
        message,
    )


@pytest.mark.parametrize(
    ("module", "message"),
    [
        (json_file, "Failed to write JSON file"),
        (toml_file, "Failed to write TOML file"),
    ],
)
def test_structured_file_modules_report_preserved_mode_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    module,
    message: str,
) -> None:
    """Verify a failing mode capture is reported as a write failure, not raised."""
    path = tmp_path / "config"
    path.write_text("{}\n" if module is json_file else "\n")
    failure_message = "stat denied"

    def fail_bits(path: str) -> int:
        """Raise a metadata failure for preserved-mode coverage."""
        raise OSError(failure_message)

    # The capture reads the existing mode to restore it after the write
    # replaces the inode. It is a filesystem operation like the write itself,
    # so its failure belongs to the same `fail_json` contract.
    monkeypatch.setattr(file_mode, "_permission_bits", fail_bits)
    assert_module_fails(
        module,
        {
            "path": str(path),
            "key": "env.RUSTC_WRAPPER",
            "value": "/home/alice/.local/bin/notdeadyet",
        },
        message,
    )


@pytest.mark.parametrize("module", [json_file, toml_file])
def test_structured_file_modules_compare_special_permission_bits(
    tmp_path: Path, module
) -> None:
    """Verify enforce_file_mode compares 0o7777-masked bits, not 0o777."""
    path = tmp_path / "config"
    path.write_text("{}\n" if module is json_file else "\n")
    path.chmod(0o1777)

    changed = file_mode.enforce_file_mode(
        FakeModule(), module.MANAGED_FILE.with_path(str(path)), 0o1777
    )

    assert changed is False, (
        "expected matching special permission bits to avoid chmod, "
        f"got changed={changed!r}"
    )


@pytest.mark.parametrize("module", [json_file, toml_file])
def test_structured_file_modules_handle_special_bits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, module
) -> None:
    """Special permission bits must not trigger repeated chmod attempts."""
    path = tmp_path / "config"
    expected_value = "/home/alice/.local/bin/notdeadyet"
    path.write_text(
        json.dumps({"env": {"RUSTC_WRAPPER": expected_value}}) + "\n"
        if module is json_file
        else f'[env]\nRUSTC_WRAPPER = "{expected_value}"\n'
    )

    path.chmod(0o1777)

    def fail_chmod(path: Path, mode: int) -> None:
        """Fail if publication changes already matching permissions."""
        message = "chmod should not be called for matching special bits"
        raise AssertionError(message)

    monkeypatch.setattr(Path, "chmod", fail_chmod)

    result = run_module(
        module,
        {
            "path": str(path),
            "key": "env.RUSTC_WRAPPER",
            "value": expected_value,
            "mode": "1777",
        },
    )

    assert result["changed"] is False, (
        "expected matching special permission bits to keep the module idempotent, "
        f"got {result['changed']!r}"
    )
