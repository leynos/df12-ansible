"""Contract tests for how the rust_cleanup role routes Cargo through the lease.

The role replaces rustup's ``cargo`` proxy with a shim that runs building
commands under ``rust-cleanup-lease``. The tests pin what keeps that safe on a
managed host: it is opt-in, everything it stands on is checked before anything
changes, it replaces the proxy by rename and never rewrites a file it did not
write, and switching it off restores the proxy.
"""

from __future__ import annotations

import typing as typ

import pytest
from rust_cleanup_cargo_shim_support import SHIM_MARKER
from rust_cleanup_role_support import ROLE, evaluate, resolved_defaults
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_mapping,
    load_yaml_tasks,
    task_fires,
    task_module,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_LEASE_TASKS = ROLE / "tasks/lease_cargo.yml"
_MAIN = ROLE / "tasks/main.yml"
_ASSERT_TASK = "Require what the Cargo shim stands on"
_SHIM_TASK = "Install the Cargo lease shim"
_RESTORE_TASK = "Restore rustup's Cargo proxy"
_ENABLED = {"rust_cleanup_lease_cargo": True}
_DISABLED = {"rust_cleanup_lease_cargo": False}


def _tasks() -> list[YamlTask]:
    """Return the shim task file."""
    return load_yaml_tasks(_LEASE_TASKS)


def test_cargo_routing_is_off_by_default() -> None:
    """Coverage widens only when a site opts in, after its rehearsal."""
    defaults = load_yaml_mapping(ROLE / "defaults/main.yml")

    assert defaults["rust_cleanup_lease_cargo"] is False, (
        "the contract does not hold: defaults['rust_cleanup_lease_cargo'] is False"
    )


def test_defaults_resolve_to_the_owner_home() -> None:
    """The shim replaces the proxy beside rustup and links it privately."""
    resolved = resolved_defaults(load_yaml_mapping(ROLE / "defaults/main.yml"))

    assert resolved["rust_cleanup_cargo_shim_path"] == "/home/test/.cargo/bin/cargo", (
        "the contract does not hold: resolved['rust_cleanup_cargo_shim_path'] == '/home/test/.cargo/bin/car"
    )
    assert resolved["rust_cleanup_rustup"] == "/home/test/.cargo/bin/rustup", (
        "the contract does not hold: resolved['rust_cleanup_rustup'] == '/home/test/.cargo/bin/rustup'"
    )
    assert (
        resolved["rust_cleanup_lease_launcher"]
        == "/home/test/.local/bin/rust-cleanup-lease"
    ), (
        "the contract does not hold: resolved['rust_cleanup_lease_launcher'] == '/home/test/.local/bin/rust"
    )


def test_marker_in_vars_matches_the_marker_the_tests_expect() -> None:
    """The marker the role greps for is the one the template writes."""
    variables = load_yaml_mapping(ROLE / "vars/main.yml")

    assert variables["rust_cleanup_cargo_shim_marker"] == SHIM_MARKER, (
        "the contract does not hold: variables['rust_cleanup_cargo_shim_marker'] == SHIM_MARKER"
    )


def test_argument_spec_documents_every_new_variable() -> None:
    """The role contract declares each new variable."""
    spec = load_yaml_mapping(ROLE / "meta/argument_specs.yml")
    argument_specs = spec["argument_specs"]
    assert isinstance(argument_specs, dict), (
        "the contract does not hold: isinstance(argument_specs, dict)"
    )
    options = argument_specs["main"]["options"]

    for name in (
        "rust_cleanup_lease_cargo",
        "rust_cleanup_lease_launcher",
        "rust_cleanup_rustup",
        "rust_cleanup_cargo_shim_path",
        "rust_cleanup_cargo_proxy_dir",
    ):
        assert name in options, name
    assert options["rust_cleanup_lease_cargo"]["default"] is False, (
        "the contract does not hold: options['rust_cleanup_lease_cargo']['default'] is False"
    )


def test_main_imports_the_shim_tasks_after_the_install() -> None:
    """The shim runs after the install that provides the launcher."""
    names = [str(task.get("name")) for task in load_yaml_tasks(_MAIN)]

    lease = names.index("Route Cargo through the build-tree lease launcher")
    assert names.index("Provide the pinned rust-cleanup package") < lease, (
        "the contract does not hold: names.index('Provide the pinned rust-cleanup package') < lease"
    )
    import_task = find_yaml_task(
        load_yaml_tasks(_MAIN), "Route Cargo through the build-tree lease launcher"
    )
    assert import_task["ansible.builtin.import_tasks"] == "lease_cargo.yml", (
        "the contract does not hold: import_task['ansible.builtin.import_tasks'] == 'lease_cargo.yml'"
    )


def test_preconditions_are_checked_before_anything_changes() -> None:
    """The assertion precedes every task that writes, and fires only when enabled."""
    tasks = _tasks()
    names = [str(task.get("name")) for task in tasks]
    guard = names.index(_ASSERT_TASK)

    for name in (
        "Ensure the rustup proxy directory exists",
        "Link rustup's Cargo proxy where the shim can reach it",
        _SHIM_TASK,
    ):
        assert guard < names.index(name), name
    assert task_fires(tasks[guard], _ENABLED), (
        "the contract does not hold: task_fires(tasks[guard], _ENABLED)"
    )
    assert not task_fires(tasks[guard], _DISABLED), (
        "the contract does not hold: not task_fires(tasks[guard], _DISABLED)"
    )


def _precondition_facts(
    *,
    launcher_ok: bool = True,
    rustup_ok: bool = True,
    is_shim: bool = False,
    is_proxy: bool = True,
) -> dict[str, object]:
    """Return the facts the assertion reads for one observed host."""
    return {
        "rust_cleanup_launcher_is_available": launcher_ok,
        "rust_cleanup_rustup_stat": {"stat": {"exists": rustup_ok}},
        "rust_cleanup_cargo_entry_is_shim": is_shim,
        "rust_cleanup_cargo_entry_is_proxy": is_proxy,
    }


def _assertion_holds(facts: dict[str, object]) -> bool:
    """Return whether every condition of the assertion holds for ``facts``."""
    guard = find_yaml_task(_tasks(), _ASSERT_TASK)
    conditions = task_module(guard, "ansible.builtin.assert")["that"]
    assert isinstance(conditions, list), (
        "the contract does not hold: isinstance(conditions, list)"
    )
    return all(evaluate(condition, facts) is True for condition in conditions)


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (_precondition_facts(), True),
        (_precondition_facts(is_shim=True, is_proxy=False), True),
        (_precondition_facts(launcher_ok=False), False),
        (_precondition_facts(rustup_ok=False), False),
        (_precondition_facts(is_shim=False, is_proxy=False), False),
    ],
    ids=["proxy", "managed-shim", "no-launcher", "no-rustup", "foreign-file"],
)
def test_assertion_accepts_only_a_proxy_or_the_managed_shim(
    facts: dict[str, object], *, expected: bool
) -> None:
    """The role never replaces a file that is neither rustup's proxy nor its shim."""
    assert _assertion_holds(facts) is expected, (
        "the contract does not hold: _assertion_holds(facts) is expected"
    )


def test_entry_classification_compares_device_and_inode() -> None:
    """Only a file with rustup's device and inode is the proxy, however named."""
    decision = find_yaml_task(_tasks(), "Decide what the Cargo entry is")
    facts = task_module(decision, "ansible.builtin.set_fact")

    def classify(
        entry: cabc.Mapping[str, object],
        target: cabc.Mapping[str, object],
        key: str,
        marker_rc: int = 1,
    ) -> object:
        """Evaluate one classification fact for the observed entry."""
        variables = {
            "rust_cleanup_cargo_shim_marker": SHIM_MARKER,
            "rust_cleanup_cargo_marker": {"rc": marker_rc},
            "rust_cleanup_rustup_stat": {
                "stat": {"exists": True, "dev": 1, "inode": 77}
            },
            "rust_cleanup_cargo_entry": {"stat": entry},
            "rust_cleanup_cargo_target": {"stat": target},
        }
        return evaluate(facts[key], variables)

    proxy_key = "rust_cleanup_cargo_entry_is_proxy"
    shim_key = "rust_cleanup_cargo_entry_is_shim"
    symlink = {"islnk": True, "isreg": False}
    regular = {"islnk": False, "isreg": True}
    rustup_itself = {"exists": True, "dev": 1, "inode": 77}
    same_inode_other_device = {"exists": True, "dev": 2, "inode": 77}
    other_program = {"exists": True, "dev": 1, "inode": 5}
    dangling = {"exists": False}

    assert classify(symlink, rustup_itself, proxy_key) is True, (
        "a link that resolves to rustup is the proxy"
    )
    assert classify(regular, rustup_itself, proxy_key) is True, (
        "a hard link of rustup is the proxy"
    )
    assert classify(regular, other_program, proxy_key) is False, (
        "a different file is not the proxy"
    )
    assert classify(symlink, other_program, proxy_key) is False, (
        "a link to another program is not the proxy, whatever it is called"
    )
    assert classify(regular, same_inode_other_device, proxy_key) is False, (
        "an equal inode number on another device is not rustup"
    )
    assert classify(symlink, dangling, proxy_key) is False, (
        "a dangling link is not the proxy"
    )
    assert classify(regular, other_program, shim_key, 0) is True, (
        "a regular file with the marker is the managed shim"
    )
    assert classify(regular, other_program, shim_key, 1) is False, (
        "a regular file without the marker is not the managed shim"
    )
    assert classify(symlink, rustup_itself, shim_key, 0) is False, (
        "a link is never the managed shim"
    )


def test_launcher_is_required_unless_a_dry_run_precedes_the_first_install() -> None:
    """The launcher fact is true for a usable launcher or a pending dry-run install."""
    decision = find_yaml_task(_tasks(), "Decide whether the lease launcher is usable")
    fact = task_module(decision, "ansible.builtin.set_fact")[
        "rust_cleanup_launcher_is_available"
    ]
    present = {"stat": {"exists": True, "xusr": True}}
    absent = {"stat": {"exists": False}}

    def available(
        launcher: cabc.Mapping[str, object], *, check_mode: bool, current: bool
    ) -> object:
        """Evaluate the fact for one observed host."""
        return evaluate(
            fact,
            {
                "rust_cleanup_launcher_stat": launcher,
                "ansible_check_mode": check_mode,
                "rust_cleanup_install_is_current": current,
            },
        )

    assert available(present, check_mode=False, current=True) is True, (
        "a usable launcher is always available"
    )
    assert available(absent, check_mode=False, current=False) is False, (
        "a real run needs the launcher the install provides"
    )
    assert available(absent, check_mode=True, current=True) is False, (
        "a dry run stays strict when the install is current"
    )
    assert available(absent, check_mode=True, current=False) is True, (
        "a dry run before the first install cannot have the launcher yet"
    )


def test_shim_is_installed_by_template_with_an_executable_mode() -> None:
    """The template module renames over the entry; the mode makes it runnable."""
    task = find_yaml_task(_tasks(), _SHIM_TASK)
    template = task_module(task, "ansible.builtin.template")

    assert template["src"] == "cargo-lease-shim.sh.j2", (
        "the contract does not hold: template['src'] == 'cargo-lease-shim.sh.j2'"
    )
    assert template["dest"] == "{{ rust_cleanup_cargo_shim_path }}", (
        "the contract does not hold: template['dest'] == '{{ rust_cleanup_cargo_shim_path }}'"
    )
    assert template["mode"] == "0755", (
        "the contract does not hold: template['mode'] == '0755'"
    )
    assert not template.get("follow"), "the template must replace the entry by name"
    assert task_fires(task, _ENABLED), (
        "the contract does not hold: task_fires(task, _ENABLED)"
    )
    assert not task_fires(task, _DISABLED), (
        "the contract does not hold: not task_fires(task, _DISABLED)"
    )


def test_marker_probe_reads_no_file_into_the_play() -> None:
    """A hard link of rustup is large, so the probe greps rather than slurps."""
    tasks = _tasks()
    modules = {key for task in tasks for key in task if "slurp" in key}

    assert not modules, "the contract does not hold: not modules"
    probe = find_yaml_task(tasks, "Look for the shim marker in the Cargo entry")
    assert probe["check_mode"] is False, (
        "the contract does not hold: probe['check_mode'] is False"
    )
    assert probe["changed_when"] is False, (
        "the contract does not hold: probe['changed_when'] is False"
    )


def test_restore_runs_only_when_disabled_and_the_shim_is_ours() -> None:
    """Switching off restores the proxy, and only over the managed shim."""
    tasks = _tasks()
    restore = find_yaml_task(tasks, _RESTORE_TASK)
    facts = {
        "rust_cleanup_cargo_entry_is_shim": True,
        "ansible_check_mode": False,
    }

    assert task_fires(restore, {**_DISABLED, **facts}), (
        "the contract does not hold: task_fires(restore, {**_DISABLED, **facts})"
    )
    assert not task_fires(restore, {**_ENABLED, **facts}), (
        "the contract does not hold: not task_fires(restore, {**_ENABLED, **facts})"
    )
    assert not task_fires(
        restore, {**_DISABLED, **facts, "rust_cleanup_cargo_entry_is_shim": False}
    ), (
        "the contract does not hold: not task_fires(restore, {**_DISABLED, **facts, 'rust_cleanup_cargo_ent"
    )
    assert not task_fires(
        restore, {**_DISABLED, **facts, "ansible_check_mode": True}
    ), (
        "the contract does not hold: not task_fires(restore, {**_DISABLED, **facts, 'ansible_check_mode': T"
    )
    argv = typ.cast(
        "list[str]", task_module(restore, "ansible.builtin.command")["argv"]
    )
    assert argv[:3] == ["mv", "-T", "--"], (
        "the contract does not hold: argv[:3] == ['mv', '-T', '--']"
    )


def test_private_proxy_directory_is_removed_when_disabled() -> None:
    """Nothing the role created is left behind once the shim is off."""
    task = find_yaml_task(_tasks(), "Remove the private rustup proxy directory")
    file_args = task_module(task, "ansible.builtin.file")

    assert file_args["state"] == "absent", (
        "the contract does not hold: file_args['state'] == 'absent'"
    )
    assert file_args["path"] == "{{ rust_cleanup_cargo_proxy_dir }}", (
        "the contract does not hold: file_args['path'] == '{{ rust_cleanup_cargo_proxy_dir }}'"
    )
    assert task_fires(task, _DISABLED), (
        "the contract does not hold: task_fires(task, _DISABLED)"
    )
    assert not task_fires(task, _ENABLED), (
        "the contract does not hold: not task_fires(task, _ENABLED)"
    )
