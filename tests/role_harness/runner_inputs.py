"""Render the isolated ansible-runner inputs for a role harness run.

The harness keeps its public surface small, so this module owns the file and
environment preparation it delegates to: the private data directory layout, the
scrubbed Ansible environment, and the wrapper playbook that imports the role,
optionally from a focused task entry point, and records configured registers.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
import sys
import typing as typ

import yaml

from . import collection_paths, playbook_templates, runner_support

# The settings every deployment runs with, native Jinja types among them. Its
# paths are absolute or absent, so a copy behaves as the file does.
REPOSITORY_ANSIBLE_CONFIG: typ.Final = (
    pathlib.Path(__file__).resolve().parents[2] / "ansible/ansible.cfg"
)
ENVIRONMENT_DIRECTORY_NAMES = (
    "home",
    "ansible_home",
    "ansible_local_temp",
    "ansible_remote_temp",
    "ansible_library",
    "ansible_module_utils",
)


def environment_directories(tmp_path: pathlib.Path) -> tuple[pathlib.Path, ...]:
    """Return the directories ansible-runner may write under *tmp_path*.

    Returns
    -------
    tuple[pathlib.Path, ...]
        Home, Ansible state, temp, library, and module-utility directories.
    """
    return tuple(tmp_path / name for name in ENVIRONMENT_DIRECTORY_NAMES)


def _resolve_inside(
    candidate: pathlib.Path, *, repo_root: pathlib.Path, label: str
) -> pathlib.Path:
    """Resolve *candidate* and require it inside *repo_root*.

    Returns
    -------
    pathlib.Path
        Resolved path.

    Raises
    ------
    ValueError
        If the path escapes the repository workspace.
    """
    resolved_path = candidate.resolve(strict=True)
    if not resolved_path.is_relative_to(repo_root):
        msg = f"{label} escapes workspace"
        raise ValueError(msg)
    return resolved_path


def validate_collections_path(
    collections_path: pathlib.Path, *, repo_root: pathlib.Path
) -> pathlib.Path:
    """Resolve *collections_path* and require it inside *repo_root*.

    Returns
    -------
    pathlib.Path
        Resolved collection root.
    """
    return _resolve_inside(
        collections_path, repo_root=repo_root, label="collections_path"
    )


def validate_optional_path(
    candidate: pathlib.Path | None, *, repo_root: pathlib.Path
) -> pathlib.Path | None:
    """Resolve an optional role root and require it inside *repo_root*.

    Returns
    -------
    pathlib.Path | None
        Resolved path, or ``None`` when *candidate* is ``None``.
    """
    if candidate is None:
        return None
    return _resolve_inside(candidate, repo_root=repo_root, label="roles_path")


def role_options(tasks_from: str | None) -> str:
    """Return the optional ``import_role`` options line.

    Returns
    -------
    str
        An indented ``tasks_from`` line, or an empty string when unset.
    """
    if tasks_from is None:
        return ""
    return f"        tasks_from: {json.dumps(tasks_from)}\n"


def outcome_task(outcomes_path: pathlib.Path, registers: tuple[str, ...]) -> str:
    """Return the optional wrapper task that dumps registered outcomes.

    Returns
    -------
    str
        An indented copy task, or an empty string when no registers are given.
    """
    if not registers:
        return ""
    pairs = ", ".join(f"'{register}': {register}" for register in registers)
    expression = f"{{{{ {{{pairs}}} | to_nice_json }}}}"
    # The recorder is diagnostic: its content can differ between runs, so it
    # must not add to the role's changed count or break idempotence checks.
    return (
        "    - name: Record role harness outcomes\n"
        "      ansible.builtin.copy:\n"
        f"        dest: {json.dumps(str(outcomes_path))}\n"
        f"        content: {json.dumps(expression)}\n"
        "      changed_when: false\n"
    )


@dataclasses.dataclass(frozen=True, slots=True)
class RunnerInputPaths:
    """Files and directories written for one harness run.

    Parameters
    ----------
    private_data_dir
        ansible-runner private data directory.
    ansible_config_path
        Isolated ``ansible.cfg`` path.
    inventory_path
        Inventory file pinning localhost to the running interpreter.
    playbook_path
        Wrapper playbook path.
    outcomes_path
        File receiving recorded register outcomes.
    """

    private_data_dir: pathlib.Path
    ansible_config_path: pathlib.Path
    inventory_path: pathlib.Path
    playbook_path: pathlib.Path
    outcomes_path: pathlib.Path


@dataclasses.dataclass(frozen=True, slots=True)
class RunnerInputRun:
    """Role and variables for one harness run.

    Parameters
    ----------
    role
        Role name passed to ``import_role``.
    role_vars
        YAML-safe role variables written as extravars.
    tasks_from
        Optional task entry point inside the role.
    registers
        Register names dumped after the role finishes.
    """

    role: str
    role_vars: dict[str, object]
    tasks_from: str | None
    registers: tuple[str, ...]


def write_runner_inputs(paths: RunnerInputPaths, run: RunnerInputRun) -> None:
    """Write the runner inputs for one harness run."""
    paths.ansible_config_path.parent.mkdir(parents=True, exist_ok=True)
    paths.inventory_path.parent.mkdir(parents=True, exist_ok=True)
    paths.playbook_path.parent.mkdir(parents=True, exist_ok=True)
    paths.ansible_config_path.write_text(
        REPOSITORY_ANSIBLE_CONFIG.read_text(encoding="utf-8"), encoding="utf-8"
    )
    paths.inventory_path.write_text(
        playbook_templates.INVENTORY.format(python=sys.executable),
        encoding="utf-8",
    )
    paths.playbook_path.write_text(
        playbook_templates.WRAPPER_PLAYBOOK.replace(
            "__ROLE_OPTIONS__", role_options(run.tasks_from)
        ).replace("__OUTCOME_TASK__", outcome_task(paths.outcomes_path, run.registers)),
        encoding="utf-8",
    )
    env_dir = paths.private_data_dir / "env"
    env_dir.mkdir(parents=True, exist_ok=True)
    extravars = runner_support.yaml_safe_mapping(run.role_vars) | {
        "role_under_test": run.role,
    }
    if run.tasks_from is not None:
        extravars["role_tasks_from"] = run.tasks_from
    (env_dir / "extravars").write_text(
        yaml.safe_dump(extravars, sort_keys=True),
        encoding="utf-8",
    )


def build_envvars(
    *,
    tmp_path: pathlib.Path,
    collections_path: pathlib.Path,
    roles_path: pathlib.Path | None,
    ansible_config_path: pathlib.Path,
) -> dict[str, str]:
    """Build the scrubbed environment for an isolated ansible-runner run.

    Returns
    -------
    dict[str, str]
        Environment mapping passed to ansible-runner.
    """
    home, ansible_home, local_temp, remote_temp, library_path, module_utils_path = (
        environment_directories(tmp_path)
    )
    envvars = {
        "HOME": str(home),
        "ANSIBLE_HOME": str(ansible_home),
        "ANSIBLE_LOCAL_TEMP": str(local_temp),
        "ANSIBLE_REMOTE_TEMP": str(remote_temp),
        "ANSIBLE_COLLECTIONS_PATH": collection_paths.collection_search_path(
            collections_path
        ),
        "ANSIBLE_CONFIG": str(ansible_config_path),
        "ANSIBLE_LIBRARY": str(library_path),
        "ANSIBLE_MODULE_UTILS": str(module_utils_path),
        # Keep the in-repository collection modules importable while Ansible's
        # writable state, temp dirs, and collection lookup stay under tmp_path.
        "PYTHONPATH": str(collections_path.parent),
    }
    if roles_path is not None:
        envvars["ANSIBLE_ROLES_PATH"] = str(roles_path)
    return envvars
