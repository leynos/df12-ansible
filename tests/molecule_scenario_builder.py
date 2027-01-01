"""Write small Molecule scenarios for the bootstrap contract's own tests.

The modules that test :mod:`molecule_rocky10_bootstrap_contract` build a role
named ``sample`` in a temporary directory from these pieces, so that no case
depends on a scenario of this repository.
"""

from pathlib import Path

from molecule_rocky10_bootstrap_contract import (
    BOOTSTRAP_ROLE,
    BOOTSTRAP_TASK_NAME,
    BOOTSTRAP_TASKS_FROM,
)

BOOTSTRAP = f"""\
- name: {BOOTSTRAP_TASK_NAME}
  ansible.builtin.include_role:
    name: {BOOTSTRAP_ROLE}
    tasks_from: {BOOTSTRAP_TASKS_FROM}
"""
INSTALL = "- name: Install\n  ansible.builtin.dnf: {name: acl}\n"
PROBE = "- name: Probe\n  ansible.builtin.command: /bin/true\n"


def play_of(*tasks: str) -> str:
    """Return one play that runs ``tasks``.

    Returns
    -------
    str
        The playbook text; further play keywords may be appended to it.
    """
    body = "".join(f"    {line}\n" for task in tasks for line in task.splitlines())
    return f"- name: Prepare\n  hosts: all\n  tasks:\n{body}"


def write_role_file(root: Path, relative: str, body: str) -> Path:
    """Write one file of a role named ``sample`` and return its path.

    Returns
    -------
    pathlib.Path
        The file, below ``ansible/roles/sample`` in *root*.
    """
    path = root / "ansible/roles/sample" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{body}", encoding="utf-8")
    return path


def nested(task: str) -> str:
    """Return ``task`` as an entry of a nested section.

    Returns
    -------
    str
        The same text, indented by four spaces.
    """
    return "".join(f"    {line}\n" for line in task.splitlines())
