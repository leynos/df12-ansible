"""Keep ``~/.codex/config.toml`` and its directory owner-only.

The file can hold MCP server definitions and the environment policy handed to
tool shells, so no role may publish it world-readable. A run must also tighten
a file or directory that an earlier release left at 0644 or 0755, not only set
the mode when it creates them. These tests run the real tasks against a
temporary home and read the modes back.
"""

from __future__ import annotations

import stat
import typing as typ

import pytest
from codex_config_support import harness_for, variables

if typ.TYPE_CHECKING:
    from pathlib import Path

pytest_plugins = ("codex_config_support",)

PRIVATE_FILE: typ.Final = 0o600
PRIVATE_DIRECTORY: typ.Final = 0o700


def _mode(path: Path) -> int:
    """Return the permission bits of *path*."""
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o600], ids=oct)
def test_the_budget_task_leaves_the_config_private(
    tmp_path: Path, home: Path, mode: int
) -> None:
    """Whatever mode the file had, the budget task leaves it 0600.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    mode : int
        The mode the file has before the role runs.
    """
    config = home / ".codex/config.toml"
    config.chmod(mode)
    harness = harness_for(tmp_path, "agent_tools", "codex_instruction_budget")

    harness.idempotence(variables(home, agent_tools_codex_project_doc_max_bytes=65536))

    assert _mode(config) == PRIVATE_FILE, "the config must be owner-only"


@pytest.mark.parametrize("mode", [0o644, 0o640], ids=oct)
def test_an_existing_config_is_tightened_even_with_nothing_to_write(
    tmp_path: Path, home: Path, mode: int
) -> None:
    """The privacy task acts on a file that no setting would change.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    mode : int
        The mode the file has before the role runs.
    """
    config = home / ".codex/config.toml"
    config.chmod(mode)
    harness = harness_for(tmp_path, "agent_tools", "codex_config_private")

    harness.idempotence(variables(home))

    assert _mode(config) == PRIVATE_FILE, "the config must be owner-only"


def test_a_missing_config_is_not_created_by_the_privacy_task(
    tmp_path: Path, home: Path
) -> None:
    """With no file there is nothing to tighten, and the task creates none.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    (home / ".codex/config.toml").unlink()
    harness = harness_for(tmp_path, "agent_tools", "codex_config_private")

    result = harness.converge(variables(home))

    assert result.is_successful(), result
    assert not (home / ".codex/config.toml").exists(), "no file may appear"


@pytest.mark.parametrize("mode", [0o644, 0o640], ids=oct)
def test_sccache_user_tightens_an_existing_directory_and_config(
    tmp_path: Path, home: Path, mode: int
) -> None:
    """The sccache role leaves ~/.codex 0700 and the file 0600 on every run.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    mode : int
        The mode the file has before the role runs.
    """
    config = home / ".codex/config.toml"
    config.chmod(mode)
    (home / ".codex").chmod(0o755)

    harness_for(tmp_path, "sccache_user").idempotence(variables(home))

    assert _mode(config) == PRIVATE_FILE, "the config must be owner-only"
    assert _mode(home / ".codex") == PRIVATE_DIRECTORY, "~/.codex must be 0700"


def test_sccache_user_creates_a_private_directory_and_config(
    tmp_path: Path, home: Path
) -> None:
    """On a home with no ~/.codex the role creates both owner-only.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory, which holds the runner's files.
    home : Path
        The temporary home that holds the Codex configuration.
    """
    (home / ".codex/config.toml").unlink()
    (home / ".codex").rmdir()

    harness_for(tmp_path, "sccache_user").idempotence(variables(home))

    assert _mode(home / ".codex") == PRIVATE_DIRECTORY, "~/.codex must be 0700"
    assert _mode(home / ".codex/config.toml") == PRIVATE_FILE, "config must be 0600"
