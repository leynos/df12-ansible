"""Success-path behaviour tests for the coderabbit_cli Ansible role.

These tests execute the role through ``ansible-playbook`` on localhost and
assert filesystem outcomes that static YAML parsing in
``test_coderabbit_cli_role.py`` cannot prove: alias creation, auth gating,
credential permissions, configured install directories, and idempotence across
repeated runs. Failure-path assertions live in
``test_coderabbit_cli_role_failure_behaviour.py``.

The localhost harness is shared through ``coderabbit_cli_role_test_utils``;
the release fixture and installer contract are shared with
``test_coderabbit_cli_installer.py`` and
``test_coderabbit_cli_installer_portability.py``.
"""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from coderabbit_cli_role_test_utils import RoleRunConfig, run_role


def test_coderabbit_cli_role_creates_alias_when_binary_exists(tmp_path: Path) -> None:
    """Role must create the cr symlink after the managed binary exists."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key="behaviour-token",
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    install_dir = home_dir / ".local" / "bin"
    binary_path = install_dir / "coderabbit"
    alias_path = install_dir / "cr"
    assert binary_path.is_file(), "expected managed coderabbit binary to exist"
    assert alias_path.is_symlink(), "expected cr alias to be created"
    assert alias_path.resolve() == binary_path.resolve(), "Assertion condition failed"


def test_coderabbit_cli_role_skips_auth_without_api_key(tmp_path: Path) -> None:
    """Auth tasks must not run when no host API key is configured."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key=None,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    auth_file = home_dir / ".coderabbit" / "auth.json"
    auth_dir = home_dir / ".coderabbit"
    assert not auth_file.exists(), "auth file must not be created without an API key"
    assert not auth_dir.exists(), (
        "auth directory must not be created without an API key"
    )


def test_coderabbit_cli_role_restricts_credential_file_permissions(
    tmp_path: Path,
) -> None:
    """Role must authenticate and enforce 0600 permissions on auth.json."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key="behaviour-token",
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    auth_file = home_dir / ".coderabbit" / "auth.json"
    assert auth_file.is_file(), "expected auth.json after authenticated converge"
    auth_mode = stat.S_IMODE(auth_file.stat().st_mode)
    assert auth_mode == 0o600, f"expected auth.json mode 0600, got {oct(auth_mode)}"


def test_coderabbit_cli_role_is_idempotent_across_runs(tmp_path: Path) -> None:
    """Repeated role application must skip installer work once the binary exists."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key="behaviour-token",
            include_idempotence_assertion=True,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout


# Install directories the role can be pointed at. Each is a relative suffix so
# the case can be placed under the temporary home and compared against the
# role's `{{ coderabbit_cli_home_dir }}/.local/bin` default.
INSTALL_DIR_SUFFIXES = (
    "opt/bin",
    "custom install dir/bin",
    "deeply/nested/install/root/bin",
    ".local/bin",
)


@pytest.mark.parametrize("install_suffix", INSTALL_DIR_SUFFIXES)
def test_coderabbit_cli_role_installs_into_the_configured_directory(
    tmp_path: Path, install_suffix: str
) -> None:
    """A configured install directory must receive the binary, alias, and auth."""
    home_dir = tmp_path / "home"
    install_dir = home_dir / install_suffix
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key="behaviour-token",
            install_dir=install_dir,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
    binary_path = install_dir / "coderabbit"
    alias_path = install_dir / "cr"
    default_binary = home_dir / ".local" / "bin" / "coderabbit"
    assert binary_path.is_file(), (
        f"expected the configured install directory {install_dir} to hold the binary"
    )
    assert binary_path.stat().st_mode & 0o111, "the installed binary must be executable"
    assert alias_path.is_symlink(), "the alias must be created beside the binary"
    assert alias_path.resolve() == binary_path.resolve(), (
        "the alias must resolve to the binary in the configured install directory"
    )
    if install_dir != home_dir / ".local" / "bin":
        assert not default_binary.exists(), (
            "a custom install directory must not also populate the role default"
        )
    auth_file = home_dir / ".coderabbit" / "auth.json"
    assert auth_file.is_file(), "authentication must run against the managed home"
    assert stat.S_IMODE(auth_file.stat().st_mode) == 0o600, (
        "the role must leave the credential file readable only by its owner"
    )


@pytest.mark.parametrize("install_suffix", INSTALL_DIR_SUFFIXES)
def test_coderabbit_cli_role_is_idempotent_for_a_configured_directory(
    tmp_path: Path, install_suffix: str
) -> None:
    """A configured install directory must stay idempotent across reruns."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key="behaviour-token",
            install_dir=home_dir / install_suffix,
            include_idempotence_assertion=True,
        )
    )

    assert result.returncode == 0, result.stderr + result.stdout
