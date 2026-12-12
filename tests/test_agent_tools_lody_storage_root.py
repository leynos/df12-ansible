"""Contract tests for the shared storage root's provisioning.

``lody_storage.yml`` creates the shared storage root for the owner before it
copies anything into it, and gates the root-level ACL tasks on whether the path
actually exists. These tests pin both, including the check-mode case that a
change-derived guard would get wrong. The migration workflow itself is covered
beside this module in ``test_agent_tools_lody_storage_migration.py``.
"""

import json
import os
import pathlib

import jinja2
import yaml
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
from role_harness import (
    FailedRoleResult,
    RoleFailureKind,
    RoleHarness,
    RoleHarnessConfig,
)
from test_yaml_task_utils import task_fires, task_module

# The recursive ACL passes over the copied tree. They run on a migrating real
# run only, which is a different gate from the root-level ones: the root is
# provisioned for every plan, so only its ACLs have a check-mode case.
_RECURSIVE_ACL_TASKS = (
    "Grant the engine read access across the copied tree",
    "Grant the engine read access in the copied tree's default ACL",
    "Keep the copied tree's inherited owning-group entry read-only",
)


def test_the_storage_root_exists_for_the_owner_before_the_copy() -> None:
    """The owner-run copy needs a root it already owns.

    ``--archive`` reproduces the source root's ownership on the destination
    root, which a non-root receiver can only set on a directory it owns.
    """
    names = _block_names()
    assert names.index(
        "Provision the shared storage root for the migration"
    ) < names.index("Copy the Lody data into the shared storage root"), (
        "a migrating run must create and own the root before the copy"
    )


def test_the_root_mode_survives_the_copy() -> None:
    """The copy must not leave the storage root as `~/.lody` happens to be.

    `rsync --archive` carries the source root's own attributes onto the
    destination root, so the provisioned `0700` becomes the owner's `0775` and
    the root is published world-readable. The passes after the copy change one
    bit class each and cannot restore it, so the role reasserts the whole mode
    itself. Without this the first later run reports the root as changed, which
    is where the scenario's idempotence stage failed.
    """
    copy = "Copy the Lody data into the shared storage root"
    restore = _block_task(
        "Restore the storage root's ownership and mode after the copy"
    )
    module = task_module(restore, "ansible.builtin.file")
    assert (module["path"], module["state"]) == (
        "{{ lody_storage_root }}",
        "directory",
    ), "only the storage root is named; the copied entries keep their own modes"
    assert (module["owner"], module["group"], module["mode"]) == (
        "{{ agent_tools_user }}",
        "{{ lody_engine_group }}",
        "0700",
    ), "the restore must reassert exactly what the provisioning task set"
    assert restore["when"] == [MIGRATE, REAL_RUN], (
        "only a migration copies over the root"
    )
    names = _block_names()
    assert names.index(copy) < names.index(str(restore["name"])), (
        "the restore must follow the copy that undoes the provisioning"
    )
    for later in (
        "Remove group write from the copied Lody tree",
        "Make every copied directory pass the shared group on",
    ):
        assert names.index(str(restore["name"])) < names.index(later), (
            "the narrow mode must be in place before the passes that assume it"
        )


def test_only_a_dry_run_without_a_root_suppresses_the_root_acl() -> None:
    """The ACL tasks must run on every real run, and only skip a missing root.

    ``ansible.posix.acl`` fails on a path that does not exist, even in check
    mode, while check mode only reports the storage root it would create and
    copies nothing into it. Change results cannot express that: both
    provisioning arms are skipped in check mode, and a skipped result reports
    ``changed: false``, so a change-derived flag runs the ACL tasks at a path
    that is not there. On a real run the root exists by the time they run, so
    suppressing them there would leave a first ``mount-empty`` converge without
    the engine's ACL and make the second converge report a change.
    """
    pending = "not agent_tools_lody_storage_root_pending | bool"
    migrate = _block_task("Provision the shared storage root for the migration")
    other = _block_task("Provision the shared storage root for every other plan")
    fact = _block_task("Record whether this run would create the shared storage root")
    assert migrate["when"] == [MIGRATE, REAL_RUN], (
        "a migrating real run creates the root before the owner-run copy"
    )
    assert other["when"] == [
        "agent_tools_lody_storage_action != 'migrate'",
        REAL_RUN,
    ], "every other plan provisions outside a migration, on a real run"

    rendered = str(
        task_module(fact, "ansible.builtin.set_fact")[
            "agent_tools_lody_storage_root_pending"
        ]
    )
    assert "ansible_check_mode" in rendered, (
        "only a dry run may skip the ACL tasks, because only a dry run leaves "
        "the root uncreated"
    )
    assert "results[1].stat.exists" in rendered, (
        "the skip must follow the storage root's own existence, not the "
        "change results of two tasks check mode skips"
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)
    for check_mode, root_exists, expected in (
        (False, False, False),
        (False, True, False),
        (True, False, True),
        (True, True, False),
    ):
        outcome = environment.from_string(rendered).render(
            ansible_check_mode=check_mode,
            agent_tools_lody_identity={
                "results": [
                    {"stat": {"exists": True}},
                    {"stat": {"exists": root_exists}},
                ]
            },
        )
        assert outcome.strip() == ("True" if expected else "False"), (
            f"check_mode={check_mode} root_exists={root_exists} produced "
            f"{outcome.strip()!r}; a real run must never be suppressed and a "
            "dry run must be suppressed exactly when it created nothing"
        )

    names = _block_names()
    assert names.index(str(fact["name"])) < names.index(
        "Grant inherited read access on the shared storage root"
    ), "the fact must be recorded before the ACL tasks test it"
    for name in (
        "Grant inherited read access on the shared storage root",
        "Keep the storage root's inherited owning-group entry read-only",
    ):
        assert _block_task(name)["when"] == pending, name
    for name in _RECURSIVE_ACL_TASKS:
        assert _block_task(name)["when"] == [MIGRATE, REAL_RUN], name


def test_catalogue_root_and_repository_anchor_have_separate_modes() -> None:
    """Lody may chmod its catalogue parent without narrowing repositories."""
    names = _block_names()
    root = _block_task("Keep the catalogue directory private after ACL provisioning")
    anchor = _block_task("Provision the shared Lody repository anchor")
    assert task_module(root, "ansible.builtin.file")["mode"] == "0700", (
        "the catalogue root must stay private after provisioning"
    )
    assert task_module(anchor, "ansible.builtin.file")["mode"] == "2750", (
        "the repository anchor must retain its shared group and setgid bit"
    )
    assert names.index("Remove the verified pre-migration copy") < names.index(
        str(anchor["name"])
    ), "a generated anchor must not appear before the strict cutover comparison"
    assert names.index(
        "Keep the copied tree's inherited owning-group entry read-only"
    ) < names.index(
        "Keep the catalogue directory private after recursive migration passes"
    ), "recursive ACL work must finish before the catalogue is made private"
    assert names.index(
        "Keep the storage root's inherited owning-group entry read-only"
    ) < names.index(str(root["name"])), (
        "the final private mode must follow inherited ACL provisioning"
    )
    assert "Grant the engine read access on the shared storage root" not in names, (
        "a recurring root access ACL could reopen the catalogue mask"
    )
    for task_name in (
        "Grant inherited read access under the repository anchor",
        "Keep the repository anchor's inherited owning group read-only",
    ):
        acl = task_module(_block_task(task_name), "ansible.posix.acl")
        assert acl["path"] == "{{ lody_storage_root }}/repos", (
            f"{task_name} must target the repository anchor, not its parent"
        )
        assert acl["default"] is True, (
            f"{task_name} must grant future repositories inherited access"
        )
        assert acl["permissions"] == "rX", (
            f"{task_name} must inherit read and search without engine write"
        )


def test_repository_anchor_acls_skip_only_a_missing_check_mode_path() -> None:
    """A predicted anchor creation cannot feed ACL modules in check mode."""
    acl_names = (
        "Grant inherited read access under the repository anchor",
        "Keep the repository anchor's inherited owning group read-only",
    )
    for check_mode, root_exists, anchor_exists, should_run_acl in (
        (False, False, False, True),
        (False, True, False, True),
        (True, False, False, False),
        (True, True, False, False),
        (True, True, True, True),
    ):
        root_pending = check_mode and not root_exists
        anchor_pending = check_mode and not anchor_exists
        variables = {
            "agent_tools_lody_storage_root_pending": root_pending,
            "agent_tools_lody_repository_anchor_pending": anchor_pending,
        }
        for name in acl_names:
            assert task_fires(_block_task(name), variables) is should_run_acl, (
                f"{name}: check={check_mode} root={root_exists} "
                f"repos={anchor_exists} must run={should_run_acl}"
            )

    fact = _block_task("Record whether this run would create the repository anchor")
    expression = str(
        task_module(fact, "ansible.builtin.set_fact")[
            "agent_tools_lody_repository_anchor_pending"
        ]
    )
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True)
    for check_mode, root_exists, anchor_exists, expected in (
        (False, False, False, False),
        (False, True, False, False),
        (True, False, False, True),
        (True, True, False, True),
        (True, True, True, False),
    ):
        identity = (
            {"stat": {"exists": anchor_exists}} if root_exists else {"skipped": True}
        )
        actual = environment.from_string(expression).render(
            ansible_check_mode=check_mode,
            agent_tools_lody_storage_root_pending=check_mode and not root_exists,
            agent_tools_lody_repository_anchor_identity=identity,
        )
        assert actual.strip() == str(expected), (
            f"check={check_mode} root={root_exists} repos={anchor_exists} "
            f"produced {actual.strip()!r}, expected {expected}"
        )


def test_repository_anchor_symlink_refuses_without_touching_target(
    tmp_path: pathlib.Path,
) -> None:
    """Run the role's anchor task against a link to owner-private material."""
    storage = tmp_path / "lody"
    storage.mkdir()
    target = tmp_path / "private"
    target.mkdir(mode=0o700)
    marker = target / "secret.txt"
    marker.write_text("owner-private\n", encoding="utf-8")
    (storage / "repos").symlink_to(target, target_is_directory=True)
    before = target.stat()
    task_name = "Provision the shared Lody repository anchor"
    collections = tmp_path / "ansible_collections"
    role_tasks = collections / "anchor_tests/contracts/roles/symlink/tasks"
    role_tasks.mkdir(parents=True)
    (role_tasks / "main.yml").write_text(
        yaml.safe_dump([_block_task(task_name)]), encoding="utf-8"
    )
    harness = RoleHarness(
        tmp_path / "runner",
        "anchor_tests.contracts.symlink",
        config=RoleHarnessConfig(repo_root=tmp_path, collections_path=collections),
    )
    result = harness.converge({
        "lody_storage_root": str(storage),
        "agent_tools_user": str(os.getuid()),
        "lody_engine_group": str(os.getegid()),
        "agent_tools_lody_storage_root_pending": False,
    })
    assert isinstance(result, FailedRoleResult), result
    assert result.failed_count == 1, result
    assert any(
        reason.kind is RoleFailureKind.TASK_FAILURES
        for reason in result.failure_reasons
    ), result
    # #413 tracks a typed event API; these existing runner artifacts identify
    # the named task's refusal until the harness exposes that result directly.
    events = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in (tmp_path / "runner/_runner/artifacts").glob("*/job_events/*.json")
    ]
    failures = [
        event
        for event in events
        if event.get("event") == "runner_on_failed"
        and event.get("event_data", {}).get("task") == task_name
    ]
    assert len(failures) == 1, f"expected the anchor task to refuse: {events!r}"
    message = str(failures[0]["event_data"]["res"].get("msg", ""))
    assert "already exists as a link" in message, message
    assert str(storage / "repos") in message, message
    assert (storage / "repos").is_symlink(), (
        "the refused anchor must remain a symlink for operator inspection"
    )
    assert marker.read_text(encoding="utf-8") == "owner-private\n", (
        "anchor refusal must not read or replace the private symlink target"
    )
    assert target.stat().st_ino == before.st_ino, (
        "anchor refusal must not replace the private target inode"
    )
    assert target.stat().st_mode == before.st_mode, (
        "anchor refusal must not change the private target's mode"
    )
