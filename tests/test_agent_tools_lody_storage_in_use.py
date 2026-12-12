"""Tests for the Lody migration's refusal while the data is still in use.

Stopping ``lody-daemon.service`` does not stop agent sessions running in tmux
or SSH session scopes, and those work inside ``~/.lody``. Their writes after the
copy would land in the pre-migration copy and be lost when it is deleted, so
the migration refuses before the copy and again before that deletion. These
tests run the guard's own shell script against real processes, and pin where
the two checks sit in the migration.
"""

import collections.abc as cabc
import contextlib
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest
from conftest import REPO_ROOT
from lody_storage_task_utils import block_names, block_task
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_tasks,
    task_module,
)

TASKS_DIR = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks"
)
IN_USE_TASKS = TASKS_DIR / "lody_storage_in_use.yml"
LIST_TASK = "List processes that still use {{ lody_in_use_path }}"
GUARD_TIMEOUT_SECONDS = 30
HOLDER_TIMEOUT_SECONDS = 10


def _guard_argv(path: Path) -> list[str]:
    """Return the role's own listing command, aimed at *path*."""
    task = find_yaml_task(load_yaml_tasks(IN_USE_TASKS), LIST_TASK)
    argv = typ.cast("list[str]", task_module(task, "ansible.builtin.command")["argv"])
    assert argv[-1] == "{{ lody_in_use_path }}", (
        f"the listing must take the path as its last argument; got {argv!r}"
    )
    return [*argv[:-1], str(path)]


def _users_of(path: Path) -> set[int]:
    """Run the guard's listing for *path* and return the PIDs it reports."""
    result = subprocess.run(
        _guard_argv(path),
        check=True,
        capture_output=True,
        text=True,
        timeout=GUARD_TIMEOUT_SECONDS,
    )
    return {int(line) for line in result.stdout.split()}


@contextlib.contextmanager
def _holding(code: str, cwd: Path) -> cabc.Iterator[int]:
    """Run a Python process with *code* in *cwd*; yield its PID while it waits.

    The process signals readiness on stdout and then blocks on stdin, so the
    guard observes it in a stable state; leaving the context releases it.
    """
    with subprocess.Popen(
        [sys.executable, "-c", f"{code}\nprint('ready', flush=True)\ninput()"],
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdout is not None, "the holder must expose its stdout"
        assert process.stdout.readline().strip() == "ready", "the holder must start"
        try:
            yield process.pid
        finally:
            process.communicate(input="\n", timeout=HOLDER_TIMEOUT_SECONDS)


@pytest.mark.parametrize(
    ("code", "is_cwd_inside"),
    [
        pytest.param("pass", True, id="working-directory"),
        # Started outside the tree, so only the open descriptor can match.
        pytest.param("handle = open({held!r}, 'w')", False, id="open-file"),
    ],
)
def test_a_process_inside_the_tree_is_reported(
    tmp_path: Path, code: str, is_cwd_inside: bool
) -> None:
    """A working directory or an open file under the tree counts as a user."""
    tree = tmp_path / ".lody"
    (tree / "repos").mkdir(parents=True)
    cwd = tree / "repos" if is_cwd_inside else tmp_path
    snippet = code.format(held=str(tree / "repos" / "held.txt"))
    with _holding(snippet, cwd) as pid:
        assert pid in _users_of(tree), "the holder must be reported"


def test_a_sibling_sharing_the_prefix_is_not_reported(tmp_path: Path) -> None:
    """``~/.lody-pre-migration`` is not inside ``~/.lody``, despite the prefix."""
    tree = tmp_path / ".lody"
    sibling = tmp_path / ".lody-pre-migration"
    tree.mkdir()
    sibling.mkdir()
    with _holding("pass", sibling) as pid:
        assert pid not in _users_of(tree), "a sibling path must not match"


def test_an_idle_tree_reports_nobody(tmp_path: Path) -> None:
    """With nothing inside, the guard must let the migration proceed."""
    tree = tmp_path / ".lody"
    tree.mkdir()
    assert _users_of(tree) == set(), "an unused tree must report no process"


def test_a_symlinked_route_to_the_tree_still_finds_its_users(
    tmp_path: Path,
) -> None:
    """A symlink above the tree must not hide the processes working inside it.

    The kernel reports ``/proc/<pid>/cwd`` canonically, while the guard's path
    comes from the inventory, where a home can be named through a symlink such
    as ``/home`` -> ``/var/home``. Comparing the two without resolving the
    inventory path reports nobody, and the migration would then delete the
    pre-migration copy while a writer is still active.
    """
    real_parent = tmp_path / "real"
    (real_parent / ".lody" / "repos").mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(real_parent, target_is_directory=True)

    with _holding("pass", real_parent / ".lody" / "repos") as pid:
        reported = _users_of(alias / ".lody")
    assert pid in reported, "a process under the real tree must be reported"


def _include(name: str) -> YamlTask:
    """Return one include of the in-use guard from the storage workflow."""
    task = block_task(name)
    assert task["ansible.builtin.include_tasks"] == "lody_storage_in_use.yml", (
        f"{name!r} must include the in-use guard"
    )
    return task


def test_the_guard_runs_before_the_copy_and_before_the_comparison() -> None:
    """Both irreversible steps must be preceded by an in-use check.

    The first check covers the live tree before it is copied. The second covers
    the pre-migration copy, where a missed process now works, and runs before
    the comparison: a writer still running is refused, and one that already
    exited wrote before the comparison, which therefore sees its writes. Only
    then may the copy be deleted.
    """
    names = block_names()
    before_copy = _include("Refuse to copy Lody data that is still in use")
    before_verify = _include(
        "Refuse to verify a pre-migration copy that is still in use"
    )
    assert typ.cast("dict[str, str]", before_copy["vars"])["lody_in_use_path"] == (
        "{{ lody_mount_point }}"
    ), "the first check must cover the live data directory"
    assert typ.cast("dict[str, str]", before_verify["vars"])["lody_in_use_path"] == (
        "{{ lody_aside_path }}"
    ), "the second check must cover the pre-migration copy"
    assert (
        names.index("Confirm the Lody daemon stopped before migrating its data")
        < names.index(str(before_copy["name"]))
        < names.index("Copy the Lody data into the shared storage root")
    ), "the live tree must be checked after the daemon stops and before the copy"
    assert (
        names.index(str(before_verify["name"]))
        < names.index("Compare the migrated data with the pre-migration copy")
        < names.index("Remove the verified pre-migration copy")
    ), "the pre-migration copy must be quiet before it is compared and deleted"
