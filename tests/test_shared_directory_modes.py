"""Hold every writer of one directory to one mode.

Several roles create the same directory, ``~/.local/bin`` above all. When two of
them set different modes, every run changes it twice. The roles' task files are
read as in ``test_helper_writers.py``, so this covers the ``file`` tasks that
create a directory and give it a mode. A path the scan cannot resolve is
reported, and the ones known to exist are listed here.
"""

from __future__ import annotations

import collections
import textwrap
import typing as typ
from pathlib import Path

import pytest
from test_helper_writers import COLLECTIONS, _expand, _loop_scopes, _role_context

UNRESOLVED: typ.Final[frozenset[tuple[str, str]]] = frozenset({
    # Temporary, installer or mount paths that are set while the play runs.
    ("agent_tools", "{{ agent_tools_codegraph_engine_staging_dir }}"),
    ("agent_tools", "{{ lody_mount_point }}"),
    ("agent_tools", "{{ lody_storage_parent }}"),
    ("agent_tools", "{{ lody_storage_root }}"),
    ("agent_tools", "{{ lody_storage_root }}/repos"),
    ("coderabbit_cli", "{{ coderabbit_cli_install.home_dir }}/.coderabbit"),
    ("rust_cleanup", "{{ rust_cleanup_config_path | dirname }}"),
    ("rust_glancer", "{{ rust_glancer_staging_dir }}/extracted"),
    ("user", "{{ item.home }}/.ssh"),
})


def scan_directories(
    root: Path,
) -> tuple[dict[str, set[tuple[str, str]]], set[tuple[str, str]]]:
    """Return the mode each role gives each directory, and the unresolved paths."""
    modes: dict[str, set[tuple[str, str]]] = collections.defaultdict(set)
    unresolved: set[tuple[str, str]] = set()
    for role in sorted(root.glob("*/roles/*")):
        tasks, variables = _role_context(role)
        for task in tasks:
            arguments = task.get("ansible.builtin.file", task.get("file"))
            if not isinstance(arguments, dict):
                continue
            if arguments.get("state") != "directory" or "mode" not in arguments:
                continue
            written = str(arguments.get("path", arguments.get("dest", "")))
            for scope in _loop_scopes(task, variables):
                path = _expand(written, scope).rstrip("/")
                if "{{" in path:
                    unresolved.add((role.name, written))
                else:
                    mode = _expand(str(arguments["mode"]), scope)
                    modes[path].add((role.name, mode))
    return modes, unresolved


def _conflicts(
    modes: dict[str, set[tuple[str, str]]],
) -> dict[str, set[tuple[str, str]]]:
    """Return the directories whose writers do not agree on a mode."""
    return {
        path: writers
        for path, writers in modes.items()
        if len({mode for _, mode in writers}) > 1
    }


def _plant(root: Path, role: str, path: str, mode: str) -> None:
    """Write a role that creates ``path`` with ``mode`` under ``root``."""
    tasks = root / "planted/roles" / role / "tasks"
    tasks.mkdir(parents=True)
    (tasks / "main.yml").write_text(
        textwrap.dedent(
            f"""\
            - name: Group
              block:
                - name: Create the directory
                  ansible.builtin.file:
                    path: "{path}"
                    state: directory
                    mode: '{mode}'
            """
        ),
        encoding="utf-8",
    )


def test_a_planted_directory_conflict_is_found(tmp_path: Path) -> None:
    """Two spellings of one directory with two modes are reported."""
    _plant(tmp_path, "first", "{{ ansible_env.HOME }}/.local/bin", "0755")
    _plant(tmp_path, "second", "{{ ansible_facts['user_dir'] }}/.local/bin/", "0700")

    modes, _ = scan_directories(tmp_path)

    assert _conflicts(modes) == {
        "~/.local/bin": {("first", "0755"), ("second", "0700")}
    }, "the planted writer was missed"


@pytest.mark.parametrize(
    "path", ["{{ planted_unknown }}", "/home/{{ planted_unknown }}/bin"]
)
def test_an_unresolved_directory_is_reported(tmp_path: Path, path: str) -> None:
    """Nothing is skipped silently."""
    _plant(tmp_path, "planted", path, "0755")

    assert scan_directories(tmp_path)[1] == {("planted", path)}, (
        "an unresolved directory was skipped"
    )


def test_no_two_roles_give_a_directory_different_modes() -> None:
    """Every writer of one directory agrees on its mode."""
    modes, unresolved = scan_directories(COLLECTIONS)

    assert len({role for role, _ in modes["~/.local/bin"]}) > 1, (
        "the scan no longer sees the shared directory"
    )
    assert not _conflicts(modes), f"writers disagree: {_conflicts(modes)}"
    assert unresolved == UNRESOLVED, (
        "list each path the scan cannot resolve, or make it resolvable"
    )
