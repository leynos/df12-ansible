"""Contract tests for the reusable ``df12.agent_configs.goose`` role.

These tests parse the role's ``tasks/main.yml`` and ``defaults/main.yml`` and
assert the wiring invariants that keep config rendering safe: the shared
``config.yaml`` extension loop is serialised with ``throttle: 1``, secret-bearing
loops set ``no_log``, the CLI install is gated behind ``goose_install`` and
guarded by ``creates`` so it stays idempotent, and the hints block is gated
behind ``goose_manage_hints``.
"""

import typing as typ
from pathlib import Path

import yaml
from ansible_test_utils import flatten_tasks
from test_yaml_task_utils import find_yaml_task, load_yaml_tasks, task_module

REPO_ROOT = Path(__file__).resolve().parents[1]
ROLE_DIR = REPO_ROOT / "ansible/ansible_collections/df12/agent_configs/roles/goose"
ROLE_TASKS = ROLE_DIR / "tasks/main.yml"
ROLE_DEFAULTS = ROLE_DIR / "defaults/main.yml"
ROLE_MOLECULE_PREPARE = ROLE_DIR / "molecule/rocky10/prepare.yml"
PIP_MODULE_KEYS = {"pip", "ansible.builtin.pip"}


def _uses_pip_module(task: dict[str, object]) -> bool:
    """Return whether a task invokes pip by module key or action form."""
    action = task.get("action")
    if PIP_MODULE_KEYS & task.keys():
        return True
    match action:
        case str():
            action_parts = action.strip().split(maxsplit=1)
            return bool(action_parts) and action_parts[0] in PIP_MODULE_KEYS
        case {"module": str() as module}:
            return module in PIP_MODULE_KEYS
        case _:
            return False


def _assert_dependency_status_reporting(tasks: list[dict[str, object]]) -> None:
    """Assert the Python dependency status log and report tasks."""
    log_task = find_yaml_task(tasks, "Log goose module Python dependency status")
    expected_log_operation = {
        "operation": "install_python_dependencies",
        "action": "package",
        "fields": {
            "changed": "{{ goose_python_dependencies_install.changed | default(false) }}",
            "desired_packages": "{{ goose_python_system_packages }}",
            "failed": "{{ goose_python_dependencies_install.failed | default(false) }}",
            "message": "{{ goose_python_dependencies_install.msg | default('') }}",
            "status": (
                "{{ 'failed' if (goose_python_dependencies_install.failed | "
                "default(false)) else 'installed' }}"
            ),
        },
    }
    assert log_task["df12.agent_configs.log_operation"] == expected_log_operation, (
        "dependency status log task must emit the expected operation payload; "
        f"got {log_task['df12.agent_configs.log_operation']!r}"
    )

    debug_task = find_yaml_task(tasks, "Report goose module Python dependency status")
    expected_debug_message = {
        "msg": {
            "attempted": True,
            "changed": "{{ goose_python_dependencies_install.changed | default(false) }}",
            "desired_packages": "{{ goose_python_system_packages }}",
            "expected_behaviour": (
                "Install system Python packages required by goose modules before "
                "module execution."
            ),
            "failed": "{{ goose_python_dependencies_install.failed | default(false) }}",
            "message": "{{ goose_python_dependencies_install.msg | default('') }}",
            "recovery_guidance": (
                "Check package manager availability, network access, repository "
                "configuration, and privileges for become_user root."
            ),
            "status": (
                "{{ 'failed' if (goose_python_dependencies_install.failed | "
                "default(false)) else 'installed' }}"
            ),
        },
    }
    assert debug_task["ansible.builtin.debug"] == expected_debug_message, (
        "dependency status report task must emit the expected debug payload; "
        f"got {debug_task['ansible.builtin.debug']!r}"
    )


def _assert_python_dependency_defaults(
    defaults: dict[str, object], tasks: list[dict[str, object]]
) -> None:
    """Assert the Python dependency defaults and absence of pip tasks."""
    assert not any(_uses_pip_module(task) for task in flatten_tasks(tasks)), (
        "goose dependency tasks must not invoke pip modules"
    )
    assert defaults["goose_python_dependencies_become"] is True, (
        "goose Python dependency defaults must enable privilege escalation; "
        f"got {defaults['goose_python_dependencies_become']!r}"
    )
    assert defaults["goose_python_dependencies_become_user"] == "root", (
        "goose Python dependency defaults must escalate as root; "
        f"got {defaults['goose_python_dependencies_become_user']!r}"
    )
    assert defaults["goose_python_system_packages"] == ["python3-pyyaml"], (
        "goose Python system package defaults must install python3-pyyaml; "
        f"got {defaults['goose_python_system_packages']!r}"
    )
    assert "goose_python_pip_packages" not in defaults, (
        "goose defaults must not expose pip package configuration"
    )
    assert "goose_python_pip_extra_args" not in defaults, (
        "goose defaults must not expose pip extra arguments"
    )


def test_role_creates_managed_directories() -> None:
    """The role provisions the config, recipes, plugins, and skills directories."""
    tasks = load_yaml_tasks(ROLE_TASKS)
    directory_tasks = [
        task
        for task in tasks
        if typ.cast("dict[str, object]", task.get("ansible.builtin.file", {})).get(
            "state"
        )
        == "directory"
    ]
    managed_paths = {
        typ.cast("dict[str, object]", task["ansible.builtin.file"])["path"]
        for task in directory_tasks
    }
    assert {
        "{{ goose_config_dir }}",
        "{{ goose_recipes_dir }}",
        "{{ goose_plugins_dir }}",
        "{{ goose_skills_dir }}",
    } <= managed_paths, (
        f"role must create the goose config/recipes/plugins/skills dirs, "
        f"got: {managed_paths}"
    )


def test_role_install_is_gated_and_idempotent() -> None:
    """The CLI install is gated behind goose_install and guarded by creates."""
    tasks = load_yaml_tasks(ROLE_TASKS)
    install = find_yaml_task(tasks, "Install goose CLI")
    assert install["when"] == "goose_install | bool", (
        "the installation task must be gated behind 'goose_install | bool'"
    )
    assert typ.cast("dict[str, object]", install["args"])["creates"] == (
        "{{ goose_bin_path }}"
    ), "the installation task must declare a 'creates' guard for idempotence"


def test_role_installs_yaml_support_with_system_package() -> None:
    """The role must not force system-level pip installs for module dependencies."""
    tasks = load_yaml_tasks(ROLE_TASKS)
    defaults = yaml.safe_load(ROLE_DEFAULTS.read_text())
    dependency_block = find_yaml_task(tasks, "Manage goose module Python dependencies")
    package_task = find_yaml_task(
        tasks, "Ensure goose module Python dependencies are available"
    )

    assert dependency_block["when"] == "goose_manage_python_dependencies | bool", (
        "dependency block must be gated by goose_manage_python_dependencies; "
        f"got {dependency_block['when']!r}"
    )
    assert "always" in dependency_block, "dependency block must carry an always tag"
    assert package_task["become"] == "{{ goose_python_dependencies_become | bool }}", (
        "dependency package task must use the role escalation default; "
        f"got {package_task['become']!r}"
    )
    assert (
        package_task["become_user"] == "{{ goose_python_dependencies_become_user }}"
    ), (
        "dependency package task must use the role escalation user; "
        f"got {package_task['become_user']!r}"
    )
    assert package_task["ansible.builtin.package"] == {
        "name": "{{ goose_python_system_packages }}",
        "state": "present",
    }, (
        "dependency package task must install the configured system packages; "
        f"got {package_task['ansible.builtin.package']!r}"
    )
    assert package_task["register"] == "goose_python_dependencies_install", (
        "dependency package task must register its installation result; "
        f"got {package_task['register']!r}"
    )
    assert "failed_when" not in package_task, (
        "dependency package task must retain normal failure handling"
    )
    _assert_dependency_status_reporting(tasks)
    _assert_python_dependency_defaults(defaults, tasks)


def test_role_extension_loop_is_serialised_and_secret_safe() -> None:
    """The shared config.yaml extension loop is throttled and hides secrets."""
    tasks = load_yaml_tasks(ROLE_TASKS)
    extension_task = find_yaml_task(tasks, "Configure goose extensions")
    assert extension_task["throttle"] == 1, (
        "the extension loop must run with throttle: 1 because it performs "
        "read-modify-write on a shared config.yaml"
    )
    assert extension_task["no_log"] == ("{{ item.no_log | default(true) | bool }}"), (
        "the extension loop must default to no_log to protect inline secrets"
    )
    assert extension_task["loop"] == "{{ goose_extensions }}", (
        "the extension loop must iterate goose_extensions"
    )


def test_role_hints_are_gated() -> None:
    """The hints block is only written when goose_manage_hints is set."""
    tasks = load_yaml_tasks(ROLE_TASKS)
    hints = find_yaml_task(tasks, "Configure goose hints")
    assert hints["when"] == "goose_manage_hints | bool", (
        "the hints task must be gated behind 'goose_manage_hints | bool'"
    )


def test_role_skill_loop_always_hides_secrets() -> None:
    """The skill loop unconditionally sets no_log to protect skill contents."""
    tasks = load_yaml_tasks(ROLE_TASKS)
    skills = find_yaml_task(tasks, "Configure goose skills")
    assert skills["no_log"] is True, "the skill loop must always set no_log: true"
    assert skills["loop"] == "{{ goose_skills }}", (
        "the skill loop must iterate goose_skills"
    )


def test_role_defaults_expose_empty_resource_lists() -> None:
    """The role's resource list variables default to empty so it is opt-in."""
    defaults = yaml.safe_load(ROLE_DEFAULTS.read_text())
    for key in (
        "goose_extensions",
        "goose_plugins",
        "goose_recipes",
        "goose_skills",
    ):
        assert defaults[key] == [], (
            f"{key} must default to an empty list so the role is opt-in"
        )


def test_molecule_prepare_recovers_from_partial_pyyaml_install() -> None:
    """The fixture only contacts DNF after an absolute-path import check."""
    prepare_play = yaml.safe_load(ROLE_MOLECULE_PREPARE.read_text())[0]
    tasks = prepare_play["tasks"]

    preflight = find_yaml_task(tasks, "Check YAML module runtime dependency")
    assert task_module(preflight, "ansible.builtin.command") == {
        "cmd": '/usr/bin/python3 -c "import yaml"'
    }, f"PyYAML preflight must use the absolute Python import check, got {preflight!r}"
    assert preflight["register"] == "goose_prepare_pyyaml_import", (
        "PyYAML preflight must register its import result; "
        f"got {preflight['register']!r}"
    )
    assert preflight["changed_when"] is False, (
        f"PyYAML preflight must not report changed, got {preflight['changed_when']!r}"
    )
    assert preflight["failed_when"] is False, (
        f"PyYAML preflight must not fail before remediation, got {preflight['failed_when']!r}"
    )

    install = find_yaml_task(tasks, "Install YAML module runtime dependency")
    assert task_module(install, "ansible.builtin.dnf") == {
        "name": "python3-pyyaml",
        "state": "present",
    }, f"PyYAML remediation must install python3-pyyaml, got {install!r}"
    assert install["when"] == "goose_prepare_pyyaml_import.rc != 0", (
        f"PyYAML remediation must follow a failed preflight, got {install['when']!r}"
    )
    assert install["register"] == "goose_prepare_pyyaml_install", (
        f"PyYAML remediation must register its result, got {install['register']!r}"
    )
    assert install["ignore_errors"] is True, (
        f"PyYAML remediation must permit verification to report failure, got {install['ignore_errors']!r}"
    )

    verify = find_yaml_task(
        tasks, "Verify YAML module runtime dependency is importable"
    )
    assert task_module(verify, "ansible.builtin.command") == {
        "cmd": '/usr/bin/python3 -c "import yaml"'
    }, (
        "PyYAML verification must repeat the absolute Python import check, "
        f"got {verify!r}"
    )
    assert verify["register"] == "goose_prepare_pyyaml_verify", (
        f"PyYAML verification must register its import result, got {verify['register']!r}"
    )
    assert verify["when"] == "goose_prepare_pyyaml_import.rc != 0", (
        f"PyYAML verification must follow a failed preflight, got {verify['when']!r}"
    )
    assert verify["changed_when"] is False, (
        f"PyYAML verification must not report changed, got {verify['changed_when']!r}"
    )
    assert verify["failed_when"] is False, (
        f"PyYAML verification must defer failure to the final task, got {verify['failed_when']!r}"
    )

    fail = find_yaml_task(
        tasks, "Fail when YAML module runtime dependency is unavailable"
    )
    assert fail["when"] == [
        "goose_prepare_pyyaml_import.rc != 0",
        "goose_prepare_pyyaml_verify.rc != 0",
    ], f"PyYAML final failure must require both failed checks, got {fail['when']!r}"
