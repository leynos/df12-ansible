"""Contract tests for the shared Lody storage migration workflow.

``lody_storage.yml`` copies a populated ``~/.lody`` onto the shared storage
root under an explicit opt-in. These tests pin what keeps that migration safe:
the verification compares data rather than the metadata the migration changes
on purpose, Git checks every bare repository as the owner before the rollback
copy goes, Lody and the retired engine are stopped through the owner's own
user manager, and a foreign mount is refused before any mutation. They also
pin that the copy itself runs as the owner from a source that is not a link,
and that a link is refused before the first mutation rather than after the
sessions it would interrupt. The permission and ACL contract lives beside this
module in ``test_agent_tools_lody_storage_permissions.py``; the storage root's
provisioning and check-mode gating lives in
``test_agent_tools_lody_storage_root.py``.
"""

import re
import typing as typ

import jinja2
import pytest
from lody_storage_task_utils import (
    MIGRATE,
    REAL_RUN,
)
from lody_storage_task_utils import (
    block_names as _block_names,
)
from lody_storage_task_utils import (
    block_task as _block_task,
)
from test_yaml_task_utils import (
    task_fires,
    task_module,
)


def test_worktree_check_reads_the_managed_host_as_the_owner() -> None:
    """Git must list worktrees on the host, as the owner, for every bare repo.

    A controller-side lookup would check nothing, and Git run as root refuses
    owner-owned repositories as dubious ownership.
    """
    finder = task_module(
        _block_task("Find every bare repository after migration"),
        "ansible.builtin.find",
    )
    listing = _block_task("List every bare repository's worktrees after migration")
    assert finder["file_type"] == "directory", "bare.git is a directory"
    assert finder["patterns"] == "bare.git", "only bare repositories are listed"
    assert listing["loop"] == (
        "{{ agent_tools_lody_bare_repositories.files | default([]) }}"
    ), "the loop must use the host-side search, not a controller lookup"
    assert listing["become_user"] == "{{ agent_tools_user }}", (
        "Git must run as the owner"
    )
    assert listing["failed_when"] is False, (
        "failures must reach the diagnostic task rather than stop the play"
    )
    names = _block_names()
    assert names.index(str(listing["name"])) < names.index(
        "Remove the verified pre-migration copy"
    ), "the rollback copy may only go after the Git check"


def test_migration_comparison_ignores_only_the_intended_metadata() -> None:
    """The verification must not mistake the group and setgid change for loss.

    The migration deliberately changes every entry's group and every
    directory's mode, so comparing those would refuse every migration. Hard
    links must still be compared, because worktrees share objects with their
    bare repositories.

    ``--checksum`` and ``--delete`` are what make the comparison exhaustive
    rather than quick; ``test_agent_tools_lody_storage_comparison.py`` runs
    the resulting command against crafted trees and shows which losses each
    one catches.
    """
    argv = typ.cast(
        "list[str]",
        task_module(
            _block_task("Compare the migrated data with the pre-migration copy"),
            "ansible.builtin.command",
        )["argv"],
    )
    for flag in (
        "--no-group",
        "--no-perms",
        "--hard-links",
        "--checksum",
        "--delete",
        "--dry-run",
    ):
        assert flag in argv, f"the comparison must pass {flag}; got {argv!r}"
    assert "--acls" not in argv, "the engine's ACL entry is an intended difference"


def test_lody_is_stopped_through_the_owners_own_manager() -> None:
    """The stop and its probe must address the owner's user manager.

    This entry point runs in a root play, where the gathered ``user_uid`` is 0,
    so the role-wide user environment would point ``systemctl --user`` at
    root's manager and the migration would copy a running Lody's data.
    """
    block = _block_task("Manage shared Lody storage")
    variables = typ.cast("dict[str, object]", block["vars"])
    assert variables["lody_owner_runtime_dir"] == (
        "/run/user/{{ agent_tools_lody_owner_manager_uid }}"
    ), "the runtime directory must come from the owner's database UID"
    for name in (
        "Stop the Lody daemon before migrating its data",
        "Confirm the Lody daemon stopped before migrating its data",
    ):
        task = _block_task(name)
        assert task["environment"] == "{{ lody_owner_user_environment }}", name
        assert task["become_user"] == "{{ agent_tools_user }}", name


def test_the_lody_stop_tolerates_a_host_without_the_unit() -> None:
    """A migrating run must survive a host that never installed Lody.

    ``ansible.builtin.systemd`` calls ``fail_if_missing`` whenever ``state`` is
    set, so stopping an absent unit ends the run with a raw module error before
    any diagnostic. ``agent_tools_enable_lody`` can be false while shared storage
    is on, and that host has no unit to stop.
    """
    check = _block_task("Check the Lody daemon unit before migrating")
    stat = task_module(check, "ansible.builtin.stat")
    assert stat["path"] == (
        "{{ agent_tools_home }}/.config/systemd/user/lody-daemon.service"
    ), "the probe must read the unit file the owner's manager would load"
    stop = _block_task("Stop the Lody daemon before migrating its data")
    variables: dict[str, object] = {
        "agent_tools_lody_storage_action": "migrate",
        "agent_tools_lody_daemon_unit_file": {"stat": {"exists": True}},
    }
    assert task_fires(stop, variables) is True, "the stop must run when the unit exists"
    variables["agent_tools_lody_daemon_unit_file"] = {"stat": {"exists": False}}
    assert task_fires(stop, variables) is False, (
        "a missing unit must be skipped rather than fail the module"
    )
    names = _block_names()
    assert names.index(str(check["name"])) < names.index(str(stop["name"])), (
        "the unit must be probed before it is stopped"
    )


def test_the_retired_engine_is_stopped_before_the_in_use_scan() -> None:
    """The engine indexing Lody must not look like an agent to the in-use guard.

    ``codegraph_daemon.yml`` retires this unit, but that entry point is imported
    later in the same play, so without this stop the scan would refuse and name
    a PID the operator has no listed way to end.
    """
    stopped = _block_task("Stop the retired CodeGraph engine before migrating its data")
    module = task_module(stopped, "ansible.builtin.systemd")
    assert (module["name"], module["scope"], module["state"]) == (
        "codegraph-daemon.service",
        "user",
        "stopped",
    ), "the engine must be stopped through the owner's own manager"
    assert stopped["become_user"] == "{{ agent_tools_user }}", "the owner owns the unit"
    assert stopped["environment"] == "{{ lody_owner_user_environment }}", (
        "systemctl --user must address the owner's manager, not root's"
    )
    names = _block_names()
    for earlier in (
        "Check the retired CodeGraph engine unit before migrating",
        "Stop the Lody daemon before migrating its data",
    ):
        assert names.index(earlier) < names.index(str(stopped["name"])), earlier
    assert names.index(str(stopped["name"])) < names.index(
        "Refuse to copy Lody data that is still in use"
    ), "the engine must be stopped before the in-use scan that would list it"


def test_the_operator_provided_parent_is_left_as_found() -> None:
    """Creating a missing storage parent must not re-own an existing one."""
    create = _block_task("Create the missing shared storage parent directory")
    names = _block_names()
    assert names.index("Check the shared storage parent directory") < names.index(
        str(create["name"])
    ), "the parent must be inspected before it is created"
    assert create["when"] == "not agent_tools_lody_storage_parent.stat.exists", (
        "an existing parent's ownership and mode belong to the operator"
    )


@pytest.mark.parametrize(
    ("is_mount_point", "is_root_mounted", "expected"),
    [
        pytest.param(True, False, True, id="foreign-mount"),
        pytest.param(True, True, False, id="storage-root-mounted"),
        pytest.param(False, False, False, id="plain-directory"),
    ],
)
def test_a_foreign_mount_at_the_lody_directory_is_refused(
    is_mount_point: bool, is_root_mounted: bool, expected: bool
) -> None:
    """A mount point that is not the storage root can be neither kept nor moved.

    A mount point cannot be renamed aside, so a migration would stop half way,
    and binding over an empty one would hide it; either way the run refuses
    before touching anything.
    """
    task = _block_task("Refuse to use a Lody directory that carries other storage")
    variables = {
        "agent_tools_lody_mount_query": {"rc": 0 if is_mount_point else 1},
        "agent_tools_lody_root_is_mounted": is_root_mounted,
    }
    assert task_fires(task, variables) is expected, variables
    names = _block_names()
    assert names.index(str(task["name"])) < names.index(
        "Stop the Lody daemon before migrating its data"
    ), "the refusal must precede every mutation"


def test_the_first_difference_keeps_a_path_with_spaces_whole() -> None:
    """The reported difference must name the real path, spaces included.

    Lody worktree paths contain spaces; splitting each itemize line on
    whitespace would report only the last word and send the operator to the
    wrong place before touching the rollback copy.
    """
    facts = task_module(
        _block_task("Record the first difference reported by the comparison"),
        "ansible.builtin.set_fact",
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)
    environment.filters["regex_replace"] = lambda value, pattern, replacement: re.sub(
        pattern, replacement, value
    )
    lines = [
        ".d...p..... ./",
        ">f.st...... project one/worktrees/alpha tree/tracked.txt",
    ]
    rendered = environment.from_string(
        str(facts["agent_tools_lody_migration_first_difference"])
    ).render(agent_tools_lody_migration_diff={"stdout_lines": lines})
    assert rendered.strip() == "project one/worktrees/alpha tree/tracked.txt", (
        f"the first difference must keep its spaces; got {rendered!r}"
    )


@pytest.mark.parametrize(
    ("difference_lines", "expected"),
    [
        pytest.param([], False, id="identical-tree"),
        pytest.param([".d...p..... ./"], False, id="storage-root-metadata-only"),
        pytest.param(
            [">f.st...... repos/project.git/tracked.txt"], True, id="changed-file"
        ),
        pytest.param(
            [".d...p..... ./", "*deleting   repos/project.git/removed.txt"],
            True,
            id="file-only-in-the-pre-migration-copy",
        ),
    ],
)
def test_a_difference_refuses_before_the_rollback_copy_is_removed(
    difference_lines: list[str], expected: bool
) -> None:
    """The comparison's own result must decide whether the rollback copy survives.

    Two row shapes reach the refusal: a changed entry, whose eleven flags end in
    a space, and a ``*deleting`` row for an entry only the pre-migration copy
    still holds. A row for the storage root itself is the one comparison the
    migration intends, and an empty diff is a migration that verified, so both
    must let the run continue. Only the itemized text is supplied: an actual
    rsync run against crafted trees lives in
    ``test_agent_tools_lody_storage_comparison.py``, and this test pins what the
    workflow does with its answer.
    """
    refusal = _block_task(
        "Fail when the migrated data differs from the pre-migration copy"
    )
    variables: dict[str, object] = {
        "agent_tools_lody_storage_action": "migrate",
        "ansible_check_mode": False,
        "agent_tools_lody_migration_diff": {"stdout_lines": difference_lines},
    }
    assert task_fires(refusal, variables) is expected, difference_lines
    names = _block_names()
    assert names.index(str(refusal["name"])) < names.index(
        "Remove the verified pre-migration copy"
    ), "the refusal must precede the deletion that would destroy the only other copy"


def test_the_copy_runs_as_the_owner_outside_root_home() -> None:
    """Root must not read whatever the owner points ``~/.lody`` at.

    The owner controls the source path. Root-run ``rsync`` with a trailing
    slash follows a symlink there, and the ownership pass then gives whatever
    it copied to the owner, so a link into another account's home would copy
    that account's files into the shared root as the owner's data. The owner's
    UID can only read what the owner can already read, and ``rsync`` stops
    with a non-zero status instead of skipping a file it cannot open.

    ``chdir: /`` is required for the same reason as every other owner-run
    task: the child would otherwise inherit root's home, which the account it
    drops to cannot search.
    """
    copy = _block_task("Copy the Lody data into the shared storage root")
    argv = typ.cast("list[str]", task_module(copy, "ansible.builtin.command")["argv"])
    assert argv[:4] == ["runuser", "-u", "{{ agent_tools_user }}", "--"], (
        "the copy must run under the owner, so root never reads the source"
    )
    assert argv[4] == "rsync", argv
    assert task_module(copy, "ansible.builtin.command")["chdir"] == "/", (
        "the child must not inherit root's home"
    )
    assert argv[-2:] == ["{{ lody_mount_point }}/", "{{ lody_storage_root }}/"], (
        "the copy must still read the mount point and write the storage root"
    )
    assert copy["when"] == [MIGRATE, REAL_RUN], copy["name"]


def test_a_linked_lody_path_is_refused_before_the_copy() -> None:
    """A symlinked ``~/.lody`` must be refused before anything is changed.

    The identity read does not follow the mount point, so this test sees the
    link itself rather than its target. The refusal sits with the other
    fail-closed refusals, ahead of the Lody stop and the in-use scan: the
    outcome is already known from the identity read, and a run that stopped
    Lody only to refuse would interrupt every session and then blame a link
    target's processes with ``[lody-storage-in-use]``.

    ``test_agent_tools_lody_storage.py`` pins that the refusal is not limited
    to a migration; this module only pins that the migration's own copy reads
    a path that is not a link.
    """
    refusal = _block_task("Refuse a Lody path that is a link")
    assert refusal["when"] == [
        "agent_tools_lody_identity.results[0].stat.islnk | default(false)",
    ], "the refusal must read the link's own metadata, and nothing else"
    assert "[lody-storage-not-a-directory]" in str(
        task_module(refusal, "ansible.builtin.fail")["msg"]
    ), "the refusal must name its stable failure category"

    identity = _block_task(
        "Read the identity of the Lody directory and the storage root"
    )
    follow = task_module(identity, "ansible.builtin.stat")["follow"]
    assert follow == "{{ item != lody_mount_point }}", (
        "the mount point must be read without following a link, or the test "
        "above would inspect the link's target instead"
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    rendered = [
        environment.from_string(str(follow)).render(
            item=item, lody_mount_point="/home/owner/.lody"
        )
        for item in ("/home/owner/.lody", "/srv/lody")
    ]
    assert rendered == ["False", "True"], (
        f"only the mount point is read without following; got {rendered!r}"
    )

    names = _block_names()
    assert names.index(str(identity["name"])) < names.index(str(refusal["name"])), (
        "the identity must be read before the refusal tests it"
    )
    for mutation in (
        "Stop the Lody daemon before migrating its data",
        "Stop the retired CodeGraph engine before migrating its data",
        "Refuse to copy Lody data that is still in use",
        "Provision the shared storage root for the migration",
        "Copy the Lody data into the shared storage root",
    ):
        assert names.index(str(refusal["name"])) < names.index(mutation), (
            f"the refusal must precede {mutation!r}; a run that mutates and then "
            "refuses has interrupted every session to no purpose"
        )
