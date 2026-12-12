"""Contract tests for the Lody migration's permissions and ACLs.

``lody_storage.yml`` copies a populated ``~/.lody`` onto a group-shared storage
root. These tests pin the permission contract that keeps the copy readable by
the CodeGraph engine and unmodifiable by it: the copy takes the shared group
without gaining group write, the inherited ACL stays read-only, the ACL probe
can refuse, and the owner-executed setgid pass runs for a group member only.
The migration workflow itself is covered beside this module in
``test_agent_tools_lody_storage_migration.py``.
"""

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
from test_yaml_task_utils import task_module

# Every recursive pass over the copied tree runs as the owner, so a path
# swapped for a symlink during its walk can only redirect the change to an
# inode the owner already controls. Spelled out here in full so a future edit
# that quietly drops ``runuser`` fails the contract.
_OWNER_EXECUTED_SETGID_ARGV = [
    "runuser",
    "-u",
    "{{ agent_tools_user }}",
    "--",
    "find",
    "{{ lody_storage_root }}",
    "-type",
    "d",
    "-exec",
    "chmod",
    "g+s",
    "{}",
    "+",
]

# The copied tree is made the owner's first, as root, because every pass after
# it refuses an entry it does not own. `rsync --archive` already copies the
# source root's ownership, so this is the one recursive task that cannot run as
# the owner and the only one whose argv does not start with ``runuser``.
_OWNERSHIP_PASS_ARGV = [
    "chown",
    "--recursive",
    "--no-dereference",
    "{{ agent_tools_user }}",
    "{{ lody_storage_root }}",
]

# The recursive passes over the copied tree, in the order they must run: the
# ownership pass, then the setgid pass, the group change, the group-write
# removal, and the three ACL passes. Each after the first runs as the owner.
_OWNER_EXECUTED_RECURSIVE_ARGVS = {
    "Give the copied Lody tree the shared group": [
        "runuser",
        "-u",
        "{{ agent_tools_user }}",
        "--",
        "chgrp",
        "--recursive",
        "--no-dereference",
        "{{ lody_engine_group }}",
        "{{ lody_storage_root }}",
    ],
    "Remove group write from the copied Lody tree": [
        "runuser",
        "-u",
        "{{ agent_tools_user }}",
        "--",
        "chmod",
        "--recursive",
        "g-w",
        "{{ lody_storage_root }}",
    ],
}

_RECURSIVE_ACL_TASKS = (
    "Grant the engine read access across the copied tree",
    "Grant the engine read access in the copied tree's default ACL",
    "Keep the copied tree's inherited owning-group entry read-only",
)


def test_migrated_tree_takes_the_shared_group_before_its_acl() -> None:
    """Copied entries must carry the shared group the launcher checks for.

    ``rsync --archive`` keeps the owner's group, and the storage root's setgid
    bit only reaches entries created after the mount, so without these tasks
    every migrated worktree would be refused as unreadable.
    """
    names = _block_names()
    chgrp = _block_task("Give the copied Lody tree the shared group")
    setgid = _block_task("Make every copied directory pass the shared group on")
    assert (
        task_module(chgrp, "ansible.builtin.command")["argv"]
        == (
            _OWNER_EXECUTED_RECURSIVE_ARGVS[
                "Give the copied Lody tree the shared group"
            ]
        )
    ), "the whole copied tree must take the shared group without following links"
    assert (
        typ.cast("list[str]", task_module(setgid, "ansible.builtin.command")["argv"])
        == _OWNER_EXECUTED_SETGID_ARGV
    ), (
        "copied directories must hand the shared group to new entries, and the "
        "pass must run as the owner so a swapped path cannot redirect root's chmod"
    )
    copy = names.index("Copy the Lody data into the shared storage root")
    acl = names.index("Grant the engine read access across the copied tree")
    for task in (chgrp, setgid):
        assert copy < names.index(str(task["name"])) < acl, task["name"]
        assert task["when"] == [MIGRATE, REAL_RUN], task["name"]


def test_the_owner_must_belong_to_the_shared_group_before_the_setgid_pass() -> None:
    """The owner-executed setgid pass needs a member, or the kernel drops the bit.

    ``chmod g+s`` succeeds silently for a caller outside the group, so without
    this precondition the migration would verify its data and delete the
    rollback copy while every directory handed nothing on.
    """
    refusal_name = "Refuse to migrate while the owner is outside the shared Lody group"
    refusal = _block_task(refusal_name)
    assert refusal["when"] == [
        MIGRATE,
        "not agent_tools_lody_owner_is_engine_group_member | bool",
    ], "the refusal must fire on a real migration where the owner is not a member"
    membership = task_module(
        _block_task("Record whether the owner belongs to the shared Lody group"),
        "ansible.builtin.set_fact",
    )
    rendered = str(membership["agent_tools_lody_owner_is_engine_group_member"])
    assert "getent_group[lody_engine_group][2]" in rendered, (
        "membership must come from the group database's member list"
    )
    assert "[2]" in rendered and "int ==" in rendered, (
        "an owner whose primary group is the shared one is a member too; the "
        "primary GID is index 2 of a getent passwd entry, while index 3 is GECOS"
    )
    names = _block_names()
    recorded = names.index("Record whether the owner belongs to the shared Lody group")
    refused = names.index(refusal_name)
    assert recorded < refused, "the fact must be recorded before it is tested"
    assert refused < names.index("Copy the Lody data into the shared storage root"), (
        "the refusal must precede the copy"
    )


# The group is GID 3000 throughout, so a case's `owner_gid` states the relation
# under test rather than being incidental.
@pytest.mark.parametrize(
    ("member_csv", "owner_gid", "expected"),
    [
        pytest.param("", "3000", True, id="primary-group"),
        pytest.param("alice,other", "1000", True, id="member-list"),
        pytest.param("other", "1000", False, id="neither"),
        pytest.param("", "1000", False, id="primary-group-is-another"),
    ],
)
def test_membership_reads_the_primary_gid_not_the_gecos_field(
    member_csv: str, owner_gid: str, expected: bool
) -> None:
    """A member found only through their primary GID must still count.

    ``getent`` stores a passwd entry as ``[password, uid, gid, gecos, home,
    shell]``, so the primary GID is index 2 and index 3 is a free-text comment.
    Reading the comment compares zero with the group's GID and refuses a
    migration the kernel would have honoured.
    """
    membership = task_module(
        _block_task("Record whether the owner belongs to the shared Lody group"),
        "ansible.builtin.set_fact",
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)
    environment.filters["int"] = int
    rendered = environment.from_string(
        str(membership["agent_tools_lody_owner_is_engine_group_member"])
    ).render(
        agent_tools_user="alice",
        lody_engine_group="lody",
        ansible_facts={
            "getent_group": {"lody": ["x", "3000", member_csv]},
            "getent_passwd": {
                "alice": [
                    "x",
                    "1000",
                    owner_gid,
                    "Alice,,,",
                    "/home/alice",
                    "/bin/bash",
                ]
            },
        },
    )
    assert rendered.strip() == ("True" if expected else "False"), rendered


def test_acl_probe_failure_reaches_its_refusal() -> None:
    """A filesystem without ACLs must stop the run before any copy.

    ``failed_when: false`` would record the probe as successful, so the
    refusal's ``is failed`` test could never fire.
    """
    probe = _block_task("Probe POSIX ACL support on the storage parent filesystem")
    refusal = _block_task("Fail when the storage parent cannot carry the required ACL")
    assert "failed_when" not in probe, "the probe must keep its real failed state"
    assert probe["ignore_errors"] is True, "the probe must not stop the play itself"
    assert refusal["when"] == "agent_tools_lody_acl_probe_result is failed", (
        "the refusal must read the probe's real outcome"
    )
    names = _block_names()
    assert names.index("Remove the ACL probe file") < names.index(
        str(refusal["name"])
    ), "a refused parent must be left without the probe file"


def test_acl_probe_skips_a_dry_run_on_a_fresh_host() -> None:
    """Check mode must not try to probe inside a parent it only pretended to make.

    The probe file, the probe and its cleanup all key off the temporary file
    actually existing, so a skipped probe cannot fail its followers.
    """
    create = _block_task("Create an ACL probe file on the storage parent")
    assert create["when"] == (
        "not (ansible_check_mode and not agent_tools_lody_storage_parent.stat.exists)"
    ), "the probe file needs a real parent directory"
    for name in (
        "Probe POSIX ACL support on the storage parent filesystem",
        "Remove the ACL probe file",
    ):
        assert _block_task(name)["when"] == (
            "agent_tools_lody_acl_probe.path is defined"
        ), f"{name!r} must follow only a probe file that exists"


_COMMAND_MODULE = "ansible.builtin.command"
_ACL_MODULE = "ansible.posix.acl"


def _argv(task: dict[str, object]) -> list[str]:
    """Return a command task's argv, empty when it has none."""
    match task.get(_COMMAND_MODULE):
        case {"argv": list() as argv}:
            return typ.cast("list[str]", argv)
        case _:
            return []


def _is_recursive_pass(task: dict[str, object]) -> bool:
    """Return whether *task* walks the whole copied tree.

    A command is recursive when its argv asks ``chown``, ``chgrp`` or
    ``chmod`` for ``--recursive`` or hands ``find`` an ``-exec``; the ACL
    module spells the same intent ``recursive: true``. Derived from the task
    rather than from the documented lists, so a pass that drops or gains a
    recursive flag is noticed instead of both sides moving together.
    """
    match task.get(_ACL_MODULE):
        case {"recursive": True}:
            is_acl_recursive = True
        case _:
            is_acl_recursive = False
    argv = _argv(task)
    return "--recursive" in argv or "-exec" in argv or is_acl_recursive


def _discovered_recursive_passes() -> set[str]:
    """Return every recursive pass over the copy, the ownership pass included."""
    copy = "Copy the Lody data into the shared storage root"
    names = _block_names()
    return {
        name
        for name in names[names.index(copy) + 1 :]
        if _is_recursive_pass(_block_task(name))
    }


def test_every_recursive_pass_after_the_ownership_pass_runs_as_the_owner() -> None:
    """Only the ownership pass may run as root; every later one runs as the owner.

    The copy is made the owner's first, so an owner-run ``chmod`` or
    ``setfacl`` reaches every entry the migration created and refuses any entry
    some other process slipped in. A root-run pass would instead succeed on that
    entry, absorbing it into the migration with a group and mode the operator
    never chose -- and, while walking, following whatever that entry named.

    ``ansible.posix.acl`` expresses the owner through ``become``/``become_user``
    and a command through ``runuser``; both spellings are accepted, because the
    module cannot be wrapped in ``runuser``. Each pass keeps the migrate and
    real-run guards, and the ownership pass must come before all of them.

    Every recursive ACL pass also sets ``follow: false``. The module defaults it
    to true and then omits ``--physical``, so ``setfacl`` applies the ACL to the
    command-line path with a path-based ``setxattr`` that follows a link placed
    there after the copy. With ``--physical`` it opens the root with
    ``O_NOFOLLOW`` and reaches each descendant through a directory descriptor,
    applying the ACL with ``lsetxattr`` on ``/proc/self/fd/<dirfd>/<name>``.
    """
    names = _block_names()
    ownership = _block_task("Give the copied Lody tree to its owner")
    assert task_module(ownership, "ansible.builtin.command")["argv"] == (
        _OWNERSHIP_PASS_ARGV
    ), "the tree must be given to its owner before a pass refuses a foreign entry"
    assert ownership["when"] == [MIGRATE, REAL_RUN], ownership["name"]
    owned_at = names.index(str(ownership["name"]))

    setgid_name = "Make every copied directory pass the shared group on"
    expected_argvs = {setgid_name: _OWNER_EXECUTED_SETGID_ARGV}
    expected_argvs.update(_OWNER_EXECUTED_RECURSIVE_ARGVS)
    owner_run = set(expected_argvs) | set(_RECURSIVE_ACL_TASKS)
    assert _discovered_recursive_passes() == owner_run | {str(ownership["name"])}, (
        "every pass that walks the copied tree must be accounted for here, and "
        "no listed task may stop being recursive"
    )

    recursive = {name: _block_task(name) for name in owner_run}
    for name in recursive:
        assert names.index(name) > owned_at, (
            f"{name!r} must run after the tree is given to its owner"
        )

    for name, task in recursive.items():
        assert task["when"] == [MIGRATE, REAL_RUN], name
        if name in expected_argvs:
            assert _argv(task) == expected_argvs[name], (
                f"{name!r} must prepend runuser so the pass cannot redirect root"
            )
        else:
            assert (task.get("become"), task.get("become_user")) == (
                True,
                "{{ agent_tools_user }}",
            ), f"{name!r} must become the owner"
            acl = task_module(task, "ansible.posix.acl")
            assert acl["recursive"] is True, name
            assert acl.get("follow") is False, (
                f"{name!r} must pass --physical so setfacl cannot follow a link "
                "placed at the command-line path"
            )


def test_the_shared_group_never_gains_write() -> None:
    """The engine is in the shared group, so that group must stay read-only.

    The root and mount point drop group write, migrated entries lose the group
    write they carried from a umask-002 owner, and the inherited owning-group
    entry is pinned read-only so later entries cannot regain it.
    """
    for name in (
        "Provision the shared storage root for the migration",
        "Create the owner's Lody mount point",
    ):
        mode = task_module(_block_task(name), "ansible.builtin.file")["mode"]
        assert mode == "0700", f"{name!r} must keep the catalogue private; got {mode}"
    repository_anchor = _block_task("Provision the shared Lody repository anchor")
    assert task_module(repository_anchor, "ansible.builtin.file")["mode"] == "2750", (
        "repository anchor must retain setgid and deny engine writes"
    )
    strip = _block_task("Remove group write from the copied Lody tree")
    assert (
        task_module(strip, "ansible.builtin.command")["argv"]
        == (
            _OWNER_EXECUTED_RECURSIVE_ARGVS[
                "Remove group write from the copied Lody tree"
            ]
        )
    ), "the copied tree must lose group write, as the owner"
    names = _block_names()
    assert (
        names.index("Give the copied Lody tree the shared group")
        < names.index(str(strip["name"]))
        < names.index("Grant the engine read access across the copied tree")
    ), "group write must go after the chgrp and before the ACL"
    for name, is_recursive in (
        ("Keep the copied tree's inherited owning-group entry read-only", True),
        ("Keep the storage root's inherited owning-group entry read-only", False),
    ):
        acl = task_module(_block_task(name), "ansible.posix.acl")
        assert (acl["etype"], acl["entity"], acl["permissions"]) == (
            "group",
            "",
            "rX",
        ), f"{name!r} must pin the owning-group default entry read-only"
        assert acl["default"] is True, f"{name!r} must set the default ACL"
        assert acl.get("recursive", False) is is_recursive, name
