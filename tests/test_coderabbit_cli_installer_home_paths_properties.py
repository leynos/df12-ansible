"""Property tests for CodeRabbit installer home-directory expansion.

The installer resolves ``~``, ``~/<path>`` and ``~user/<path>`` before it
creates the install directory. These properties generate HOME names, path
spellings and named users so expansion is proven to normalise separators and
preserve spaces, Unicode letters, and every generated component rather than
sampling a handful of spellings.
"""

from __future__ import annotations

import os
import tempfile
import typing as typ
from pathlib import Path

import pytest
from coderabbit_installer_path_strategies import (
    SAFE_PATH_COMPONENTS,
    path_spellings,
)
from coderabbit_installer_test_utils import (
    load_installer_module,
    loaded_installer_sibling,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st


class _UserEntry(typ.NamedTuple):
    """Minimal stand-in for a ``pwd.getpwnam`` result."""

    pw_dir: str


# Portable POSIX account names: a lowercase letter or underscore, then
# lowercase letters, digits, underscores or hyphens. Keeping the alphabet
# narrow means generated names never reach the empty-user fallback.
PORTABLE_USERNAMES = st.from_regex(r"[a-z_][a-z0-9_-]{0,15}", fullmatch=True)


@given(home_name=SAFE_PATH_COMPONENTS, spelling=path_spellings())
# No deadline: each example does file work, so its time tracks machine load.
@settings(
    deadline=None,
    max_examples=30,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_expand_home_dir_expands_owner_tilde_patterns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    home_name: str,
    spelling: tuple[str, tuple[str, ...]],
) -> None:
    """Owner shorthand must preserve every component under a generated HOME."""
    installer = load_installer_module()
    spelling_text, components = spelling
    with tempfile.TemporaryDirectory(dir=tmp_path) as case_directory:
        home = Path(case_directory) / home_name
        home.mkdir()
        with monkeypatch.context() as patch:
            patch.setenv("HOME", str(home))
            expanded = installer.expand_home_dir(f"~/{spelling_text}")
            bare = installer.expand_home_dir("~")

        assert expanded.is_absolute(), "owner expansion must return absolute paths"
        assert expanded == (home / spelling_text).resolve(), (
            "owner expansion must normalise separators without losing components"
        )
        assert expanded.parts[-len(components) :] == components, (
            "owner expansion must preserve every generated path component"
        )
        assert bare == home.resolve(), "bare ~ must resolve to the owner HOME"


@given(username=PORTABLE_USERNAMES, spelling=path_spellings())
# No deadline: each example does file work, so its time tracks machine load.
@settings(
    deadline=None,
    max_examples=30,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_expand_home_dir_resolves_named_user_spellings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    username: str,
    spelling: tuple[str, tuple[str, ...]],
) -> None:
    """Named-user expansion must use the password database, never owner HOME."""
    installer = load_installer_module()
    paths_module = loaded_installer_sibling("coderabbit_install_paths")
    spelling_text, components = spelling
    requested: list[str] = []
    with tempfile.TemporaryDirectory(dir=tmp_path) as case_directory:
        named_home = Path(case_directory) / "námé hôme"
        named_home.mkdir()
        owner_home = Path(case_directory) / "owner-home"
        owner_home.mkdir()

        def fake_getpwnam(name: str) -> _UserEntry:
            """Record the lookup and return the generated named home."""
            requested.append(name)
            return _UserEntry(pw_dir=str(named_home))

        with monkeypatch.context() as patch:
            patch.setenv("HOME", str(owner_home))
            patch.setattr(paths_module.pwd, "getpwnam", fake_getpwnam)
            expanded = installer.expand_home_dir(f"~{username}/{spelling_text}")
            bare = installer.expand_home_dir(f"~{username}")

        assert requested == [username, username], (
            "both expansions must look up the generated username"
        )
        assert expanded.is_absolute(), "named-user expansion must be absolute"
        assert expanded == (named_home / spelling_text).resolve(), (
            "named-user expansion must normalise separators without losing components"
        )
        assert expanded.parts[-len(components) :] == components, (
            "named-user expansion must preserve every generated path component"
        )
        assert bare == named_home.resolve(), (
            "bare ~user must resolve to the named user's home"
        )


@given(username=PORTABLE_USERNAMES, spelling=path_spellings())
@settings(
    max_examples=20,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_expand_home_dir_rejects_unresolved_named_users(
    monkeypatch: pytest.MonkeyPatch,
    username: str,
    spelling: tuple[str, tuple[str, ...]],
) -> None:
    """An unknown named user must raise ValueError for every spelling."""
    installer = load_installer_module()
    paths_module = loaded_installer_sibling("coderabbit_install_paths")
    spelling_text = spelling[0]

    def missing_user(name: str) -> typ.NoReturn:
        """Simulate a password database miss for every requested user."""
        raise KeyError(name)

    with monkeypatch.context() as patch:
        patch.setattr(paths_module.pwd, "getpwnam", missing_user)
        for path in (f"~{username}", f"~{username}/{spelling_text}"):
            with pytest.raises(ValueError, match="Could not resolve home directory"):
                installer.expand_home_dir(path)


def test_expand_home_dir_returns_absolute_paths_for_relative_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Relative install directories must become absolute paths."""
    installer = load_installer_module()
    monkeypatch.chdir(tmp_path)

    assert installer.expand_home_dir("bin") == (tmp_path / "bin").resolve(), (
        "Assertion condition failed"
    )


def test_expand_home_dir_uses_current_environment_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owner shorthand must follow the process HOME at call time."""
    installer = load_installer_module()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setitem(os.environ, "HOME", str(home))

    assert installer.expand_home_dir("~/bin") == (home / "bin").resolve(), (
        "Assertion condition failed"
    )
