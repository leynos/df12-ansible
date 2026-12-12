"""Shared harness for localhost coderabbit_cli role behaviour tests.

The behaviour and concurrency suites both apply the role through
``ansible-playbook`` against a temporary home directory and a local release
fixture. Keeping that harness here lets each suite stay focused on the
outcomes it asserts, and keeps both modules below the Pylint line ceiling.

Examples
--------
Build a run configuration and apply the role:

>>> config = RoleRunConfig(  # doctest: +SKIP
...     tmp_path=tmp_path,
...     home_dir=tmp_path / "home",
...     release_root=tmp_path / "releases",
...     api_key="example-key",
... )
>>> result = run_role(config)  # doctest: +SKIP
>>> result.returncode  # doctest: +SKIP
0
"""

from __future__ import annotations

import dataclasses
import getpass
import json
import os
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] - the harness executes ansible-playbook.
import sys
import typing as typ

from coderabbit_cli_test_utils import REPO_ROOT
from coderabbit_installer_test_utils import write_release_fixture

if typ.TYPE_CHECKING:
    from pathlib import Path


@dataclasses.dataclass(frozen=True, slots=True)
class RoleRunConfig:
    """Inputs that control one localhost coderabbit_cli role playbook run.

    Parameters
    ----------
    tmp_path : Path
        Directory receiving the generated playbook and temporary fixtures.
    home_dir : Path
        Home directory supplied to the role for managed CLI state.
    release_root : Path
        Local release-fixture directory used as the installer download source.
    api_key : str | None
        Optional authentication key; ``None`` exercises the unauthenticated path.
    install_dir : Path | None, default=None
        Install directory supplied to the role, or ``None`` to leave the role's
        ``{{ coderabbit_cli_home_dir }}/.local/bin`` default in place.
    include_idempotence_assertion : bool, default=False
        Whether the generated playbook reruns the role and asserts that the
        installer remains unchanged.
    script : str | None, default=None
        Optional replacement for the fake ``coderabbit`` executable. ``None``
        uses the shared successful fixture.
    download_url : str | None, default=None
        Optional release URL override. ``None`` serves the local fixture.
    """

    tmp_path: Path
    home_dir: Path
    release_root: Path
    api_key: str | None
    install_dir: Path | None = None
    include_idempotence_assertion: bool = False
    script: str | None = None
    download_url: str | None = None


def write_role_release_fixture(release_root: Path, script: str | None = None) -> None:
    """Write a local CodeRabbit release archive with auth and review stubs.

    The auth stub deliberately does not set its own umask. It creates the
    credential file with the permissions inherited from the role, so the
    behaviour tests can prove that the role, not the fixture, keeps
    ``auth.json`` private. The short hold after publication widens the window
    in which a permission monitor can observe the file.

    Parameters
    ----------
    release_root : Path
        Root directory for the fake CodeRabbit release tree.
    """
    write_release_fixture(
        release_root,
        version="v0.0.0-behaviour",
        executable_mode=stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
        script=script
        or (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'if [ "${1:-}" = "-V" ] || [ "${1:-}" = "--version" ]; then\n'
            "  printf 'coderabbit 0.0.0-behaviour\\n'\n"
            "  exit 0\n"
            "fi\n"
            'if [ "${1:-}" = "auth" ] && [ "${2:-}" = "login" ] && '
            '[ "${3:-}" = "--api-key" ]; then\n'
            '  mkdir -p "$HOME/.coderabbit"\n'
            # The same-home concurrency test creates this marker so both
            # attempts are inside the CLI before either publishes auth.json.
            # A peer that never arrives fails the run rather than proceeding
            # alone, so the test cannot pass with only one authentication.
            # The deadline is generous because a loaded host can stretch
            # Ansible startup well past the usual few seconds.
            # Every other run sees no marker and proceeds immediately.
            '  if [ -e "$HOME/.coderabbit/.await-peer" ]; then\n'
            '    : > "$HOME/.coderabbit/attempt.$$"\n'
            "    deadline=$(( $(date +%s) + 120 ))\n"
            '    while [ "$(ls "$HOME/.coderabbit"/attempt.* 2>/dev/null'
            ' | wc -l)" -lt 2 ]; do\n'
            '      if [ "$(date +%s)" -ge "$deadline" ]; then\n'
            "        printf 'peer attempt never arrived\\n' >&2\n"
            "        exit 1\n"
            "      fi\n"
            "      sleep 0.05\n"
            "    done\n"
            "  fi\n"
            '  auth_tmp="$HOME/.coderabbit/auth.json.$$"\n'
            # The mode is read at creation time, before anything writes to
            # the file, so a monitor cannot miss a short-lived change.
            '  : > "$auth_tmp"\n'
            '  printf \'%s\\n\' "$(stat -c %a "$auth_tmp")"'
            ' >> "$HOME/.coderabbit/creation-modes.txt"\n'
            '  printf \'{"provider":"apiKey",'
            '"workspaceId":"behaviour"}\\n\' > "$auth_tmp"\n'
            '  mv -f "$auth_tmp" "$HOME/.coderabbit/auth.json"\n'
            "  sleep 0.3\n"
            "  exit 0\n"
            "fi\n"
            'if [ "${1:-}" = "review" ] && [ "${2:-}" = "--agent" ]; then\n'
            "  printf '{\"findings\":[]}\\n'\n"
            "  exit 0\n"
            "fi\n"
            "printf 'fake coderabbit fixture\\n'\n"
        ),
    )


def build_ansible_env(home_dir: Path) -> dict[str, str]:
    """Return Ansible environment variables for localhost role execution.

    Parameters
    ----------
    home_dir : Path
        Home directory the role should manage.

    Returns
    -------
    dict[str, str]
        Environment mapping for the ``ansible-playbook`` child process.
    """
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home_dir),
        "ANSIBLE_ROLES_PATH": str(
            REPO_ROOT / "ansible/ansible_collections/df12/workstation/roles"
        ),
        "ANSIBLE_COLLECTIONS_PATH": str(REPO_ROOT / "ansible/ansible_collections"),
        "ANSIBLE_NOCOLOR": "true",
        "ANSIBLE_FORCE_COLOR": "false",
        "PYTHONPATH": str(REPO_ROOT / "ansible"),
    }


def _role_overrides(config: RoleRunConfig) -> dict[str, str]:
    """Return the role variables the generated playbook must override.

    Returns
    -------
    dict[str, str]
        Override names mapped to the values the role should receive.
    """
    overrides = {
        "coderabbit_cli_home_dir": str(config.home_dir),
        "coderabbit_cli_download_url": (
            config.download_url or config.release_root.as_uri()
        ),
    }
    if config.install_dir is not None:
        overrides["coderabbit_cli_install_dir"] = str(config.install_dir)
    return overrides


def _render_play_vars(config: RoleRunConfig, owner_user: str) -> str:
    """Render the play-level variables for the generated playbook.

    Returns
    -------
    str
        YAML lines indented for a play-level ``vars`` block.
    """
    lines = [f"    coderabbit_cli_user: {json.dumps(owner_user)}"]
    lines.extend(
        f"    {name}: {json.dumps(value)}"
        for name, value in _role_overrides(config).items()
    )
    if config.api_key is not None:
        lines.append(f"    coderabbit_cli_api_key: {json.dumps(config.api_key)}")
    return "\n".join(lines)


def _render_rerun_vars(config: RoleRunConfig, owner_user: str) -> str:
    """Render the idempotence rerun's explicit variable block.

    The rerun restates every override, including the install directory, so a
    second application cannot silently fall back to a different path.

    Returns
    -------
    str
        YAML lines indented for the rerun task's ``vars`` block.
    """
    lines = [f"        coderabbit_cli_user: {json.dumps(owner_user)}"]
    lines.extend(
        f"        {name}: {json.dumps(value)}"
        for name, value in _role_overrides(config).items()
    )
    return "\n".join(lines)


def write_role_playbook(config: RoleRunConfig) -> Path:
    """Write a localhost playbook that applies the coderabbit_cli role.

    Parameters
    ----------
    config : RoleRunConfig
        Run configuration describing the home directory, release fixture, and
        optional authentication key.

    Returns
    -------
    Path
        Path to the generated playbook.
    """
    owner_user = getpass.getuser()
    idempotence_tasks = ""
    if config.include_idempotence_assertion:
        assert config.api_key is not None, (  # ruff: ignore[assert] - test helper assertion
            "an idempotence rerun needs a configured API key"
        )
        rerun_vars = _render_rerun_vars(config, owner_user)
        idempotence_tasks = f"""
    - name: Rerun CodeRabbit CLI role to verify idempotence
      ansible.builtin.include_role:
        name: coderabbit_cli
      vars:
{rerun_vars}

    - name: Assert installer is skipped after the first converge
      ansible.builtin.assert:
        that:
          - coderabbit_cli_install is not changed
        fail_msg: CodeRabbit CLI installer did not remain idempotent
"""
    playbook = config.tmp_path / "coderabbit-cli-behaviour.yml"
    playbook.write_text(
        f"""---
- name: Exercise coderabbit_cli role behaviour
  hosts: localhost
  gather_facts: true
  connection: local
  vars:
    ansible_python_interpreter: {json.dumps(sys.executable)}
{_render_play_vars(config, owner_user)}
  tasks:
    - name: Apply CodeRabbit CLI role
      ansible.builtin.include_role:
        name: coderabbit_cli
{idempotence_tasks}
""",
        encoding="utf-8",
    )
    return playbook


def ansible_playbook_argv(playbook: Path) -> list[str]:
    """Return the Ansible CLI invocation for *playbook*.

    Parameters
    ----------
    playbook : Path
        Playbook to execute.

    Returns
    -------
    list[str]
        Argument vector for the ``ansible-playbook`` module entry point.
    """
    return [
        sys.executable,
        "-m",
        "ansible.cli.playbook",
        "-i",
        "localhost,",
        "-c",
        "local",
        str(playbook),
    ]


def run_ansible_playbook(
    playbook: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run *playbook* via the Ansible CLI and return the completed process.

    The child runs under a permissive ``022`` umask so the permission tests
    prove that the role's own ``umask 077`` protects ``auth.json`` rather than
    an inherited restrictive umask.

    Parameters
    ----------
    playbook : Path
        Playbook to execute.
    env : dict[str, str]
        Environment for the child process.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Completed process with captured text output.

    Raises
    ------
    AssertionError
        If the playbook does not complete within 180 seconds.
    """
    try:
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - the argv is built from repository constants.
            ansible_playbook_argv(playbook),
            check=False,
            env=env,
            text=True,
            capture_output=True,
            timeout=180,
            umask=0o022,
        )
    except subprocess.TimeoutExpired as exc:
        msg = "Ansible playbook did not complete within 180 seconds"
        raise AssertionError(msg) from exc


def prepare_role_run(config: RoleRunConfig) -> tuple[Path, dict[str, str]]:
    """Create the fixtures and playbook for one role run.

    Parameters
    ----------
    config : RoleRunConfig
        Run configuration to materialise.

    Returns
    -------
    tuple[Path, dict[str, str]]
        The generated playbook and the environment for its child process.
    """
    config.home_dir.mkdir(parents=True, exist_ok=True)
    write_role_release_fixture(config.release_root, config.script)
    playbook = write_role_playbook(config)
    return playbook, build_ansible_env(config.home_dir)


def run_role(config: RoleRunConfig) -> subprocess.CompletedProcess[str]:
    """Apply the role through Ansible and return the playbook result.

    Parameters
    ----------
    config : RoleRunConfig
        Run configuration to apply.

    Returns
    -------
    subprocess.CompletedProcess[str]
        Completed process with captured text output.
    """
    playbook, env = prepare_role_run(config)
    return run_ansible_playbook(playbook, env)
