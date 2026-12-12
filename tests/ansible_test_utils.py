"""Shared helpers for tests that inspect Ansible task files.

This module is imported directly by the role regression tests that still work
on raw task text, notably ``test_node_packages_role.py`` and the
``test_agent_tools_*`` modules. Use ``flatten_tasks`` when assertions need
tasks nested inside Ansible ``block``, ``rescue``, or ``always`` sections, and
``extract_task`` when a test must capture the raw YAML body of a named task
from a tasks file.

Role-contract tests that need typed fields rather than raw YAML text use
``test_yaml_task_utils.py`` instead: its helpers parse a task file with
``yaml.safe_load`` and inspect the resulting mappings, so a task that keeps its
prose while changing its wiring still fails the suite.
"""

import re
import typing as typ


def flatten_tasks(tasks: list[dict[str, typ.Any]]) -> list[dict[str, typ.Any]]:
    """Return top-level tasks and nested block/rescue/always tasks.

    Recurses into ``block``, ``rescue``, and ``always`` keys. Depth is
    bounded by the nesting depth of the task file, which by Ansible
    convention is shallow (typically one or two levels).

    Parameters
    ----------
    tasks
        Top-level Ansible tasks, including any nested task sections.

    Returns
    -------
    list[dict[str, typ.Any]]
        Top-level tasks followed by each nested ``block``, ``rescue``, and
        ``always`` task in traversal order.
    """
    flattened: list[dict[str, typ.Any]] = []
    for task in tasks:
        flattened.append(task)
        for block_name in ("block", "rescue", "always"):
            flattened.extend(flatten_tasks(task.get(block_name) or []))
    return flattened


def extract_task(content: str, name: str) -> str:
    """Return the YAML body of the task identified by *name*.

    Scans *content* (a raw tasks YAML string) for a ``- name: <name>``
    header and returns everything up to the next task header or end of
    string.

    Parameters
    ----------
    content
        Raw YAML text containing a sequence of named Ansible tasks.
    name
        Exact task name whose YAML body is required.

    Returns
    -------
    str
        YAML body between the named task header and the next task header or
        end of ``content``.

    Raises
    ------
    AssertionError
        If ``content`` does not contain a task named ``name``.
    """
    match = re.search(
        rf"(?ms)^- name: {re.escape(name)}\n(?P<body>.*?)(?=^- name: |\Z)", content
    )
    if match is None:
        message = f"expected task named {name!r} to exist"
        raise AssertionError(message)
    return match.group("body")
