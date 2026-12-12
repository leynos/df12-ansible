"""Shared harness for ``agent_tools`` service behaviour tests.

The harness applies the role to an isolated localhost ``HOME`` with a fake
``systemctl`` earlier on ``PATH`` that requires the user-manager environment a
non-interactive Ansible session must supply, and records every invocation.
Tests assert the service lifecycle the role and ``ansible.builtin.systemd``
perform without a live user manager or a provisioned host. The module is named
``test_*_utils.py`` so it shares the pytest per-file lint ignores while
remaining a helper rather than a test module.
"""

import dataclasses
import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

from agent_tools_codegraph_engine_fixture import (
    CodegraphEngineFixture,
    engine_model_for,
)
from agent_tools_fake_lody import write_fake_lody
from agent_tools_fake_systemctl import (
    FAKE_SYSTEMCTL_LOG_ENV,
    FAKE_SYSTEMCTL_RUNTIME_ENV,
    FAKE_SYSTEMCTL_STATE_ENV,
    FAKE_SYSTEMCTL_STATE_FILE,
    FakeSystemctlState,
)
from agent_tools_fake_systemctl_factory import write_fake_systemctl
from conftest import REPO_ROOT

ROLE_RUN_TIMEOUT_SECONDS = 180


@dataclasses.dataclass(frozen=True, slots=True)
class AgentToolsRoleRunConfig:
    """Inputs that control one localhost ``agent_tools`` role playbook run.

    Parameters
    ----------
    tmp_path : Path
        Directory receiving the generated playbook, fake binaries, and log.
    home_dir : Path
        Isolated home directory supplied to the role; reuse it across runs to
        exercise a second converge against existing managed state.
    lody_enabled : bool, default=False
        Value of the ``agent_tools_enable_lody`` switch.
    role_tasks_from : str, default="main.yml"
        Role task entry point. Focused Lody tests use ``lody_daemon.yml`` to
        avoid replaying unrelated agent-tool installation tasks.
    include_auth_token : bool, default=False
        Whether the playbook supplies ``agent_tools_lody_auth_token``.
    auth_marker : object, default="behaviour-marker"
        Token value stored for the host; ``None`` exercises a null entry.
    verbose : bool, default=False
        Whether to add ``-v`` so verbosity-1 diagnostics render.
    check_mode : bool, default=False
        Whether to run Ansible in check mode.
    manage_codegraph_daemon : bool, default=False
        Value of the ``agent_tools_manage_codegraph_daemon`` switch.
    codegraph_runtime_state : str, default="active"
        Fake CodeGraph ``is-active`` result: ``active``, ``inactive``,
        ``unknown``, or ``error``.
    codegraph_unit_file_state : str | None, default=None
        Fake CodeGraph ``is-enabled`` result; ``None`` reports a silent success.
    ansible_architecture : str | None, default=None
        Play variable overriding the gathered architecture fact.
    bun_package_changed : bool, default=False
        Whether to inject a changed CodeGraph Bun package install result.
    extra_variables : tuple[tuple[str, object], ...], default=()
        Further play variables as ``(name, value)`` pairs, each written as JSON.
    lody_runtime_state : str, default="active"
        Fake ``systemctl is-active`` state for the Lody service.
    engine_fixture : CodegraphEngineFixture | None, default=None
        Fixture-owned engine boundary. When supplied, ``ANSIBLE_ROLES_PATH``
        holds only its rewritten overlay, the play gathers ``min`` and
        ``hardware`` facts but never the ``service_mgr`` subset, and the fake
        manager runs the strict engine model against its unit files.
    preserve_systemctl_state : bool, default=False
        Keep the fake manager's persisted state so a second converge observes
        the transitions the first one wrote.
    engine_initial_states : dict[str, dict[str, object]] | None, default=None
        Per-unit runtime and enablement values the strict engine model
        reports until a transition persists its own state.
    """

    tmp_path: Path
    home_dir: Path
    lody_enabled: bool = False
    role_tasks_from: str = "main.yml"
    include_auth_token: bool = False
    auth_marker: object = "behaviour-marker"
    verbose: bool = False
    check_mode: bool = False
    manage_codegraph_daemon: bool = False
    codegraph_runtime_state: str = "active"
    codegraph_unit_file_state: str | None = None
    ansible_architecture: str | None = None
    bun_package_changed: bool = False
    extra_variables: tuple[tuple[str, object], ...] = ()
    lody_runtime_state: str = "active"
    engine_fixture: CodegraphEngineFixture | None = None
    preserve_systemctl_state: bool = False
    engine_initial_states: dict[str, dict[str, object]] | None = None


def _runtime_environment_variables(config: AgentToolsRoleRunConfig) -> list[str]:
    """Return the shared Lody and systemd environment lines."""
    return [
        f"    agent_tools_enable_lody: {str(config.lody_enabled).lower()}",
        "    agent_tools_systemd_user_environment:",
        f'      XDG_RUNTIME_DIR: "/run/user/{os.getuid()}"',
        f'      DBUS_SESSION_BUS_ADDRESS: "unix:path=/run/user/{os.getuid()}/bus"',
    ]


def _lody_variables(config: AgentToolsRoleRunConfig) -> list[str]:
    """Return the variables a Lody-daemon task run needs."""
    return [
        "    ansible_env:",
        f"      HOME: {json.dumps(str(config.home_dir))}",
        *_runtime_environment_variables(config),
    ]


def _host_fit_default(config: AgentToolsRoleRunConfig) -> list[str]:
    """Return the host-fit override unless the caller supplies one.

    Emitting it only when absent keeps the playbook free of duplicate keys.
    """
    key = "agent_tools_codegraph_daemon_memory_max_above_host_allowed"
    if any(name == key for name, _value in config.extra_variables):
        return []
    return [f"    {key}: true"]


def _codegraph_variables(config: AgentToolsRoleRunConfig) -> list[str]:
    """Return the variables a CodeGraph engine task run needs."""
    manage_codegraph_daemon = str(config.manage_codegraph_daemon).lower()
    return [
        f"    agent_tools_user: {json.dumps(getpass.getuser())}",
        f"    agent_tools_git_root: {json.dumps(str(config.home_dir / 'git'))}",
        "    agent_tools_clone_remote_repos: false",
        "    agent_tools_skill_repositories: []",
        "    agent_tools_deepseek_skill_repositories: []",
        "    agent_tools_run_runtime_config: false",
        "    agent_tools_configure_factory_droid_runtime: false",
        f"    agent_tools_manage_codegraph_daemon: {manage_codegraph_daemon}",
        "    agent_tools_install_droid: false",
        "    agent_tools_enable_droid_server: false",
        *_runtime_environment_variables(config),
        "    agent_tools_deepseek_api_key: test-deepseek-token",
        *_host_fit_default(config),
    ]


def _conditional_variables(config: AgentToolsRoleRunConfig) -> list[str]:
    """Return the optional variables the configuration enables."""
    variables: list[str] = []
    if config.include_auth_token:
        variables.append(
            f"    agent_tools_lody_auth_token: {json.dumps(config.auth_marker)}"
        )
    if config.ansible_architecture:
        variables.append(
            f"    ansible_architecture: {json.dumps(config.ansible_architecture)}"
        )
    if config.bun_package_changed:
        variables.extend((
            "    agent_tools_lody_package_results:",
            '      - name: "@astudioplus/codegraph-mcp"',
            "        changed: true",
        ))
    return variables


def _playbook_variables(config: AgentToolsRoleRunConfig) -> str:
    """Return the playbook ``vars`` body for *config*."""
    if config.role_tasks_from == "lody_daemon.yml":
        variables = _lody_variables(config)
    else:
        variables = _codegraph_variables(config)
    variables.extend(_conditional_variables(config))
    variables.extend(
        f"    {name}: {json.dumps(value)}" for name, value in config.extra_variables
    )
    return "\n".join(variables)


def write_role_playbook(config: AgentToolsRoleRunConfig) -> Path:
    """Write a localhost playbook that applies the ``agent_tools`` role.

    Parameters
    ----------
    config : AgentToolsRoleRunConfig
        Run configuration supplying the play variables.

    Returns
    -------
    Path
        Path of the generated playbook.
    """
    playbook = config.tmp_path / "agent-tools-behaviour.yml"
    gather_subset = (
        '  gather_subset: ["!all", "min", "hardware", "!service_mgr"]\n'
        if config.engine_fixture is not None
        else ""
    )
    playbook.write_text(
        f"""---
- name: Exercise agent_tools service behaviour
  hosts: localhost
  gather_facts: {str(config.role_tasks_from != "lody_daemon.yml").lower()}
{gather_subset}  connection: local
  vars:
{_playbook_variables(config)}
  tasks:
    - name: Apply agent_tools role
      ansible.builtin.include_role:
        name: agent_tools
        tasks_from: {json.dumps(config.role_tasks_from)}
""",
        encoding="utf-8",
    )
    return playbook


def run_agent_tools_role(
    config: AgentToolsRoleRunConfig,
) -> subprocess.CompletedProcess[str]:
    """Apply the role through Ansible and return the playbook result.

    Parameters
    ----------
    config : AgentToolsRoleRunConfig
        Run configuration supplying the home directory, play variables, and
        fake systemd state.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Completed playbook invocation with captured output.

    Raises
    ------
    AssertionError
        If the playbook does not finish within the harness timeout.
    """
    playbook = _prepare_role_run(config)
    command = _role_run_command(config, playbook)
    try:
        return subprocess.run(
            command,
            check=False,
            env=_role_run_environment(config),
            text=True,
            capture_output=True,
            timeout=ROLE_RUN_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        msg = f"agent_tools role run exceeded {ROLE_RUN_TIMEOUT_SECONDS}s"
        raise AssertionError(msg) from exc


def _prepare_role_run(config: AgentToolsRoleRunConfig) -> Path:
    """Create the isolated playbook, home, and fake command fixtures."""
    config.tmp_path.mkdir(parents=True, exist_ok=True)
    config.home_dir.mkdir(parents=True, exist_ok=True)
    if config.role_tasks_from == "lody_daemon.yml":
        (config.home_dir / ".config/systemd/user").mkdir(parents=True, exist_ok=True)
    fake_bin = config.tmp_path / "fake-bin"
    fake_systemctl_log = config.tmp_path / "systemctl.jsonl"
    if _should_install_fake_lody(config):
        write_fake_lody(config.home_dir, config.tmp_path / "lody.jsonl")
    engine_model = (
        engine_model_for(
            config.engine_fixture,
            config.tmp_path,
            config.engine_initial_states,
        )
        if config.engine_fixture is not None
        else None
    )
    write_fake_systemctl(
        fake_bin,
        fake_systemctl_log,
        options=FakeSystemctlState(
            runtime_state=config.codegraph_runtime_state,
            unit_file_state=config.codegraph_unit_file_state,
            lody_runtime_state=config.lody_runtime_state,
            engine_model=engine_model,
        ),
        preserve_state=config.preserve_systemctl_state,
    )
    for directory in (config.tmp_path / "tmp", config.tmp_path / "ansible-local"):
        directory.mkdir(parents=True, exist_ok=True)
    (config.tmp_path / "ansible.cfg").write_text("[defaults]\n", encoding="utf-8")
    return write_role_playbook(config)


def _role_run_environment(config: AgentToolsRoleRunConfig) -> dict[str, str]:
    """Build the scrubbed environment for one isolated Ansible role run."""
    fake_bin = config.tmp_path / "fake-bin"
    local_ansible_directory = config.tmp_path / "ansible-local"
    roles_path = (
        config.engine_fixture.roles_path
        if config.engine_fixture is not None
        else REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles"
    )
    executable_path = os.pathsep.join((
        str(fake_bin),
        "/usr/local/sbin",
        "/usr/local/bin",
        *os.defpath.split(os.pathsep),
    ))
    return {
        "PATH": executable_path,
        "HOME": str(config.home_dir),
        "TMPDIR": str(config.tmp_path / "tmp"),
        "ANSIBLE_CONFIG": str(config.tmp_path / "ansible.cfg"),
        FAKE_SYSTEMCTL_LOG_ENV: str(config.tmp_path / "systemctl.jsonl"),
        FAKE_SYSTEMCTL_STATE_ENV: str(fake_bin / FAKE_SYSTEMCTL_STATE_FILE),
        FAKE_SYSTEMCTL_RUNTIME_ENV: f"/run/user/{os.getuid()}",
        "ANSIBLE_LOCAL_TEMP": str(local_ansible_directory),
        "ANSIBLE_COLLECTIONS_PATH": str(REPO_ROOT / "ansible/ansible_collections"),
        "ANSIBLE_LIBRARY": (
            f"{REPO_ROOT / 'ansible/ansible_collections/df12/packaging/plugins/modules'}:"
            f"{REPO_ROOT / 'ansible/ansible_collections/df12/agent_configs/plugins/modules'}"
        ),
        "ANSIBLE_MODULE_UTILS": str(
            REPO_ROOT
            / "ansible/ansible_collections/df12/agent_configs/plugins/module_utils"
        ),
        "ANSIBLE_ROLES_PATH": str(roles_path),
        "ANSIBLE_NOCOLOR": "true",
        "ANSIBLE_FORCE_COLOR": "false",
    }


def _role_run_command(
    config: AgentToolsRoleRunConfig,
    playbook: Path,
) -> list[str]:
    """Build the Ansible command for one role fixture run."""
    command = [
        sys.executable,
        "-m",
        "ansible.cli.playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
    ]
    if config.check_mode:
        command.append("--check")
    command.append(str(playbook))
    if config.verbose:
        command.append("-v")
    return command


def _should_install_fake_lody(config: AgentToolsRoleRunConfig) -> bool:
    """Return whether this run will exercise authenticated Lody commands."""
    return (
        config.lody_enabled
        and config.include_auth_token
        and config.auth_marker is not None
    )


def read_logged_argv(log_path: Path) -> list[list[str]]:
    """Read argument vectors recorded in a JSON-lines command log.

    Parameters
    ----------
    log_path : Path
        JSON-lines file written by one of the fake command executables.

    Returns
    -------
    list[list[str]]
        Recorded argument vectors in invocation order, or an empty list.
    """
    if not log_path.exists():
        return []
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
