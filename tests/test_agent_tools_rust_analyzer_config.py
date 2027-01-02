"""The opt-in, memory-lean ``rust-analyzer.toml`` of ``agent_tools``."""

from __future__ import annotations

import tomllib
import typing as typ

import pytest
from codex_config_support import harness_for, variables

if typ.TYPE_CHECKING:
    from pathlib import Path

    from role_harness import RoleHarness

pytest_plugins = ("codex_config_support",)

_LEAN: typ.Final = {
    "cachePriming": {"enable": False, "numThreads": 1},
    "numThreads": 2,
    "lru": {"capacity": 64},
}
# The same settings as an owner might have written them by hand.
_BY_HAND: typ.Final = """# Kept lean by hand.
cachePriming.enable = false
cachePriming.numThreads = 1
numThreads = 2
lru.capacity = 64
"""


def _harness(tmp_path: Path) -> RoleHarness:
    """Run the role's rust-analyzer tasks."""
    return harness_for(tmp_path, "agent_tools", "rust_analyzer_config")


def _enabled(home: Path, **overrides: object) -> dict[str, object]:
    """Return variables that switch the configuration on."""
    return variables(
        home,
        agent_tools_configure_rust_analyzer=True,
        agent_tools_rust_analyzer_config_dir=str(home / ".config/rust-analyzer"),
        **overrides,
    )


def _config(home: Path) -> Path:
    """Return the user-level configuration file."""
    return home / ".config/rust-analyzer/rust-analyzer.toml"


def test_nothing_is_written_by_default(tmp_path: Path, home: Path) -> None:
    """Without the switch no file appears.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    result = _harness(tmp_path).converge(variables(home))

    assert result.is_successful(), result
    assert not _config(home).exists(), result


def test_the_lean_settings_are_written_with_their_types(
    tmp_path: Path, home: Path
) -> None:
    """A host without the file gets booleans and integers, then stays put.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    _harness(tmp_path).idempotence(_enabled(home))

    text = _config(home).read_text(encoding="utf-8")
    assert tomllib.loads(text) == _LEAN, text


def test_a_hand_made_file_with_the_same_values_is_adopted_unchanged(
    tmp_path: Path, home: Path
) -> None:
    """Equal values written another way report no change and keep the bytes.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    path = _config(home)
    path.parent.mkdir(parents=True)
    path.write_text(_BY_HAND, encoding="utf-8")

    result = _harness(tmp_path).converge(_enabled(home))

    assert result.is_successful(), result
    assert result.changed_count == 0, result
    assert path.read_text(encoding="utf-8") == _BY_HAND, "the file was rewritten"


def test_other_keys_survive_and_an_override_replaces_the_defaults(
    tmp_path: Path, home: Path
) -> None:
    """Only the named keys are managed.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    """
    path = _config(home)
    path.parent.mkdir(parents=True)
    path.write_text("checkOnSave = true\nnumThreads = 8\n", encoding="utf-8")

    _harness(tmp_path).converge(
        _enabled(home, agent_tools_rust_analyzer_settings={"numThreads": 4})
    )

    document = tomllib.loads(path.read_text(encoding="utf-8"))
    assert document == {"checkOnSave": True, "numThreads": 4}, document


@pytest.mark.parametrize("xdg", ["elsewhere", ""], ids=("set", "empty"))
def test_the_default_directory_follows_xdg_config_home(
    tmp_path: Path, home: Path, xdg: str
) -> None:
    """The file goes where rust-analyzer looks, without naming the directory.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home the role writes to.
    xdg : str
        The directory under the home, or empty for an unset variable.
    """
    environment = {"HOME": str(home)}
    if xdg:
        environment["XDG_CONFIG_HOME"] = str(home / xdg)
    role_variables = variables(
        home, agent_tools_configure_rust_analyzer=True, ansible_env=environment
    )

    result = _harness(tmp_path).converge(role_variables)

    assert result.is_successful(), result
    written = home / (xdg or ".config") / "rust-analyzer/rust-analyzer.toml"
    assert written.is_file(), result
