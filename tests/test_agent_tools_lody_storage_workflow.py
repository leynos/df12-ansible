"""Run the migration's verification workflow over real trees.

``test_agent_tools_lody_storage_migration`` evaluates the refusal's ``when``
clauses and ``test_agent_tools_lody_storage_comparison`` executes ``rsync``
against crafted trees. Neither runs the workflow that decides whether the
rollback copy survives: a passing ``when`` and a passing command are two
separate facts until one task hands its result to the next.

These tests execute the role's own tasks through ``ansible-playbook`` on
localhost, over temporary trees, so the decision is measured end to end. The
mount, fstab and ownership tasks are not included: they need a root play on a
managed host, and they are not what decides the rollback copy's fate. Each play
loads the comparison, the first-difference record, the refusal and the removal
task from ``lody_storage_mount.yml`` itself, so a change to their order or
their conditions reaches these tests.

Run with::

    uv run pytest tests/test_agent_tools_lody_storage_workflow.py
"""

from __future__ import annotations

import grp
import json
import os
import stat
import subprocess
import sys
import typing as typ
from pathlib import Path

import pytest
import yaml
from conftest import REPO_ROOT

MOUNT_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/lody_storage_mount.yml"
)
MIGRATE_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/lody_storage_migrate.yml"
)
ANCHOR = "Provision the shared Lody repository anchor"
COMPARISON = "Compare the migrated data with the pre-migration copy"
FIRST_DIFFERENCE = "Record the first difference reported by the comparison"
REFUSAL = "Fail when the migrated data differs from the pre-migration copy"
# The removal is the task under test as much as the refusal is: it runs only on
# a play that did not refuse, so its effect is what a passing run proves.
REMOVAL = "Remove the verified pre-migration copy"
PLAYBOOK_TASKS = (COMPARISON, FIRST_DIFFERENCE, REFUSAL, REMOVAL)
PLAYBOOK_TIMEOUT_SECONDS = 300
# One fixed timestamp for every fixture entry, so a tree pair differs only
# where a test makes it differ.
_STAMP = 1_700_000_000


def _mount_tasks() -> list[dict[str, object]]:
    """Return the mount phase's tasks under test, in the role's own order.

    Returns
    -------
    list[dict[str, object]]
        The parsed tasks, taken verbatim from ``lody_storage_mount.yml``.
    """
    loaded = typ.cast(
        "list[dict[str, object]]", yaml.safe_load(MOUNT_TASKS.read_text())
    )
    wanted = [task for task in loaded if task.get("name") in PLAYBOOK_TASKS]
    assert [task["name"] for task in wanted] == list(PLAYBOOK_TASKS), (
        f"the mount phase no longer declares these tasks in order: {wanted}"
    )
    return wanted


def _cutover_tasks() -> list[dict[str, object]]:
    """Return the real anchor and verification tasks in production phase order.

    Returns
    -------
    list[dict[str, object]]
        The tasks that expose whether anchor creation contaminates cutover.
    """
    wanted = []
    for path in (MIGRATE_TASKS, MOUNT_TASKS):
        loaded = typ.cast("list[dict[str, object]]", yaml.safe_load(path.read_text()))
        wanted.extend(
            task for task in loaded if task.get("name") in {*PLAYBOOK_TASKS, ANCHOR}
        )
    assert sorted(str(task["name"]) for task in wanted) == sorted((
        *PLAYBOOK_TASKS,
        ANCHOR,
    )), "the cutover fixture must execute every real verification and anchor task"
    return wanted


def _write(path: Path, content: str) -> None:
    """Write one fixture file carrying the shared timestamp."""
    path.write_text(content, encoding="utf-8")
    os.utime(path, (_STAMP, _STAMP))


def _tree_pair(tmp_path: Path) -> tuple[Path, Path]:
    """Create a pre-migration copy and a migrated tree with identical content.

    Returns
    -------
    tuple[Path, Path]
        The rollback copy and the mounted tree.
    """
    aside = tmp_path / "lody-pre-migration"
    mounted = tmp_path / "lody"
    for root in (aside, mounted):
        root.mkdir()
        _write(root / "shared.txt", "same\n")
        for parent in (root,):
            os.utime(parent, (_STAMP, _STAMP))
    return aside, mounted


def _playbook(
    tmp_path: Path, aside: Path, mounted: Path, *, include_anchor: bool = False
) -> Path:
    """Write a localhost play that applies the selected cutover tasks.

    The play supplies the role's own variable names, so the tasks resolve the
    paths the way a real run does rather than through test-only aliases.
    """
    playbook = tmp_path / "lody-storage-workflow.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "Exercise the migration verification workflow",
                    "hosts": "localhost",
                    "gather_facts": False,
                    "connection": "local",
                    "vars": {
                        "ansible_python_interpreter": sys.executable,
                        "agent_tools_user": os.environ.get("USER", "root"),
                        "lody_aside_path": str(aside),
                        "lody_mount_point": str(mounted),
                        "lody_storage_root": str(mounted),
                        "lody_engine_group": grp.getgrgid(os.getegid()).gr_name,
                        "agent_tools_lody_storage_root_pending": False,
                        "agent_tools_lody_storage_action": "migrate",
                        "ansible_check_mode": False,
                    },
                    "tasks": _cutover_tasks() if include_anchor else _mount_tasks(),
                }
            ],
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    return playbook


def _run(
    tmp_path: Path, aside: Path, mounted: Path, *, include_anchor: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run the workflow play over one tree pair and return the finished process."""
    playbook = _playbook(tmp_path, aside, mounted, include_anchor=include_anchor)
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(tmp_path)),
        "ANSIBLE_NOCOLOR": "true",
        "ANSIBLE_FORCE_COLOR": "false",
        "PYTHONPATH": str(REPO_ROOT / "ansible"),
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            "localhost,",
            "-c",
            "local",
            str(playbook),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=PLAYBOOK_TIMEOUT_SECONDS,
        env=environment,
    )


def _recap(done: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """Return the play recap line's counters from a finished run."""
    for line in reversed(done.stdout.splitlines()):
        if line.startswith("localhost") and "failed=" in line:
            return dict(item.split("=", 1) for item in line.split() if "=" in item)
    message = f"no recap line in the run output:\n{done.stdout[-2000:]}"
    raise AssertionError(message)


def test_catalogue_only_migration_creates_anchor_after_verified_cutover(
    tmp_path: Path,
) -> None:
    """A generated empty anchor must not look like copied destination data."""
    aside, mounted = _tree_pair(tmp_path)
    for root in (aside, mounted):
        _write(root / "workspace-catalog.json", "{}\n")
        os.utime(root, (_STAMP, _STAMP))

    done = _run(tmp_path, aside, mounted, include_anchor=True)

    assert done.returncode == 0, (
        "a catalogue-only migration must retire its rollback copy before "
        f"creating repos: {done.stdout[-3000:]}"
    )
    assert not aside.exists(), "a verified catalogue-only copy must retire its aside"
    assert stat.S_IMODE((mounted / "repos").stat().st_mode) == 0o2750, (
        "the new repository anchor must inherit the shared setgid policy"
    )


@pytest.mark.parametrize(
    ("mutate", "expected_failure"),
    [
        pytest.param(None, None, id="identical-trees"),
        pytest.param("rewrite", "shared.txt", id="changed-file"),
        pytest.param("ghost", "ghost.txt", id="destination-only-entry"),
        pytest.param("root-metadata", None, id="storage-root-metadata-only"),
    ],
)
def test_the_refusal_decides_whether_the_rollback_copy_survives(
    tmp_path: Path,
    mutate: str | None,
    expected_failure: str | None,
) -> None:
    """A failed comparison must keep the rollback copy; a pass must remove it.

    The refusal's own ``when`` was pinned before, and the comparison's output
    was pinned separately, but nothing showed that a difference reaching one
    task stops the other. The copy is the rollback the operator needs when the
    migration was not faithful, so this asserts its presence or absence rather
    than only the play's status.
    """
    aside, mounted = _tree_pair(tmp_path)
    match mutate:
        case "rewrite":
            _write(aside / "shared.txt", "left\n")
            _write(mounted / "shared.txt", "rght\n")
        case "ghost":
            _write(mounted / "ghost.txt", "ghost\n")
        case "root-metadata":
            # Only the folder's own mode differs, which the comparison ignores:
            # the migration may legitimately change it.
            mounted.chmod(0o700)

    done = _run(tmp_path, aside, mounted)
    recap = _recap(done)

    if expected_failure is None:
        assert done.returncode == 0, done.stdout[-3000:]
        assert not aside.exists(), (
            "a verified migration must remove the rollback copy; it is only "
            f"needed when the comparison failed. recap={json.dumps(recap)}"
        )
    else:
        assert done.returncode != 0, done.stdout[-3000:]
        assert recap["failed"] == "1", json.dumps(recap)
        assert aside.exists(), "a refused migration must keep the rollback copy"
        assert expected_failure in done.stdout, (
            "the refusal must name the first difference the operator has to "
            f"look at; expected {expected_failure!r} in:\n{done.stdout[-2000:]}"
        )
        assert "[lody-storage-migration-mismatch]" in done.stdout, done.stdout[-2000:]
