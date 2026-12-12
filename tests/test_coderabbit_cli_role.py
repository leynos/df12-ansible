"""Regression tests for coderabbit_cli role wiring, defaults, and site wiring.

Every assertion here parses the role's YAML and inspects typed fields: task
names, the module a task invokes, and that module's parameters. Nothing greps
the raw file text for a module name or a parameter, so a task that keeps its
prose but changes its wiring fails the suite instead of slipping past a
substring test. Molecule scenario shape is covered separately by
``test_coderabbit_cli_role_molecule.py``.
"""

from __future__ import annotations

from pathlib import Path

import jinja2
import pytest
from coderabbit_cli_test_utils import (
    CODERABBIT_DEFAULTS,
    CODERABBIT_TASKS,
    MAKEFILE,
    REPO_ROOT,
    extract_make_target,
)
from test_yaml_task_utils import (
    YamlTask,
    find_yaml_task,
    iter_yaml_tasks,
    leaf_strings,
    load_yaml_mapping,
    load_yaml_tasks,
    task_module,
)
from yaml_task_modules import iter_task_modules

INSTALL_MODULE = "df12.agent_configs.coderabbit_cli"
INSTALL_TASK = "Install and validate CodeRabbit CLI"
ALIAS_TASK = "Ensure CodeRabbit CLI alias points at managed binary"
AUTH_TASK = "Run CodeRabbit CLI auth login"
AUTH_FAILURE_TASK = "Report CodeRabbit CLI auth failure"
ENTRY_TASK = "Install and validate CodeRabbit CLI as the managed owner"

# Modules the role must never reach for. Copying an installer body into the
# role, or shelling out to an unmanaged install, would silently bypass the
# collection module's archive validation and atomic publication.
FORBIDDEN_MODULES = frozenset({
    "ansible.builtin.copy",
    "ansible.builtin.get_url",
    "ansible.builtin.shell",
    "ansible.builtin.template",
    "ansible.builtin.unarchive",
    "copy",
    "get_url",
    "shell",
    "template",
    "unarchive",
})

EXPECTED_MODULE_PARAMS: dict[str, object] = {
    "home_dir": "{{ coderabbit_cli_home_dir }}",
    "install_dir": "{{ coderabbit_cli_install_dir }}",
    "download_url": "{{ coderabbit_cli_download_url }}",
    "version": "{{ coderabbit_cli_version | default(omit, true) }}",
    "channel": "{{ coderabbit_cli_channel | default(omit, true) }}",
    "download_retries": "{{ coderabbit_cli_download_retries }}",
    "download_timeout": "{{ coderabbit_cli_download_timeout }}",
}

# The auth command runs through a shell only to set `umask 077` before the CLI
# creates `auth.json`. `sh` is the wrapper's zero-th argument, so the wrapper
# execs the managed binary with the arguments that follow.
AUTH_UMASK_WRAPPER = ["/bin/sh", "-c", 'umask 077; exec "$@"']

EXPECTED_AUTH_ARGV = [
    *AUTH_UMASK_WRAPPER,
    "sh",
    "{{ coderabbit_cli_install.binary_path }}",
    "auth",
    "login",
    "--api-key",
    "{{ coderabbit_cli_api_key }}",
]

# The alias task must be a forced link to the module-reported path. Keeping the
# mapping named rather than inline states the contract once and lets the
# assertion compare two values rather than restating the expected literal.
EXPECTED_ALIAS_PARAMS: dict[str, object] = {
    "src": "coderabbit",
    "dest": "{{ coderabbit_cli_install.alias_path }}",
    "state": "link",
    "force": True,
}


def role_tasks() -> list[YamlTask]:
    """Return the role's flattened task list."""
    return load_yaml_tasks(CODERABBIT_TASKS)


def test_coderabbit_cli_role_uses_the_custom_module() -> None:
    """Install CodeRabbit through the collection module rather than copied code."""
    defaults = load_yaml_mapping(CODERABBIT_DEFAULTS)
    install_task = find_yaml_task(role_tasks(), INSTALL_TASK)
    module_args = task_module(install_task, INSTALL_MODULE)

    assert "coderabbit_cli_installer_src" not in defaults, (
        "role defaults must not expose a copied installer source"
    )
    assert not [text for text in leaf_strings(defaults) if "lookup(" in text], (
        "role defaults must resolve every value without a dynamic lookup"
    )
    assert module_args == EXPECTED_MODULE_PARAMS, (
        "the install task must pass exactly the module's declared parameters; "
        f"got {sorted(module_args)!r}"
    )


def test_coderabbit_cli_role_never_shells_out_or_copies_installers() -> None:
    """Keep every task on a managed module instead of raw file or shell work."""
    used_modules = {module for module, _task in iter_task_modules(role_tasks())}

    assert not used_modules & FORBIDDEN_MODULES, (
        "role tasks must not copy, template, unarchive, or shell out: "
        f"{sorted(used_modules & FORBIDDEN_MODULES)!r}"
    )
    assert INSTALL_MODULE in used_modules, (
        "the collection module must remain the only installation mechanism"
    )


def test_coderabbit_cli_role_keeps_alias_and_auth_separate() -> None:
    """Preserve alias repair and secret-bearing authentication responsibilities."""
    tasks = role_tasks()
    alias_task = find_yaml_task(tasks, ALIAS_TASK)
    auth_task = find_yaml_task(tasks, AUTH_TASK)
    assert auth_task.get("args") == {
        "creates": "{{ coderabbit_cli_install.home_dir }}/.coderabbit/auth.json"
    }, "authentication must skip when the credential file already exists"
    assert auth_task.get("environment") == {
        "HOME": "{{ coderabbit_cli_install.home_dir }}"
    }, "authentication must run against the managed home directory"
    assert auth_task.get("register") == "coderabbit_cli_auth_result", (
        "the rescue branch must be able to report the authentication result"
    )

    assert task_module(alias_task, "ansible.builtin.file") == EXPECTED_ALIAS_PARAMS, (
        "the alias must be a forced link to the module-reported alias path"
    )
    assert task_module(auth_task, "ansible.builtin.command") == {
        "argv": EXPECTED_AUTH_ARGV
    }, "authentication must invoke the managed binary under the umask wrapper"
    assert auth_task.get("no_log") is True, "authentication must redact credentials"


def test_coderabbit_cli_auth_command_sets_restrictive_umask() -> None:
    """Security invariant: auth.json must be private from its first write.

    The CLI creates ``auth.json`` itself, so the role cannot rely on a later
    ``file`` task to close the window in which the credential is readable by
    other users. The auth command must therefore run under ``umask 077``.
    """
    auth_task = find_yaml_task(role_tasks(), AUTH_TASK)
    auth_argv = task_module(auth_task, "ansible.builtin.command").get("argv")

    assert isinstance(auth_argv, list), (
        "security invariant: auth must run through an argv list so the wrapper "
        "can be inspected"
    )
    assert auth_argv[:3] == AUTH_UMASK_WRAPPER, (
        "security invariant: auth must run through a shell that can set umask"
    )
    assert "umask 077" in auth_argv[2], (
        "security invariant: auth.json must never be group- or world-readable, "
        "even transiently; the auth command must set umask 077"
    )
    assert 'exec "$@"' in auth_argv[2], (
        "security invariant: the umask wrapper must exec the CLI so the "
        "restrictive umask is inherited by the process that writes auth.json"
    )


def test_coderabbit_cli_role_reports_auth_failure_with_the_return_code() -> None:
    """Surface a diagnostic that names the failure mode, not a bare traceback."""
    failure = find_yaml_task(role_tasks(), AUTH_FAILURE_TASK)
    message = task_module(failure, "ansible.builtin.fail").get("msg")

    assert isinstance(message, str), "the auth failure must carry a message"
    required_tokens = ("coderabbit_cli_auth_result.rc", "install_dir=")
    missing = [token for token in required_tokens if token not in message]

    assert not missing, f"auth failure diagnostics missing: {', '.join(missing)}"


def test_coderabbit_cli_role_reports_install_diagnostics() -> None:
    """Install failures must name the host, install directory, and exit code."""
    tasks = role_tasks()
    report = find_yaml_task(tasks, "Report CodeRabbit CLI installation failure")
    debug_message = "\n".join(
        leaf_strings(task_module(report, "ansible.builtin.debug"))
    )
    failure = find_yaml_task(tasks, "Fail with CodeRabbit CLI installation diagnostics")
    fail_message = task_module(failure, "ansible.builtin.fail").get("msg")

    assert isinstance(fail_message, str), "the install failure must carry a message"
    required_tokens = ("inventory_hostname", "install_dir=", "rc=", "message=")
    missing = [
        f"{surface}: {token}"
        for surface, message in (
            ("debug", debug_message),
            ("fail", fail_message),
        )
        for token in required_tokens
        if token not in message
    ]

    assert not missing, f"install diagnostics missing: {', '.join(missing)}"


@pytest.mark.parametrize(
    ("module_result", "expected"),
    [
        ({"failed": True, "binary_path": "/opt/bin/coderabbit"}, True),
        ({"failed": False}, True),
        ({"failed": False, "binary_path": "/opt/bin/coderabbit"}, False),
    ],
)
def test_coderabbit_cli_role_install_task_guards_missing_binary_path(
    module_result: dict[str, object], expected: bool
) -> None:
    """The failed_when condition must catch a failure or a missing binary path."""
    install_task = find_yaml_task(role_tasks(), INSTALL_TASK)
    failed_when = install_task.get("failed_when")

    assert isinstance(failed_when, str), "the install task must declare failed_when"
    evaluate = jinja2.Environment().compile_expression(failed_when)
    actual = bool(evaluate(coderabbit_cli_install=module_result))

    assert actual is expected, (
        f"failed_when({module_result!r}) evaluated to {actual}, expected {expected}"
    )


def test_coderabbit_cli_role_auth_rescue_does_not_log_secrets() -> None:
    """Auth diagnostics must never include command output or the API key."""
    tasks = role_tasks()
    auth_task = find_yaml_task(tasks, AUTH_TASK)

    assert auth_task.get("no_log") is True, "authentication must redact credentials"
    for name in (
        "Show CodeRabbit CLI auth failure context",
        AUTH_FAILURE_TASK,
    ):
        diagnostics = repr(find_yaml_task(tasks, name))
        forbidden = ("stdout", "stderr", "coderabbit_cli_api_key")
        leaked = [token for token in forbidden if token in diagnostics]

        assert not leaked, f"{name} must not log {', '.join(leaked)}"


def test_coderabbit_cli_role_runs_as_the_managed_owner() -> None:
    """Run all CodeRabbit tasks under the configured owner user."""
    entrypoint = find_yaml_task(role_tasks(), ENTRY_TASK)

    assert entrypoint.get("become") is True, "role entrypoint must use escalation"
    assert entrypoint.get("become_user") == "{{ coderabbit_cli_user }}", (
        "role entrypoint must execute as the managed owner"
    )
    assert isinstance(entrypoint.get("block"), list), (
        "the entrypoint must stay a block so its tasks share one privilege scope"
    )


def test_coderabbit_cli_role_authenticates_only_with_a_configured_key() -> None:
    """Keep credential-bearing tasks gated on a non-empty API key."""
    tasks = role_tasks()
    gated_names = (
        "Ensure CodeRabbit CLI auth directory exists",
        "Authenticate CodeRabbit CLI with vaulted API key",
    )

    for name in gated_names:
        task = find_yaml_task(tasks, name)
        assert task.get("when") == "coderabbit_cli_api_key | length > 0", (
            f"{name!r} must run only when an API key is configured"
        )

    conditions = {
        condition
        for task in iter_yaml_tasks(tasks)
        if "when" in task
        for condition in (
            task["when"] if isinstance(task["when"], list) else [task["when"]]
        )
    }
    assert conditions == {
        "coderabbit_cli_api_key | length > 0",
        "not ansible_check_mode",
        "coderabbit_cli_auth_file.stat.exists | default(false)",
        (
            "(coderabbit_cli_acl_probe_before.stdout.split()[0] | int(base=8)) "
            "!= 0 and "
            "(coderabbit_cli_acl_probe_before.stdout.split()[0] | int(base=8)) "
            "is not divisibleby 64"
        ),
        (
            "(coderabbit_cli_acl_probe_after.stdout.split()[0] | int(base=8)) "
            "== 0 or "
            "(coderabbit_cli_acl_probe_after.stdout.split()[0] | int(base=8)) "
            "is not divisibleby 64"
        ),
    }, "every conditional must gate on the key, check mode, the auth file, or ACLs"


def test_coderabbit_cli_role_restricts_the_credential_file() -> None:
    """Restrict the created credential file to its owner."""
    task = find_yaml_task(
        role_tasks(), "Restrict CodeRabbit CLI credential file permissions"
    )

    assert task_module(task, "ansible.builtin.file") == {
        "path": "{{ coderabbit_cli_install.home_dir }}/.coderabbit/auth.json",
        "mode": "0600",
    }, "the credential file must be owner-read-only"
    assert (
        task.get("when") == "coderabbit_cli_auth_file.stat.exists | default(false)"
    ), "the mode repair must tolerate a missing credential file"


def test_coderabbit_cli_defaults_preserve_user_local_configuration() -> None:
    """Keep home and install paths derived from the managed owner user."""
    defaults = load_yaml_mapping(CODERABBIT_DEFAULTS)

    assert defaults["coderabbit_cli_home_dir"] == "~{{ coderabbit_cli_user }}", (
        "CodeRabbit home must derive from the managed owner"
    )
    assert defaults["coderabbit_cli_install_dir"] == (
        "{{ coderabbit_cli_home_dir }}/.local/bin"
    ), "install directory must remain user-local"
    assert defaults["coderabbit_cli_download_url"] == (
        "https://cli.coderabbit.ai/releases"
    ), "release URL must keep the official default"
    assert not defaults["coderabbit_cli_channel"], "channel must remain opt-in"
    assert defaults["coderabbit_cli_download_retries"] == 3, (
        "download retry default must remain stable"
    )
    assert defaults["coderabbit_cli_download_timeout"] == pytest.approx(300.0), (
        "download timeout default must remain stable"
    )
    assert not defaults["coderabbit_cli_api_key"], (
        "the API key must default to empty: the site passes the secret in"
    )


def test_make_molecule_runs_coderabbit_cli_scenario() -> None:
    """Keep the CodeRabbit Molecule scenario in the repository gate."""
    target_body = extract_make_target(
        MAKEFILE.read_text(encoding="utf-8"),
        "molecule-scenario-coderabbit-cli-rocky10",
    )

    assert (
        "cd ansible/ansible_collections/df12/workstation/roles/coderabbit_cli &&"
        in target_body
    ), "scenario target must run from the CodeRabbit role directory"
    assert "$(MOLECULE) test -s rocky10" in target_body, (
        "scenario target must run the Rocky 10 Molecule scenario"
    )


def test_coderabbit_cli_role_task_file_is_not_a_molecule_scenario() -> None:
    """Guard the role path constant against a scenario-path mix-up."""
    assert (
        CODERABBIT_TASKS
        == REPO_ROOT
        / "ansible/ansible_collections/df12/workstation/roles/coderabbit_cli/tasks/main.yml"
    ), (
        "the role task path must name the role's own tasks/main.yml, not a "
        "Molecule scenario file"
    )
    assert Path(CODERABBIT_TASKS).is_file(), "the role task file must exist"
