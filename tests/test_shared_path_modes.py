"""Hold the modes and contents of paths that more than one role manages.

The goose, DeepSeek-TUI and agent tools roles create skills directories that
overlap, and the agent tools and sccache user roles both install
``notdeadyet``. When two writers disagree, every run changes the path twice and
a repeated run is never clean. The roles' own tasks run here, from their own
defaults, in every order and alone.
"""

from __future__ import annotations

import getpass
import itertools
import stat
import typing as typ
from pathlib import Path

import pytest
import yaml
from agent_tools_subagent_scripts_harness import HELPERS, select_tasks
from ansible_runner import interface
from test_yaml_task_utils import load_yaml_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]
COLLECTIONS = REPO_ROOT / "ansible/ansible_collections/df12"
OWNER_ONLY = 0o700

ROLES: typ.Final = {
    "deepseek_tui": (
        COLLECTIONS / "agent_configs/roles/deepseek_tui",
        ("Ensure DeepSeek-TUI skills directory exists",),
    ),
    "goose": (
        COLLECTIONS / "agent_configs/roles/goose",
        ("Ensure goose skills directory exists",),
    ),
    "agent_tools": (
        COLLECTIONS / "workstation/roles/agent_tools",
        (
            "Ensure ~/.local/bin directory exists for helper executables",
            "Install agent-helper-scripts helper executables",
            "Check Cursor skills directory",
            "Ensure skills directories exist for all enabled agents",
            "Ensure DeepSeek skill directory exists for agent-browser",
        ),
    ),
    "sccache_user": (
        COLLECTIONS / "workstation/roles/sccache_user",
        ("Ensure local bin directory exists", "Copy notdeadyet script to ~/.local/bin"),
    ),
}
SHARED_PATHS: typ.Final = {
    "deepseek_tui": (".deepseek/skills",),
    "goose": (".agents/skills",),
    "agent_tools": (".agents/skills", ".deepseek/skills", ".local/bin/notdeadyet"),
    "sccache_user": (".local/bin/notdeadyet",),
}
ORDERS: typ.Final = [
    *itertools.permutations(ROLES),
    *((name,) for name in ROLES),
]


def _write_checkout(checkout: Path, content: str) -> Path:
    """Write every helper to ``checkout`` with ``content``."""
    checkout.mkdir(parents=True, exist_ok=True)
    for name in HELPERS:
        (checkout / name).write_text(content, encoding="utf-8")
    return checkout


def _apply(root: Path, order: tuple[str, ...], *, moved: bool = False) -> int:
    """Run the roles' tasks once in ``order`` and return how many changed.

    With ``moved``, the site keeps its checkout away from the default path,
    where a stale one remains, and tells both roles.
    """
    home = root / "home"
    checkout = _write_checkout(home / "git/agent-helper-scripts", "#!/bin/sh\n")
    overrides: dict[str, str] = {}
    if moved:
        checkout = _write_checkout(root / "elsewhere", "#!/bin/sh\n# moved\n")
        overrides["sccache_user_agent_helper_checkout"] = str(checkout)
    vars_files: list[str] = []
    tasks: list[dict[str, object]] = []
    for name in order:
        role, names = ROLES[name]
        vars_files.extend(
            str(path)
            for path in (role / "defaults/main.yml", role / "vars/main.yml")
            if path.is_file()
        )
        tasks.extend(select_tasks(load_yaml_tasks(role / "tasks/main.yml"), set(names)))
    play = {
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "vars_files": vars_files,
        "tasks": tasks,
    }
    private = root / "runner"
    (private / "project").mkdir(parents=True, exist_ok=True)
    (private / "project/play.yml").write_text(yaml.safe_dump([play]), encoding="utf-8")
    runner = interface.run(
        private_data_dir=str(private),
        playbook="play.yml",
        inventory="localhost ansible_connection=local",
        extravars={
            "ansible_env": {"HOME": str(home)},
            "agent_tools_user": getpass.getuser(),
            "agent_tools_repos": {"agent_helper": str(checkout)},
            "agent_tools_agent_helper_repo": {"stat": {"isdir": True}},
            "agent_tools_local_bin_available": True,
            **overrides,
        },
        envvars={
            "ANSIBLE_HOME": str(root / ".ansible"),
            "ANSIBLE_LOCAL_TEMP": str(root / ".ansible-tmp"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_RETRY_FILES_ENABLED": "0",
        },
        quiet=True,
    )
    events = [event for event in runner.events if isinstance(event, dict)]
    assert runner.rc == 0, [e.get("stdout") for e in events if "failed" in e["event"]]
    return sum(
        bool(event["event_data"]["res"].get("changed"))
        for event in events
        if event["event"] == "runner_on_ok"
    )


@pytest.mark.parametrize("order", ORDERS, ids="-".join)
def test_each_shared_path_ends_owner_only_and_stays_so(
    tmp_path: Path, order: tuple[str, ...]
) -> None:
    """Every order, and each role alone, gives one mode and a clean rerun.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    order : tuple[str, ...]
        The roles to apply, in this order.
    """
    _apply(tmp_path, order)
    paths = {path for name in order for path in SHARED_PATHS[name]}

    modes = {
        path: stat.S_IMODE((tmp_path / "home" / path).stat().st_mode) for path in paths
    }
    changed_again = _apply(tmp_path, order)

    assert modes == dict.fromkeys(paths, OWNER_ONLY), "a shared path has another mode"
    assert changed_again == 0, "a repeated run changed something"


@pytest.mark.parametrize(
    "order",
    list(itertools.permutations(("agent_tools", "sccache_user"))),
    ids="-".join,
)
def test_a_moved_checkout_gives_both_writers_one_helper(
    tmp_path: Path, order: tuple[str, ...]
) -> None:
    """Two checkouts would make the two roles replace each other's copy.

    Parameters
    ----------
    tmp_path : Path
        Scratch directory for this case.
    order : tuple[str, ...]
        The roles to apply, in this order.
    """
    _apply(tmp_path, order, moved=True)
    helper = tmp_path / "home/.local/bin/notdeadyet"

    installed = helper.read_text(encoding="utf-8")
    changed_again = _apply(tmp_path, order, moved=True)

    assert installed.endswith("# moved\n"), "a role copied from the other checkout"
    assert changed_again == 0, "a repeated run changed something"
