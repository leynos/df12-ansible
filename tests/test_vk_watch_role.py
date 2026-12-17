"""Run the ``vk_watch`` role against a temporary home and check what it leaves.

``vk watch`` refuses a key that anyone but its owner can read, and it reads the
App's identity only from ``watch-host.toml``. These tests apply the role with a
throwaway key, so they check the files a host would get, that the key never
reaches Ansible's output, and that a run without a key changes nothing.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tomllib
import typing as typ

import pytest
import yaml
from conftest import WORKSTATION_ROLES

if typ.TYPE_CHECKING:
    from pathlib import Path

APP_ID: typ.Final = 123456


@pytest.fixture(scope="module")
def private_key() -> str:
    """Return a throwaway RSA key in PEM form."""
    result = subprocess.run(
        ["openssl", "genrsa", "2048"],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result.stdout


def _apply(
    tmp_path: Path, *options: str, **variables: object
) -> subprocess.CompletedProcess[str]:
    """Apply the role on this machine with *tmp_path* as the home directory."""
    play = [
        {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {"vk_watch_config_dir": str(tmp_path / ".config/vk")},
            "roles": ["vk_watch"],
        }
    ]
    playbook = tmp_path / "play.yml"
    playbook.write_text(yaml.safe_dump(play), encoding="utf-8")
    # An empty configuration keeps the caller's own settings out of the run.
    config = tmp_path / "ansible.cfg"
    config.write_text("[defaults]\n", encoding="utf-8")
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps(variables), encoding="utf-8")
    command = ["ansible-playbook", "-i", "localhost,", "-e", f"@{inputs}", *options]
    return subprocess.run(
        [*command, str(playbook)],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
        env={
            **os.environ,
            "ANSIBLE_CONFIG": str(config),
            "ANSIBLE_ROLES_PATH": str(WORKSTATION_ROLES),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "ansible-local"),
            "ANSIBLE_REMOTE_TEMP": str(tmp_path / "ansible-remote"),
        },
    )


def _mode(path: Path) -> int:
    """Return the permission bits of *path*."""
    return stat.S_IMODE(path.stat().st_mode)


def test_the_role_installs_the_key_and_the_app_id(
    tmp_path: Path, private_key: str
) -> None:
    """The key is owner-only and intact, its text stays hidden, a rerun is idle."""
    variables = {"vk_watch_app_id": APP_ID, "vk_watch_private_key": private_key}
    first = _apply(tmp_path, "--diff", "-vvv", **variables)
    assert first.returncode == 0, first.stdout + first.stderr

    config = tmp_path / ".config/vk"
    key = config / "github-app.pem"
    assert key.read_text(encoding="utf-8") == private_key, "the key arrives unchanged"
    assert _mode(key) == 0o600, "vk watch refuses a key others can read"
    host = tomllib.loads((config / "watch-host.toml").read_text(encoding="utf-8"))
    assert host == {"app_id": APP_ID}, host

    body = private_key.splitlines()[1]
    assert body not in first.stdout + first.stderr, "the key must never be logged"

    second = _apply(tmp_path, **variables)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "changed=0" in second.stdout, second.stdout


def test_a_readable_key_is_tightened(tmp_path: Path, private_key: str) -> None:
    """A key left readable by others is closed on the next run."""
    key = tmp_path / ".config/vk/github-app.pem"
    key.parent.mkdir(parents=True)
    key.write_text(private_key, encoding="utf-8")
    key.chmod(0o644)

    result = _apply(tmp_path, vk_watch_app_id=APP_ID, vk_watch_private_key=private_key)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _mode(key) == 0o600, "the mode is enforced on an unchanged key"


def test_a_damaged_key_leaves_the_working_one(tmp_path: Path, private_key: str) -> None:
    """A value that is not a private key is refused before it replaces one."""
    good = {"vk_watch_app_id": APP_ID, "vk_watch_private_key": private_key}
    assert _apply(tmp_path, **good).returncode == 0, "the first install must work"

    damaged = {**good, "vk_watch_private_key": "not a key\n"}
    result = _apply(tmp_path, **damaged)

    assert result.returncode != 0, "a damaged key must stop the run"
    key = tmp_path / ".config/vk/github-app.pem"
    assert key.read_text(encoding="utf-8") == private_key, "the old key must survive"


@pytest.mark.parametrize(
    "variables",
    [
        pytest.param({}, id="unset"),
        pytest.param({"vk_watch_app_id": APP_ID}, id="no-key"),
        pytest.param(
            {"vk_watch_app_id": APP_ID, "vk_watch_private_key": ""}, id="empty"
        ),
    ],
)
def test_without_a_key_nothing_is_written(
    tmp_path: Path, variables: dict[str, object]
) -> None:
    """A run without the key, or a host that does not opt in, changes nothing."""
    result = _apply(tmp_path, **variables)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (tmp_path / ".config").exists(), "nothing may be written"
