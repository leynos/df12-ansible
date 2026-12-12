"""Shared test helpers for the coderabbit_cli Ansible role.

This module provides repository path constants and Makefile target extraction
for the test suite. Task-shape inspection lives in ``test_yaml_task_utils.py``
(``load_yaml_tasks``, ``find_yaml_task``, ``task_module``) and its companion
``yaml_task_modules.py`` (``iter_task_modules``), and the installer harness
lives in ``coderabbit_installer_test_utils.py``; all are imported directly by
the modules that need them rather than re-exported here, so this file stays a
set of CodeRabbit-specific path facts. Raw-text task helpers
(``flatten_tasks``, ``extract_task``) live in ``ansible_test_utils.py``.
Behavioural runtime coverage lives in ``test_coderabbit_cli_role_behaviour.py``
and installer execution tests live in ``test_coderabbit_cli_installer.py``.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CODERABBIT_DEFAULTS = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/coderabbit_cli"
    "/defaults/main.yml"
)
CODERABBIT_TASKS = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/workstation/roles/coderabbit_cli/tasks/main.yml"
)
MAKEFILE = REPO_ROOT / "Makefile"


def extract_make_target(content: str, name: str) -> str:
    """Return the recipe body for the Makefile target named *name*.

    Returns
    -------
    str
        Recipe text belonging to the named target.
    """
    match = re.search(
        rf"(?ms)^{re.escape(name)}:[^\n]*\n(?P<body>.*?)(?=^[^\t\n][^:\n]*:|\Z)",
        content,
    )
    assert match, f"expected Makefile target named {name!r} to exist"  # ruff: ignore[assert] - test helper assertion
    return match.group("body")
