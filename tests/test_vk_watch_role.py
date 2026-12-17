"""Run the ``vk_watch`` role against a temporary home and check what it leaves.

``vk watch`` refuses a key that anyone but its owner can read, and it reads the
App's identity only from ``watch-host.toml``. These tests apply the role with a
throwaway key, so they check the files a host would get and that an incomplete
configuration changes nothing. The ``rocky10`` Molecule scenario covers what
needs a managed host: another account's home, and Ansible's output.
"""

from __future__ import annotations

import stat
import subprocess
import tomllib
import typing as typ

import pytest
from conftest import REPO_ROOT
from role_harness import RoleHarness, RoleHarnessConfig

if typ.TYPE_CHECKING:
    from pathlib import Path

APP_ID: typ.Final = 123456


@pytest.fixture(scope="module")
def private_key() -> str:
    """Return a throwaway RSA key in PEM form.

    Returns
    -------
    str
        Private key generated for this module alone.
    """
    result = subprocess.run(
        ["openssl", "genrsa", "2048"],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return result.stdout


@pytest.fixture
def config(tmp_path: Path) -> Path:
    """Return the configuration directory the role is pointed at.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory unique to the test.

    Returns
    -------
    Path
        Directory that does not exist until the role creates it.
    """
    return tmp_path / ".config/vk"


@pytest.fixture
def harness(tmp_path: Path) -> RoleHarness:
    """Return a harness that resolves the role from this repository.

    Parameters
    ----------
    tmp_path : Path
        Temporary directory unique to the test.

    Returns
    -------
    RoleHarness
        Harness for the ``vk_watch`` role.
    """
    settings = RoleHarnessConfig(
        collections_path=REPO_ROOT / "ansible/ansible_collections"
    )
    return RoleHarness(
        tmp_path / "runner", "df12.workstation.vk_watch", config=settings
    )


def _variables(config: Path, **variables: object) -> dict[str, object]:
    """Return role variables that write to *config*."""
    return {"vk_watch_config_dir": str(config), **variables}


def _mode(path: Path) -> int:
    """Return the permission bits of *path*."""
    return stat.S_IMODE(path.stat().st_mode)


def test_the_role_installs_the_key_and_the_app_id(
    harness: RoleHarness, config: Path, private_key: str
) -> None:
    """The key is owner-only and intact, and a second run changes nothing.

    Parameters
    ----------
    harness : RoleHarness
        Harness that applies the role.
    config : Path
        Configuration directory to inspect.
    private_key : str
        Throwaway key to install.

    The first run must install both files, and the second must report no change.
    """
    harness.idempotence(
        _variables(config, vk_watch_app_id=APP_ID, vk_watch_private_key=private_key)
    )

    key = config / "github-app.pem"
    assert key.read_text(encoding="utf-8") == private_key, "the key arrives unchanged"
    assert _mode(key) == 0o600, "vk watch refuses a key others can read"
    host = tomllib.loads((config / "watch-host.toml").read_text(encoding="utf-8"))
    assert host == {"app_id": APP_ID}, host


def test_a_readable_key_is_tightened(
    harness: RoleHarness, config: Path, private_key: str
) -> None:
    """A key left readable by others is closed on the next run.

    Parameters
    ----------
    harness : RoleHarness
        Harness that applies the role.
    config : Path
        Configuration directory to inspect.
    private_key : str
        Throwaway key to install.

    The key's content already matches, so only its mode must change.
    """
    key = config / "github-app.pem"
    config.mkdir(parents=True)
    key.write_text(private_key, encoding="utf-8")
    key.chmod(0o644)

    result = harness.converge(
        _variables(config, vk_watch_app_id=APP_ID, vk_watch_private_key=private_key)
    )

    assert result.is_successful(), result
    assert _mode(key) == 0o600, "the mode is enforced on an unchanged key"


def test_a_damaged_key_leaves_the_working_one(
    harness: RoleHarness, config: Path, private_key: str
) -> None:
    """A value that is not a private key is refused before it replaces one.

    Parameters
    ----------
    harness : RoleHarness
        Harness that applies the role.
    config : Path
        Configuration directory to inspect.
    private_key : str
        Throwaway key to install.

    The run must fail, and the key from the first run must stay in place.
    """
    good = _variables(config, vk_watch_app_id=APP_ID, vk_watch_private_key=private_key)
    assert harness.converge(good).is_successful(), "the first install must work"

    result = harness.converge({**good, "vk_watch_private_key": "not a key\n"})

    assert not result.is_successful(), "a damaged key must stop the run"
    key = config / "github-app.pem"
    assert key.read_text(encoding="utf-8") == private_key, "the old key must survive"


def test_a_damaged_key_leaves_a_symlinked_key_alone(
    harness: RoleHarness, config: Path, private_key: str
) -> None:
    """A refused value does not disturb a key that is kept behind a symlink.

    Parameters
    ----------
    harness : RoleHarness
        Harness that applies the role.
    config : Path
        Configuration directory to inspect.
    private_key : str
        Throwaway key to install.

    Ansible's ``copy`` replaces a symlinked destination with an empty file
    before it validates, so the role must refuse the value before that task.
    """
    kept = config.parent / "kept.pem"
    key = config / "github-app.pem"
    config.mkdir(parents=True)
    kept.write_text(private_key, encoding="utf-8")
    key.symlink_to(kept)

    result = harness.converge(
        _variables(config, vk_watch_app_id=APP_ID, vk_watch_private_key="not a key\n")
    )

    assert not result.is_successful(), "a damaged key must stop the run"
    assert key.is_symlink(), "the link must survive"
    assert key.read_text(encoding="utf-8") == private_key, "the key must survive"


def test_a_dry_run_on_a_new_host_writes_nothing(
    harness: RoleHarness, config: Path, private_key: str
) -> None:
    """Check mode succeeds before the configuration directory exists.

    Parameters
    ----------
    harness : RoleHarness
        Harness that applies the role.
    config : Path
        Configuration directory to inspect.
    private_key : str
        Throwaway key to install.

    The run must succeed without creating the directory.
    """
    result = harness.check(
        _variables(config, vk_watch_app_id=APP_ID, vk_watch_private_key=private_key)
    )

    assert result.is_successful(), result
    assert not config.exists(), "check mode must not write"


def test_an_incomplete_configuration_writes_nothing(
    harness: RoleHarness, config: Path, private_key: str
) -> None:
    """A run that lacks the key or the App's ID changes nothing.

    Parameters
    ----------
    harness : RoleHarness
        Harness that applies the role.
    config : Path
        Configuration directory to inspect.
    private_key : str
        Throwaway key to install.

    Every incomplete set of variables must succeed and create no files.
    """
    incomplete: tuple[dict[str, object], ...] = (
        {},
        {"vk_watch_app_id": APP_ID},
        {"vk_watch_app_id": APP_ID, "vk_watch_private_key": ""},
        {"vk_watch_private_key": private_key},
    )
    for variables in incomplete:
        result = harness.converge(_variables(config, **variables))

        assert result.is_successful(), result
        assert result.changed_count == 0, result
        assert not config.exists(), f"nothing may be written for {sorted(variables)}"
