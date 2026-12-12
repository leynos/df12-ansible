"""Regression tests for the user Ansible role.

Validates the owner user's supplementary group contract. The ``packages`` role
installs ``mock``, which refuses to build for users outside its own group, so
the owner user must be granted that membership without discarding any group the
host already assigned. Tests parse the task YAML structurally so failures point
at the offending module parameter rather than at incidental file content.
"""

import typing as typ
from pathlib import Path

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st
from jinja2.nativetypes import NativeEnvironment
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = REPO_ROOT / "Makefile"
USER_TASKS = (
    REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/user/tasks/main.yml"
)
USER_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/user/defaults/main.yml"
)
USER_MOLECULE_ROOT = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/user/molecule/rocky10"
)
USER_MOLECULE_VERIFY = USER_MOLECULE_ROOT / "verify.yml"

# POSIX group names: an initial letter or underscore, then letters, digits,
# hyphens, and underscores. Bounded so shrinking stays cheap.
GROUP_NAMES = st.from_regex(r"[a-z_][a-z0-9_-]{0,15}", fullmatch=True)
GROUP_SETS = st.frozensets(GROUP_NAMES, max_size=8)


@pytest.fixture(scope="module")
def user_tasks_cache() -> list[YamlTask]:
    """Return the parsed user task list, loaded once per test module."""
    return load_yaml_tasks(USER_TASKS)


@pytest.fixture(scope="module")
def user_defaults() -> dict[str, object]:
    """Return the parsed user role defaults."""
    return load_yaml_mapping(USER_DEFAULTS)


def _owner_user_task(tasks: list[YamlTask]) -> dict[str, object]:
    """Return the ``ansible.builtin.user`` parameters creating the owner user."""
    task = find_yaml_task(tasks, "Create owner user")
    user_config = task.get("ansible.builtin.user")
    assert isinstance(user_config, dict), (
        "owner user task must use ansible.builtin.user"
    )
    return typ.cast("dict[str, object]", user_config)


def test_owner_user_receives_supplementary_groups(
    user_tasks_cache: list[YamlTask],
) -> None:
    """Ensure the owner user is granted the role's supplementary groups.

    A real run requests every configured group. A dry run requests only the
    groups that already exist, because earlier plays cannot create the rest in
    check mode and the ``user`` module refuses a missing group even there.
    """
    user_config = _owner_user_task(user_tasks_cache)
    template = NativeEnvironment().from_string(str(user_config.get("groups")))
    requested = ["mock", "lody"]
    existing = {"mock": ["x", "135", ""]}

    real_run = template.render(
        user_supplementary_groups=requested, ansible_check_mode=False
    )
    dry_run = template.render(
        user_supplementary_groups=requested,
        ansible_check_mode=True,
        ansible_facts={"getent_group": existing},
    )

    assert real_run == requested, "a real run must request every configured group"
    assert dry_run == ["mock"], (
        f"a dry run must request only existing groups; got {dry_run!r}"
    )


def test_owner_user_appends_rather_than_replaces_groups(
    user_tasks_cache: list[YamlTask],
) -> None:
    """Ensure existing host group membership survives a converge.

    Without ``append``, Ansible replaces the user's supplementary groups with
    the requested list, silently revoking any membership granted elsewhere.
    """
    user_config = _owner_user_task(user_tasks_cache)

    assert user_config.get("append") is True, (
        "owner user task must append supplementary groups, not replace them"
    )


def _converged_supplementary_groups(
    existing: frozenset[str],
    requested: frozenset[str],
    *,
    append: bool,
) -> frozenset[str]:
    """Model ``ansible.builtin.user`` group resolution as an unordered set."""
    return existing | requested if append else requested


@given(existing=GROUP_SETS, requested=GROUP_SETS)
def test_appending_preserves_and_adds_supplementary_groups(
    existing: frozenset[str],
    requested: frozenset[str],
) -> None:
    """Verify appending never revokes a group and always grants the requested.

    The role cannot know which groups an operator granted a host out of band,
    so the convergence must be purely additive for any starting state.
    """
    resolved = _converged_supplementary_groups(existing, requested, append=True)

    assert existing <= resolved, f"appending revoked {sorted(existing - resolved)}"
    assert requested <= resolved, f"appending omitted {sorted(requested - resolved)}"
    assert resolved == existing | requested, (
        f"appending must resolve to existing and requested groups, got {resolved!r}"
    )


@given(existing=GROUP_SETS, requested=GROUP_SETS)
def test_replacing_revokes_groups_the_host_already_granted(
    existing: frozenset[str],
    requested: frozenset[str],
) -> None:
    """Verify dropping ``append`` loses memberships, motivating the invariant.

    Without this contrast the preservation property would hold trivially of any
    union, and a regression that removed ``append`` would go unnoticed.
    """
    resolved = _converged_supplementary_groups(existing, requested, append=False)

    assert resolved == requested, (
        f"replacing groups must resolve only requested groups, got {resolved!r}"
    )
    assert existing - requested == existing - resolved, (
        "replacing must remove exactly existing groups absent from requested; "
        f"existing={existing!r}, requested={requested!r}, resolved={resolved!r}"
    )


@given(existing=GROUP_SETS)
def test_mock_membership_survives_any_prior_group_state(
    user_defaults: dict[str, object],
    existing: frozenset[str],
) -> None:
    """Verify the role's own default grants mock whatever the host already had.

    Ties the proven model to the shipped ``user_supplementary_groups`` value
    rather than to an invented list. The defaults arrive through the
    module-scoped fixture, which pytest resolves once for the whole run, so the
    YAML is not reparsed for every generated example.
    """
    requested = frozenset(
        typ.cast("list[str]", user_defaults["user_supplementary_groups"])
    )

    resolved = _converged_supplementary_groups(existing, requested, append=True)

    assert "mock" in resolved, f"default groups must retain mock, got {resolved!r}"
    assert existing <= resolved, (
        f"appending default groups must preserve prior memberships, got {resolved!r}"
    )


def test_owner_user_joins_mock_group(user_defaults: dict[str, object]) -> None:
    """Ensure the owner user can drive the mock RPM builder.

    ``mock`` rejects builds from users outside its group, so the RPM builder the
    packages role installs would otherwise be unusable for the owner user.
    """
    groups = user_defaults.get("user_supplementary_groups")

    assert isinstance(groups, list), (
        "user_supplementary_groups must be a list of group names"
    )
    assert "mock" in groups, "owner user must belong to the mock group"


def test_user_role_has_rocky10_molecule_coverage() -> None:
    """Ensure the group assignment is exercised in a Rocky 10 Podman scenario."""
    for scenario_file in ("molecule.yml", "prepare.yml", "converge.yml", "verify.yml"):
        assert (USER_MOLECULE_ROOT / scenario_file).is_file(), (
            f"user role Molecule scenario must provide {scenario_file}"
        )
    assert (
        "cd ansible/ansible_collections/df12/workstation/roles/user"
        in MAKEFILE.read_text(encoding="utf-8")
    ), "the molecule target must run the user role scenario"


def molecule_verify_tasks() -> list[YamlTask]:
    """Return the parsed task list from the user role's verify play."""
    plays = yaml.safe_load(USER_MOLECULE_VERIFY.read_text(encoding="utf-8"))
    assert isinstance(plays, list), "verify playbook must be a list of plays"
    play = plays[0]
    assert isinstance(play, dict), "verify play must be a mapping"
    return typ.cast("list[YamlTask]", play["tasks"])


def test_molecule_verify_runs_mock_as_the_owner_user() -> None:
    """Ensure the Mock check escalates to the owner user rather than root.

    Running Mock as root would pass regardless of group membership, so the
    scenario would no longer prove the owner user can drive the RPM builder.
    """
    task = find_yaml_task(
        molecule_verify_tasks(), "Run a Mock command as the owner user"
    )
    command = typ.cast("dict[str, object]", task.get("ansible.builtin.command"))

    assert isinstance(command, dict), "the Mock check must use ansible.builtin.command"
    assert command.get("argv") == ["/usr/bin/mock", "--print-root-path"], (
        "the Mock check must call the consolehelper wrapper, which gates on the"
        " mock group, and must not build an RPM or create the chroot"
    )
    assert task.get("become") is True, "the Mock check must escalate"
    assert task.get("become_user") == "{{ user_name }}", (
        "the Mock check must run as the owner user, not root"
    )
    assert task.get("failed_when") is False, (
        "the Mock result must be captured so the assertion can report it"
    )


def test_molecule_verify_asserts_mock_succeeded() -> None:
    """Ensure the captured Mock result is actually asserted on."""
    task = find_yaml_task(
        molecule_verify_tasks(), "Assert Mock accepted the owner user"
    )
    assertion = typ.cast("dict[str, object]", task.get("ansible.builtin.assert"))

    assert isinstance(assertion, dict), "the Mock assertion must use assert"
    conditions = assertion.get("that")
    assert isinstance(conditions, list), "assert must list its conditions"
    assert any("rc == 0" in str(condition) for condition in conditions), (
        "the scenario must assert the Mock command exited successfully"
    )
