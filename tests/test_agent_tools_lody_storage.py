"""Tests for shared Lody storage: the migration plan and its refusals.

``lody_storage.yml`` decides between a handful of outcomes before it touches
anything: leave an existing mount alone, mount the storage root on an empty
directory, migrate under an explicit opt-in, or refuse. The plan tests
evaluate the role's own plan template and refusal conditions over every
combination of inputs against an independent model, so a fail-closed branch
cannot quietly become a guess. The symlink refusal is pinned here as well,
because it protects every plan rather than only the copy.

The mount guard, the storage play's place in ``site.yml`` and the dry-run
exit live beside this module in ``test_agent_tools_lody_storage_mount_guard.py``;
the migration workflow is in ``test_agent_tools_lody_storage_migration.py``,
and the permission and ACL contract in
``test_agent_tools_lody_storage_permissions.py``.
"""

import itertools
import typing as typ

import jinja2
import pytest
from conftest import REPO_ROOT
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

STORAGE_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/lody_storage.yml"
)
PLAN_TASK = "Record the shared Lody storage plan"
REFUSALS = {
    "fail-populated-mount-point": "Refuse to migrate without the explicit opt-in",
    "fail-populated-root": "Refuse to mount over a populated storage root",
    "fail-storage-root-missing": "Refuse to provision a storage root this host was bound to",
}
PARENT_UNMOUNTED_TASK = (
    "Refuse to provision beneath a storage parent that is not mounted"
)
STALE_ASIDE_TASK = "Refuse to continue beside a stale pre-migration copy"
SYMLINK_REFUSAL_TASK = "Refuse a Lody path that is a link"

# `trim_blocks` mirrors Ansible's templar. Without it a block tag that ends a
# line leaves the newline in the output. The result is deliberately not
# stripped below: a plan value that keeps leading whitespace never equals the
# action name its refusal compares with, and stripping here hid exactly that.
_ENVIRONMENT = jinja2.Environment(
    undefined=jinja2.StrictUndefined, autoescape=True, trim_blocks=True
)
_ENVIRONMENT.filters["bool"] = bool


class _PlanInputs(typ.NamedTuple):
    """One combination of the facts the storage plan reads."""

    is_mounted: bool
    is_root_populated: bool
    is_mount_point_populated: bool
    has_bind_entry: bool
    should_migrate: bool


ALL_INPUTS = tuple(
    itertools.starmap(_PlanInputs, itertools.product((False, True), repeat=5))
)


def _variables(inputs: _PlanInputs, action: str = "") -> dict[str, object]:
    """Return the facts the plan template and refusal conditions read."""
    return {
        "agent_tools_lody_root_is_mounted": inputs.is_mounted,
        "agent_tools_lody_storage_root_populated": inputs.is_root_populated,
        "agent_tools_lody_mount_point_populated": inputs.is_mount_point_populated,
        "agent_tools_lody_storage_migrate": inputs.should_migrate,
        "agent_tools_lody_bind_entry_recorded": inputs.has_bind_entry,
        "agent_tools_lody_storage_action": action,
    }


def _role_action(inputs: _PlanInputs) -> str:
    """Render the role's own plan template for *inputs*."""
    facts = task_module(_block_task(PLAN_TASK), "ansible.builtin.set_fact")
    template = str(facts["agent_tools_lody_storage_action"])
    return _ENVIRONMENT.from_string(template).render(_variables(inputs))


def _expected_action(inputs: _PlanInputs) -> str:
    """Model the documented plan: an existing mount wins, data is never guessed."""
    if inputs.is_mounted:
        return "already-mounted"
    if inputs.is_root_populated:
        if inputs.has_bind_entry and not inputs.is_mount_point_populated:
            return "mount-recorded-root"
        return "fail-populated-root"
    if inputs.has_bind_entry:
        return "fail-storage-root-missing"
    if not inputs.is_mount_point_populated:
        return "mount-empty"
    return "migrate" if inputs.should_migrate else "fail-populated-mount-point"


@pytest.mark.parametrize(
    "inputs",
    ALL_INPUTS,
    ids=lambda inputs: (
        "-".join(name for name, value in inputs._asdict().items() if value) or "nothing"
    ),
)
def test_plan_matches_the_fail_closed_model(inputs: _PlanInputs) -> None:
    """The plan must pick the documented action for every combination.

    A populated storage root that is not the mount refuses even under the
    opt-in, because the role cannot tell which copy is authoritative.
    """
    assert _role_action(inputs) == _expected_action(inputs), inputs


def test_an_unmounted_storage_parent_is_refused_and_an_absent_one_is_not() -> None:
    """Only a parent that /etc/fstab declares is expected to be mounted.

    The role creates a missing parent on purpose, so a plain directory on the
    root filesystem must still be provisioned. A parent with an fstab entry
    that is not a mount point is a filesystem that did not mount, and anything
    written below it would be hidden once the filesystem does.
    """
    task = _block_task(PARENT_UNMOUNTED_TASK)

    def fires(parent_entry_rc: int, parent_mount_rc: int) -> bool:
        """Return whether the refusal fires for those two probe results."""
        return task_fires(
            task,
            {
                "agent_tools_lody_fstab_entries": {
                    "results": [{"rc": 1}, {"rc": parent_entry_rc}]
                },
                "agent_tools_lody_parent_mount": {"rc": parent_mount_rc},
            },
        )

    assert not fires(1, 1), "a plain directory parent must still be provisioned"
    assert not fires(1, 0), "a mount point with no fstab entry is not this shape"
    assert not fires(0, 0), "a declared parent that is mounted is healthy"
    assert fires(0, 1), "a declared but unmounted parent must be refused"


def test_the_unmounted_parent_refusal_precedes_every_write() -> None:
    """Nothing below the parent is created before the mount state is known."""
    names = _block_names()
    assert names.index(PARENT_UNMOUNTED_TASK) < names.index(
        "Create the missing shared storage parent directory"
    ), "the parent must not be created before its mount state is known"
    assert names.index(PARENT_UNMOUNTED_TASK) < names.index(PLAN_TASK), (
        "the refusal must run before the plan decides anything"
    )


@pytest.mark.parametrize("inputs", ALL_INPUTS)
def test_each_refusal_fires_exactly_for_its_action(inputs: _PlanInputs) -> None:
    """Each refusal must fire for its own plan action and for no other."""
    action = _expected_action(inputs)
    for refused_action, task_name in REFUSALS.items():
        fired = task_fires(_block_task(task_name), _variables(inputs, action))
        assert fired is (action == refused_action), (inputs, task_name)


@pytest.mark.parametrize("is_aside_present", [False, True])
def test_stale_rollback_copy_blocks_every_plan(is_aside_present: bool) -> None:
    """A leftover rollback copy stops every run until an operator resolves it.

    A run that failed after mounting but before verification leaves the copy
    behind; reading the mount as ``already-mounted`` would accept a migration
    that was never verified, so the refusal does not depend on the plan.
    """
    task = _block_task(STALE_ASIDE_TASK)
    probe = _block_task("Inspect the pre-migration copy path")
    assert "when" not in probe, "the rollback copy must be inspected on every run"
    for action in ("migrate", "already-mounted", "mount-empty"):
        variables = {
            "agent_tools_lody_storage_action": action,
            "agent_tools_lody_aside": {"stat": {"exists": is_aside_present}},
        }
        assert task_fires(task, variables) is is_aside_present, (
            action,
            is_aside_present,
        )


def test_a_linked_lody_path_is_refused_on_every_plan() -> None:
    """A link at ``~/.lody`` is refused whatever the plan, before any mutation.

    Root acts on that path for every plan, not only a migration, and two
    actions follow a link: ``find`` reports the target's entries, so an empty
    root-owned target reads as an empty mount point, and ``ansible.builtin.file``
    with its default ``follow: true`` re-modes that target. The refusal
    therefore must not depend on which action the plan chose.
    """
    task = _block_task(SYMLINK_REFUSAL_TASK)
    clauses = task["when"] if isinstance(task["when"], list) else [task["when"]]
    assert not any("agent_tools_lody_storage_action" in str(c) for c in clauses), (
        f"the refusal must not be gated on the plan; got {clauses!r}"
    )
    actions = sorted({*(_expected_action(inputs) for inputs in ALL_INPUTS), *REFUSALS})
    for action in actions:
        for is_link in (False, True):
            variables = {
                "agent_tools_lody_storage_action": action,
                "agent_tools_lody_identity": {
                    "results": [{"stat": {"islnk": is_link}}]
                },
            }
            assert task_fires(task, variables) is is_link, (action, is_link)


def test_the_mount_point_is_never_re_moded_through_a_link() -> None:
    """The mount-point task must report a link rather than follow it.

    ``ansible.builtin.file`` follows a top-level symlink by default, so a link
    the owner planted at a root-owned directory would have that target re-moded
    ``owner:lody 0700`` -- writable by the owner -- before the bind mount
    landed there and repeated on every boot. ``follow: false`` makes the task
    refuse the link instead. An absent path is still created as a real
    directory, so an ordinary first converge is unaffected.
    """
    module = task_module(
        _block_task("Create the owner's Lody mount point"), "ansible.builtin.file"
    )
    assert module["follow"] is False, "the mount point must not be re-moded in place"


def test_refusals_precede_every_mutation() -> None:
    """No task that stops Lody or moves data may run before the refusals."""
    names = _block_names()
    first_mutation = names.index("Stop the Lody daemon before migrating its data")
    for task_name in (*REFUSALS.values(), STALE_ASIDE_TASK, SYMLINK_REFUSAL_TASK):
        assert names.index(task_name) < first_mutation, task_name
