"""Behavioural security tests for the coderabbit_cli ACL guard.

The shared role-run harness and the fake CLI live in
``coderabbit_cli_role_test_utils.py``; these tests drive the shipped probe
script and the role itself against directories with real POSIX ACLs.
"""

from __future__ import annotations

import stat
import subprocess
from pathlib import Path

from coderabbit_acl_test_utils import path_without_a_tool, require_acl_tools
from coderabbit_cli_role_test_utils import (
    RoleRunConfig,
    prepare_role_run,
    run_ansible_playbook,
)


def test_coderabbit_cli_role_clears_an_inherited_default_acl(
    tmp_path: Path,
) -> None:
    """A default ACL on the home must not make auth.json group-readable.

    ``chmod`` on ``.coderabbit`` leaves a default ACL inherited from the home
    directory in place, and that default overrides ``umask 077`` when the CLI
    creates the credential. The role must clear the inherited entries before
    authentication.
    """
    setfacl, getfacl = require_acl_tools()

    home_dir = tmp_path / "home"
    config = RoleRunConfig(
        tmp_path=tmp_path,
        home_dir=home_dir,
        release_root=tmp_path / "releases",
        api_key="behaviour-token",
    )
    playbook, env = prepare_role_run(config)
    subprocess.run(
        [
            setfacl,
            "-m",
            "d:u::rwx",
            "-m",
            "d:g::rwx",
            "-m",
            "d:o::rx",
            str(home_dir),
        ],
        check=True,
    )

    result = run_ansible_playbook(playbook, env)

    assert result.returncode == 0, result.stderr + result.stdout
    auth_file = home_dir / ".coderabbit" / "auth.json"
    auth_mode = stat.S_IMODE(auth_file.stat().st_mode)
    assert auth_mode == 0o600, (
        f"an inherited default ACL leaked into auth.json: mode {oct(auth_mode)}"
    )
    listing = subprocess.run(
        [getfacl, "-p", str(home_dir / ".coderabbit")],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "default:" not in listing, (
        "the role must clear inherited default ACL entries from .coderabbit"
    )


def _run_role_without_tool(
    tmp_path: Path, setfacl: str, hidden: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Apply the role under a permissive ACL with *hidden* removed from PATH.

    Returns
    -------
    tuple[subprocess.CompletedProcess[str], Path]
        The playbook result and the credential path the role would create.
    """
    home_dir = tmp_path / "home"
    config = RoleRunConfig(
        tmp_path=tmp_path,
        home_dir=home_dir,
        release_root=tmp_path / "releases",
        api_key="behaviour-token",
    )
    playbook, env = prepare_role_run(config)
    subprocess.run(
        [
            setfacl,
            "-m",
            "d:u::rwx",
            "-m",
            "d:g::rwx",
            "-m",
            "d:o::rx",
            str(home_dir),
        ],
        check=True,
    )
    restricted = dict(env)
    restricted["PATH"] = path_without_a_tool(tmp_path, hidden)
    result = run_ansible_playbook(playbook, restricted)
    return result, home_dir / ".coderabbit" / "auth.json"


def test_coderabbit_cli_role_refuses_an_unclearable_default_acl(
    tmp_path: Path,
) -> None:
    """The role must fail, and write no credential, when the ACL cannot clear.

    ``setfacl`` is hidden from ``PATH`` while the home directory carries a
    permissive default ACL, so the probe keeps reporting a group- and
    world-readable creation mode.
    """
    setfacl, _ = require_acl_tools()

    result, auth_file = _run_role_without_tool(tmp_path, setfacl, "setfacl")

    assert result.returncode != 0, "the role must refuse a default ACL it cannot clear"
    assert "[coderabbit-cli-auth-acl]" in result.stdout + result.stderr, (
        "the refusal must carry the ACL diagnostic"
    )
    assert not auth_file.exists(), (
        "the role must not create a credential while the ACL is permissive"
    )


def test_coderabbit_cli_role_refuses_an_unreadable_mode_at_role_level(
    tmp_path: Path,
) -> None:
    """The role must not authenticate when the probe cannot read a mode."""
    setfacl, _ = require_acl_tools()

    result, auth_file = _run_role_without_tool(tmp_path, setfacl, "stat")

    assert result.returncode != 0, (
        "the role must stop when the probe cannot read a mode"
    )
    assert "[coderabbit-cli-auth-acl]" in result.stdout + result.stderr, (
        "the failure must carry the ACL diagnostic"
    )
    assert not auth_file.exists(), (
        "authentication must not run without a readable probe mode"
    )
