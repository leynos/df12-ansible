"""Owner-user and install-directory resolution contracts for the role.

The ``coderabbit_cli`` role hands the module a ``~<owner>`` home directory and
an install directory derived from it, so the owner name reaches the filesystem
through ``expand_home_dir``. These tests pin that bridge: a generated safe
owner name, or one of the awkward names a real deployment might carry, must
resolve to that user's own home rather than to the process owner's, and the
install directory must follow the configured home.

The suite is deliberately narrow because the surrounding resolution surface is
already covered elsewhere: ``test_coderabbit_cli_installer_unit.py`` covers
``~user`` with a fake password database, and
``test_coderabbit_cli_installer_home_paths_properties.py`` covers owner and
named-user expansion spellings. What is added here is the owner-name partition
and the deeper install paths the role can be pointed at.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
from pathlib import Path

import pytest
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
    write_default_release_fixture,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

# Owner names a deployment might carry: lowercase service accounts, names with
# a hyphen or underscore, all-numeric names, and short one-character names.
# These are the shapes that tempt a naive ``~`` shortcut to mis-resolve.
DEPLOYMENT_OWNER_NAMES = (
    "svc",
    "coderabbit",
    "coderabbit-agent",
    "coderabbit_agent",
    "build_user",
    "0",
    "a",
)

# Generated owner names stay inside the same safe alphabet used elsewhere in
# this suite: letters, digits, and the two separators a home directory may
# legitimately contain.
SAFE_OWNER_NAMES = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"),
        whitelist_characters="_-",
    ),
    min_size=1,
    max_size=12,
).filter(lambda value: value not in {".", ".."} and "/" not in value)

# Install directories a deployment might configure: a bare directory, one with
# a space, a dotted directory, and a deeply nested path. Each must survive as a
# literal suffix of the managed owner's home.
INSTALL_DIR_SUFFIXES = (
    ".local/bin",
    "bin",
    "Library/Application Support/CodeRabbit/bin",
    "opt/bin",
    "deeply/nested/install/root/bin",
)


@dataclasses.dataclass(frozen=True, slots=True)
class _UserEntry:
    """Minimal stand-in for a ``pwd.getpwnam`` result."""

    pw_dir: str


def _install_fake_pwd(
    monkeypatch: pytest.MonkeyPatch,
    homes: cabc.Mapping[str, Path],
) -> list[str]:
    """Patch the paths module's password database and record resolved names."""
    paths_module = loaded_installer_sibling("coderabbit_install_paths")
    resolved: list[str] = []

    def fake_getpwnam(user_name: str) -> object:
        """Resolve *user_name* from the configured home mapping."""
        resolved.append(user_name)
        assert user_name in homes, f"unexpected owner lookup for {user_name!r}"
        return _UserEntry(pw_dir=str(homes[user_name]))

    monkeypatch.setattr(paths_module.pwd, "getpwnam", fake_getpwnam)
    return resolved


@pytest.mark.parametrize("owner_name", DEPLOYMENT_OWNER_NAMES)
@pytest.mark.parametrize("install_suffix", INSTALL_DIR_SUFFIXES)
def test_install_dir_resolves_under_the_owner_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    owner_name: str,
    install_suffix: str,
) -> None:
    """An owner's install directory must resolve under that owner's home."""
    installer = load_installer_module()
    owner_home = tmp_path / "homes" / owner_name
    other_home = tmp_path / "homes" / "not-the-owner"
    resolved = _install_fake_pwd(
        monkeypatch,
        {owner_name: owner_home, "not-the-owner": other_home},
    )

    home_dir = installer.expand_home_dir(f"~{owner_name}")
    install_dir = installer.expand_home_dir(f"~{owner_name}/{install_suffix}")

    assert home_dir == owner_home.resolve(), (
        f"owner {owner_name!r} must resolve to its own home directory"
    )
    assert install_dir == (owner_home / install_suffix).resolve(), (
        f"install suffix {install_suffix!r} must stay under the owner's home"
    )
    assert install_dir != other_home.resolve(), (
        "an owner install directory must never resolve to another user's home"
    )
    assert install_dir != installer.expand_home_dir(""), (
        "an owner install directory must differ from the process default"
    )
    assert resolved == [owner_name, owner_name], (
        "both the home and install lookups must ask for the configured owner"
    )


@given(owner_name=SAFE_OWNER_NAMES)
# No deadline: each example does file work, so its time tracks machine load.
@settings(
    deadline=None,
    max_examples=40,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_generated_owner_names_never_leak_to_the_process_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    owner_name: str,
) -> None:
    """A generated owner name must resolve through the password database."""
    installer = load_installer_module()
    owner_home = tmp_path / "homes" / owner_name
    process_home = tmp_path / "process-home"
    process_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(process_home))
    _install_fake_pwd(monkeypatch, {owner_name: owner_home})

    resolved = installer.expand_home_dir(f"~{owner_name}/.local/bin")

    assert resolved == (owner_home / ".local/bin").resolve(), (
        f"owner {owner_name!r} must keep its own home, not the process HOME"
    )
    assert resolved != (process_home / ".local/bin").resolve(), (
        "a named owner must never silently fall back to the process HOME"
    )
    assert resolved.is_absolute(), "resolved owner paths must be absolute"


def test_unknown_owner_never_falls_back_to_the_process_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unresolvable owner must fail rather than borrow the process home."""
    installer = load_installer_module()
    process_home = tmp_path / "process-home"
    process_home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(process_home))

    def missing_getpwnam(user_name: str) -> object:
        """Simulate a password database miss for every requested owner."""
        raise KeyError(user_name)

    paths_module = loaded_installer_sibling("coderabbit_install_paths")
    monkeypatch.setattr(paths_module.pwd, "getpwnam", missing_getpwnam)

    with pytest.raises(ValueError, match="Could not resolve home directory"):
        installer.expand_home_dir("~definitely-not-a-real-owner/.local/bin")


@pytest.mark.parametrize("owner_name", DEPLOYMENT_OWNER_NAMES)
@pytest.mark.parametrize("install_suffix", INSTALL_DIR_SUFFIXES)
def test_binary_and_alias_publish_under_the_configured_install_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    owner_name: str,
    install_suffix: str,
) -> None:
    """A configured install directory must receive the binary and its alias.

    The role passes the module a home directory and an install directory, and
    the module publishes by joining ``coderabbit`` and ``cr`` onto the resolved
    install directory. Exercising the real installation against a local release
    fixture proves the configured directory is the one written to, for every
    owner-name and install-directory shape the role can be pointed at.
    """
    installer = load_installer_module()
    owner_home = tmp_path / "homes" / owner_name
    _install_fake_pwd(monkeypatch, {owner_name: owner_home})
    release_root = tmp_path / "releases"
    write_default_release_fixture(release_root)
    install_dir = installer.expand_home_dir(f"~{owner_name}/{install_suffix}")
    default_dir = (owner_home / ".local/bin").resolve()

    installer._prepare_install_dir(install_dir)
    installer.install_cli(
        install_dir,
        ("linux", "x64"),
        config=installer.InstallConfig(
            base_url=release_root.as_uri(),
            max_attempts=1,
            timeout_seconds=30.0,
            use_colour=False,
        ),
    )

    binary_path = install_dir / "coderabbit"
    alias_path = install_dir / "cr"
    assert binary_path.is_file(), (
        "the configured install directory must receive the binary for "
        f"owner {owner_name!r}, suffix {install_suffix!r}"
    )
    assert binary_path.stat().st_mode & 0o111, "the published binary must be executable"
    assert alias_path.is_symlink(), "the alias must be published beside the binary"
    assert alias_path.resolve() == binary_path, (
        "the alias must resolve to the binary in the configured install directory"
    )
    # The role's own default install directory is `~<owner>/.local/bin`, so
    # only a case that configures something else can show the module does not
    # *also* write to the default.
    if install_dir != default_dir:
        assert not (owner_home / ".local").exists(), (
            "a custom install directory must not also write to the default location"
        )
