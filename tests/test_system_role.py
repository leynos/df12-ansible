"""Regression tests for the system Ansible role."""

import base64
import typing as typ
from pathlib import Path

import jinja2
import pytest
import yaml
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    load_yaml_tasks,
    task_module,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SYSTEM_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/tasks/main.yml"
)


@pytest.fixture(scope="module")
def system_tasks_cache() -> list[YamlTask]:
    """Return the parsed system task list, loaded once per test module."""
    return load_yaml_tasks(SYSTEM_TASKS)


def test_system_role_gathers_installed_package_facts(
    system_tasks_cache: list[YamlTask],
) -> None:
    """Ensure package-owned repairs can be guarded by installed RPMs."""
    task = find_yaml_task(
        system_tasks_cache,
        "Gather installed package facts for system repairs",
    )

    expected_package_facts = {
        "manager": "auto",
    }
    assert (
        task_module(task, "ansible.builtin.package_facts") == expected_package_facts
    ), "the package-facts task must use the automatic package manager"


def test_system_role_restores_sssd_log_directory(
    system_tasks_cache: list[YamlTask],
) -> None:
    """Ensure a missing SSSD log directory is recreated from its RPM contract."""
    package_facts_task = find_yaml_task(
        system_tasks_cache,
        "Gather installed package facts for system repairs",
    )
    task = find_yaml_task(system_tasks_cache, "Restore the SSSD log directory")

    assert system_tasks_cache.index(package_facts_task) < system_tasks_cache.index(
        task
    ), "Gather package facts before evaluating the SSSD package guard"
    expected_sssd_directory = {
        "path": "/var/log/sssd",
        "state": "directory",
        "owner": "sssd",
        "group": "sssd",
        "mode": "0770",
        "seuser": "_default",
        "serole": "_default",
        "setype": "_default",
        "selevel": "_default",
    }
    assert task_module(task, "ansible.builtin.file") == expected_sssd_directory, (
        "the SSSD repair task must restore the RPM-owned log directory"
    )
    assert task.get("when") == "'sssd-common' in ansible_facts.packages", (
        "the SSSD directory repair must be guarded by the installed "
        f"sssd-common package; got {task.get('when')!r}"
    )


def test_system_role_persists_and_applies_inotify_allowance(
    system_tasks_cache: list[YamlTask],
) -> None:
    """Keep container startup headroom across provisioning and host reboots."""
    task = find_yaml_task(
        system_tasks_cache, "Persist the host inotify instance allowance"
    )
    expected_sysctl = {
        "name": "fs.inotify.max_user_instances",
        "value": "512",
        "state": "present",
        "sysctl_file": "/etc/sysctl.d/90-dev-env-inotify.conf",
        "sysctl_set": "{{ system_inotify_apply | bool }}",
        "reload": "{{ system_inotify_apply | bool }}",
    }
    assert task_module(task, "ansible.posix.sysctl") == expected_sysctl, (
        "Provisioning must persist 512 instances and repair runtime drift"
    )


SWAPPINESS_DROPIN = "/etc/sysctl.d/90-dev-env-swappiness.conf"
SWAPPINESS_APPLY_GUARD = "{{ system_vm_swappiness_apply | bool }}"
VALIDATION_TASK = "Validate the vm.swappiness setting"


def test_system_role_validates_swappiness_before_its_own_writes(
    system_tasks_cache: list[YamlTask],
) -> None:
    """A bad override must fail before the role writes the sysctl policy."""
    task = find_yaml_task(system_tasks_cache, VALIDATION_TASK)
    earlier = [
        entry.get("name")
        for entry in system_tasks_cache[: system_tasks_cache.index(task)]
    ]
    assert earlier == [
        "Require the rootless kind modules before anything is written",
        "Configure journald retention",
    ], (
        "only the read-only preflight and the journald include may precede the "
        f"swappiness validation; got {earlier}"
    )
    writes = (
        find_yaml_task(system_tasks_cache, "Create the sysctl drop-in directory"),
        find_yaml_task(system_tasks_cache, "Persist the vm.swappiness policy"),
    )
    for write in writes:
        assert system_tasks_cache.index(task) < system_tasks_cache.index(write), (
            f"{write['name']} must run after the swappiness validation"
        )
    assertion = task_module(task, "ansible.builtin.assert")
    assert assertion["that"] == [
        "system_vm_swappiness is integer",
        "system_vm_swappiness >= 0",
        "system_vm_swappiness <= 200",
    ], "the type test must run first so the bounds never compare a string"
    assert assertion["quiet"] is True, "a passing gate must not add output"
    fail_msg = typ.cast("str", assertion["fail_msg"])
    for fragment in ("system_vm_swappiness", "0 to 200", "{{ system_vm_swappiness }}"):
        assert fragment in fail_msg, (
            f"the failure must name the variable, its range and the received "
            f"value; {fragment!r} is missing from {fail_msg!r}"
        )


def test_system_role_persists_swappiness_in_a_dedicated_dropin(
    system_tasks_cache: list[YamlTask],
) -> None:
    """Only swappiness lives in its file, so an operator can remove it alone."""
    task = find_yaml_task(system_tasks_cache, "Persist the vm.swappiness policy")
    expected_sysctl = {
        "name": "vm.swappiness",
        "value": "{{ system_vm_swappiness | string }}",
        "state": "present",
        "sysctl_file": SWAPPINESS_DROPIN,
        "sysctl_set": SWAPPINESS_APPLY_GUARD,
        "reload": SWAPPINESS_APPLY_GUARD,
    }
    assert task_module(task, "ansible.posix.sysctl") == expected_sysctl, (
        "Provisioning must persist the configured value and repair drift"
    )
    inotify = find_yaml_task(
        system_tasks_cache, "Persist the host inotify instance allowance"
    )
    assert (
        task_module(inotify, "ansible.posix.sysctl")["sysctl_file"] != SWAPPINESS_DROPIN
    ), "the two sysctls must not share a drop-in"
    assert "when" not in task, "the drop-in is written even when not applied"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("system_vm_swappiness", 10),
        ("system_vm_swappiness_apply", True),
    ],
)
def test_system_role_swappiness_defaults(name: str, value: object) -> None:
    """A host that sets nothing keeps resident latency-sensitive memory."""
    defaults = yaml.safe_load(SYSTEM_DEFAULTS.read_text(encoding="utf-8"))
    assert defaults[name] == value, f"{name} must default to {value!r}"


def test_system_role_applies_inotify_allowance_by_default() -> None:
    """Require live sysctl repair unless a rootless fixture opts out."""
    defaults = yaml.safe_load(
        (
            REPO_ROOT
            / "ansible/ansible_collections/df12/workstation/roles/system/defaults/main.yml"
        ).read_text()
    )
    assert defaults["system_inotify_apply"] is True, (
        "Managed hosts must apply the runtime allowance during provisioning"
    )


def test_system_role_creates_sysctl_dropin_directory(
    system_tasks_cache: list[YamlTask],
) -> None:
    """Support minimal Rocky images without an existing sysctl.d directory."""
    directory = find_yaml_task(
        system_tasks_cache, "Create the sysctl drop-in directory"
    )
    settings = [
        find_yaml_task(
            system_tasks_cache, "Persist the host inotify instance allowance"
        ),
        find_yaml_task(system_tasks_cache, "Persist the vm.swappiness policy"),
    ]
    expected_directory = {
        "path": "/etc/sysctl.d",
        "state": "directory",
        "owner": "root",
        "group": "root",
        "mode": "0755",
    }
    assert task_module(directory, "ansible.builtin.file") == expected_directory, (
        "Provisioning must create the sysctl drop-in directory before writing it"
    )
    for setting in settings:
        assert system_tasks_cache.index(directory) < system_tasks_cache.index(
            setting
        ), f"{setting['name']} must run after the sysctl parent directory exists"


THP_DROPIN = "/etc/tmpfiles.d/90-dev-env-thp.conf"
THP_CONTROL = "/sys/kernel/mm/transparent_hugepage/defrag"
THP_TEMPLATE = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/templates/90-dev-env-thp.conf.j2"
)
SYSTEM_DEFAULTS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/defaults/main.yml"
)
SYSTEM_SPECS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/system/meta/argument_specs.yml"
)
THP_APPLY_GUARD = "system_thp_defrag_apply | bool"
THP_MODES = ("always", "defer", "defer+madvise", "madvise", "never")


def _system_options() -> dict[str, dict[str, object]]:
    """Return the system role's declared argument options."""
    specs = yaml.safe_load(SYSTEM_SPECS.read_text(encoding="utf-8"))
    return typ.cast(
        "dict[str, dict[str, object]]", specs["argument_specs"]["main"]["options"]
    )


def test_system_role_defaults_defer_madvise_and_live_apply() -> None:
    """Managed hosts persist defer+madvise and repair the running kernel."""
    defaults = yaml.safe_load(SYSTEM_DEFAULTS.read_text(encoding="utf-8"))
    assert defaults["system_thp_defrag"] == "defer+madvise", (
        "the incident's measured mitigation is the default policy"
    )
    assert defaults["system_thp_defrag_apply"] is True, (
        "provisioning must apply the policy without waiting for a reboot"
    )


def test_system_role_argument_specs_match_the_defaults() -> None:
    """Every default is declared once, with the same value and type."""
    defaults = yaml.safe_load(SYSTEM_DEFAULTS.read_text(encoding="utf-8"))
    options = _system_options()
    assert set(defaults) == set(options), set(defaults) ^ set(options)
    for name, value in defaults.items():
        assert options[name]["default"] == value, name
    assert options["system_thp_defrag"]["type"] == "str", "the policy is a string"
    choices = typ.cast("list[str]", options["system_thp_defrag"]["choices"])
    assert tuple(choices) == THP_MODES, (
        "the policy accepts exactly the kernel's documented defrag modes"
    )
    assert options["system_thp_defrag_apply"]["type"] == "bool", "a boolean flag"
    assert options["system_vm_swappiness"]["type"] == "int", "swappiness is an integer"
    assert options["system_vm_swappiness_apply"]["type"] == "bool", "a boolean flag"


@pytest.mark.parametrize("mode", THP_MODES)
def test_thp_dropin_renders_one_write_line(mode: str) -> None:
    """Each allowed mode renders a single tmpfiles.d write to the control."""
    template = jinja2.Template(THP_TEMPLATE.read_text(encoding="utf-8"))
    rendered = template.render(system_thp_defrag=mode)
    assert rendered.splitlines() == [f"w {THP_CONTROL} - - - - {mode}"], rendered


def test_system_role_persists_thp_defrag_dropin(
    system_tasks_cache: list[YamlTask],
) -> None:
    """The drop-in lives in a root-owned tmpfiles.d directory created first."""
    directory = find_yaml_task(
        system_tasks_cache, "Create the tmpfiles.d drop-in directory"
    )
    dropin = find_yaml_task(
        system_tasks_cache, "Persist the transparent huge page defrag policy"
    )
    expected_directory = {
        "path": "/etc/tmpfiles.d",
        "state": "directory",
        "owner": "root",
        "group": "root",
        "mode": "0755",
    }
    assert task_module(directory, "ansible.builtin.file") == expected_directory, (
        "minimal images may lack /etc/tmpfiles.d"
    )
    expected_dropin = {
        "src": "90-dev-env-thp.conf.j2",
        "dest": THP_DROPIN,
        "owner": "root",
        "group": "root",
        "mode": "0644",
    }
    assert task_module(dropin, "ansible.builtin.template") == expected_dropin, (
        "the drop-in must be root-owned and world-readable"
    )
    assert "when" not in dropin, "the drop-in is written even when not applied"
    assert system_tasks_cache.index(directory) < system_tasks_cache.index(dropin), (
        "the tmpfiles.d directory must exist before the drop-in is written"
    )


def test_system_role_applies_thp_defrag_only_on_drift(
    system_tasks_cache: list[YamlTask],
) -> None:
    """Live repair reads the bracketed mode and runs tmpfiles only on drift."""
    inspect = find_yaml_task(
        system_tasks_cache, "Inspect the live transparent huge page defrag control"
    )
    read = find_yaml_task(
        system_tasks_cache, "Read the live transparent huge page defrag policy"
    )
    apply = find_yaml_task(
        system_tasks_cache, "Apply the persisted defrag policy to the running kernel"
    )
    dropin = find_yaml_task(
        system_tasks_cache, "Persist the transparent huge page defrag policy"
    )
    assert task_module(inspect, "ansible.builtin.stat") == {"path": THP_CONTROL}, (
        "the control's presence decides whether THP can be applied"
    )
    assert inspect["when"] == THP_APPLY_GUARD, inspect.get("when")
    assert task_module(read, "ansible.builtin.slurp") == {"src": THP_CONTROL}, (
        "the live mode is read from the control itself"
    )
    exists = "system_thp_defrag_control.stat.exists"
    assert read["when"] == [THP_APPLY_GUARD, exists], read.get("when")
    assert task_module(apply, "ansible.builtin.command") == {
        "argv": ["systemd-tmpfiles", "--create", THP_DROPIN]
    }, "live repair reuses the persisted drop-in rather than a second writer"
    assert apply["when"] == [
        THP_APPLY_GUARD,
        exists,
        "system_thp_defrag_active != system_thp_defrag",
    ], apply.get("when")
    assert apply["changed_when"] is True, "a run command always changes the mode"
    order = [system_tasks_cache.index(task) for task in (dropin, inspect, read, apply)]
    assert order == sorted(order), "persist, inspect, read, then apply"


@pytest.mark.parametrize(
    ("control", "active"),
    [
        ("always defer [defer+madvise] madvise never\n", "defer+madvise"),
        ("[always] defer defer+madvise madvise never\n", "always"),
        ("always defer defer+madvise [madvise] never\n", "madvise"),
    ],
)
def test_system_role_extracts_the_bracketed_defrag_mode(
    system_tasks_cache: list[YamlTask], control: str, active: str
) -> None:
    """The drift comparison reads exactly the mode the kernel brackets."""
    apply = find_yaml_task(
        system_tasks_cache, "Apply the persisted defrag policy to the running kernel"
    )
    expression = typ.cast("dict[str, str]", apply["vars"])["system_thp_defrag_active"]
    content = base64.b64encode(control.encode()).decode()
    environment = jinja2.Environment(autoescape=False)
    environment.filters["b64decode"] = lambda value: base64.b64decode(value).decode()
    rendered = environment.from_string(expression.strip()).render(
        system_thp_defrag_live={"content": content}
    )
    assert rendered == active, rendered


def test_system_role_never_changes_thp_enabled() -> None:
    """Only defrag is managed; enabled=always stays as the kernel set it."""
    role = REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles/system"
    texts = [path.read_text(encoding="utf-8") for path in role.rglob("*.yml")]
    texts.append(THP_TEMPLATE.read_text(encoding="utf-8"))
    assert not any("transparent_hugepage/enabled" in text for text in texts), (
        "the role must not write the THP enabled control"
    )
