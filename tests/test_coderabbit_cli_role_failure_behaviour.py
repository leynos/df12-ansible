"""Failure-path behaviour tests for the coderabbit_cli Ansible role.

The role wraps installation and authentication in ``block``/``rescue``
handlers. These tests execute it through ``ansible-playbook`` on localhost and
assert what an operator sees when each path fails: the affected host and
install directory for an install failure, and a return code without the
vaulted API key for an authentication failure.

Success-path coverage lives in ``test_coderabbit_cli_role_behaviour.py``; the
localhost harness is shared through ``coderabbit_cli_role_test_utils``.
"""

from __future__ import annotations

from pathlib import Path

from coderabbit_cli_role_fixtures import (
    AUTH_FAILURE_SCRIPT,
    SIGNALLED_STATUS_SCRIPT,
    TIMEOUT_SCRIPT,
    VERIFICATION_FAILURE_SCRIPT,
)
from coderabbit_cli_role_test_utils import RoleRunConfig, run_role


def test_coderabbit_cli_role_reports_install_failure_context(tmp_path: Path) -> None:
    """A missing release must fail with the host and install directory named."""
    home_dir = tmp_path / "home"
    missing_release = tmp_path / "missing-releases"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key=None,
            download_url=missing_release.as_uri(),
        )
    )

    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "CodeRabbit CLI installation failed for localhost" in combined, combined
    assert f"install_dir={home_dir / '.local' / 'bin'}" in combined, combined
    assert "rc=unavailable" in combined, combined


def test_coderabbit_cli_role_reports_verification_return_code(
    tmp_path: Path,
) -> None:
    """A failed verification must surface its return code and output."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key=None,
            script=VERIFICATION_FAILURE_SCRIPT,
        )
    )

    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "rc=3" in combined, combined
    assert "unsupported binary format" in combined, combined


def test_coderabbit_cli_role_reports_an_unavailable_return_code(
    tmp_path: Path,
) -> None:
    """A command with no ordinary exit status must not claim a return code."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key=None,
            script=SIGNALLED_STATUS_SCRIPT,
        )
    )

    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "rc=unavailable" in combined, combined
    assert "rc=not-run" not in combined, combined
    assert "command ended by signal" in combined, combined


def test_coderabbit_cli_role_reports_a_verification_timeout(
    tmp_path: Path,
) -> None:
    """A timed-out verification must report unavailable, not a fake rc."""
    home_dir = tmp_path / "home"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key=None,
            script=TIMEOUT_SCRIPT,
        )
    )

    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "rc=unavailable" in combined, combined
    assert "command timed out" in combined, combined


def test_coderabbit_cli_role_reverifies_after_a_verification_failure(
    tmp_path: Path,
) -> None:
    """A failed verification must not be accepted as installed on retry."""
    home_dir = tmp_path / "home"
    config = RoleRunConfig(
        tmp_path=tmp_path,
        home_dir=home_dir,
        release_root=tmp_path / "releases",
        api_key=None,
        script=VERIFICATION_FAILURE_SCRIPT,
    )

    first = run_role(config)
    second = run_role(config)

    for label, result in (("first", first), ("second", second)):
        combined = result.stdout + result.stderr
        assert result.returncode != 0, (
            f"{label} run succeeded after a failed verification: {combined}"
        )
        assert "rc=3" in combined, (
            f"{label} run did not report the verification status: {combined}"
        )


def test_coderabbit_cli_role_auth_failure_does_not_leak_api_key(
    tmp_path: Path,
) -> None:
    """Auth diagnostics must not forward command output containing the key."""
    home_dir = tmp_path / "home"
    api_key = "SI_SECRET_APIKEY_AUTHFAIL"
    result = run_role(
        RoleRunConfig(
            tmp_path=tmp_path,
            home_dir=home_dir,
            release_root=tmp_path / "releases",
            api_key=api_key,
            script=AUTH_FAILURE_SCRIPT,
        )
    )

    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert "CodeRabbit CLI authentication failed for localhost" in combined, combined
    assert "rc=1" in combined, combined
    assert api_key not in combined, "auth diagnostics leaked the API key"
