"""Test failure diagnostics at the CodeRabbit CLI module boundary."""

from __future__ import annotations

from pathlib import Path

import pytest  # ruff: ignore[typing-only-third-party-import] - pytest supplies the fixture type named in the signature.
from ansible_collections.df12.agent_configs.plugins.module_utils.coderabbit_install_verify import (
    VerificationError,
)
from ansible_collections.df12.agent_configs.plugins.modules import coderabbit_cli
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    assert_module_fails,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.test_coderabbit_cli_module_utils import (
    module_args,
)


def test_coderabbit_cli_reports_verification_return_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Propagate a failed verification command's return code and output."""
    monkeypatch.setattr(coderabbit_cli, "check_required_tools", lambda: None)
    monkeypatch.setattr(coderabbit_cli, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(coderabbit_cli, "_prepare_install_dir", lambda _path: None)

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise a verification error carrying command output."""
        raise VerificationError(3, "unsupported binary format")

    monkeypatch.setattr(coderabbit_cli, "install_cli", fail)

    payload = assert_module_fails(
        coderabbit_cli,
        module_args(tmp_path),
        "unsupported binary format",
    )

    assert payload["rc"] == 3, (
        f"expected the verification return code to be 3, got {payload['rc']!r}"
    )


def test_coderabbit_cli_omits_rc_for_a_synthetic_verification_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A timeout or launch failure must not report a synthetic exit status."""
    monkeypatch.setattr(coderabbit_cli, "check_required_tools", lambda: None)
    monkeypatch.setattr(coderabbit_cli, "detect_platform", lambda: ("linux", "x64"))
    monkeypatch.setattr(coderabbit_cli, "_prepare_install_dir", lambda _path: None)

    def fail(*_args: object, **_kwargs: object) -> None:
        """Raise a timeout-shaped verification error."""
        raise VerificationError(None, "command timed out: command timed out after 30s")

    monkeypatch.setattr(coderabbit_cli, "install_cli", fail)

    payload = assert_module_fails(
        coderabbit_cli,
        module_args(tmp_path),
        "command timed out",
    )

    assert "rc" not in payload, (
        "a command that reported no real status must not include rc"
    )
