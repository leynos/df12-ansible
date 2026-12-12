"""Docstring coverage checks for agent configuration helper modules."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCSTRING_TARGETS = [
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/json_file.py",
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/toml_file.py",
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/codex_cli_subagent.py",
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/git_attribute_info.py",
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/module_utils/agent_config_common.py",
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/module_utils/git_attributes.py",
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/module_utils/git_attribute_protocol.py",
]
MODULE_DOCSTRING_REQUIREMENTS = {
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/json_file.py": [
        "load_json_file",
        "atomic_write_text",
        "expand_path",
    ],
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/toml_file.py": [
        "atomic_write_text",
        "expand_path",
        "read_text",
    ],
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/mcp_cli_registry.py": [
        "managed",
        "operator",
        "lock",
        "atomic",
    ],
    REPO_ROOT
    / "ansible/ansible_collections/df12/agent_configs/plugins/modules/git_attribute_info.py": [
        "git_attributes",
        "git_attribute_protocol",
        "changed: false",
    ],
}


def test_agent_config_helpers_have_docstrings() -> None:
    """Verify that agent config helpers have docstrings."""
    missing: list[str] = []
    for path in DOCSTRING_TARGETS:
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.ClassDef, ast.FunctionDef))
                and ast.get_docstring(node) is None
            ):
                missing.append(
                    f"{path.relative_to(REPO_ROOT)}:{node.lineno}:{node.name}"
                )

    assert not missing, "missing docstrings:\n" + "\n".join(sorted(missing))


def test_structured_file_modules_have_module_docstrings() -> None:
    """Verify that structured file modules have module docstrings."""
    missing: list[str] = []
    for path, required_terms in MODULE_DOCSTRING_REQUIREMENTS.items():
        tree = ast.parse(path.read_text())
        docstring = ast.get_docstring(tree)
        if docstring is None:
            missing.append(f"{path.relative_to(REPO_ROOT)}: missing module docstring")
            continue
        for term in required_terms:
            if term not in docstring:
                missing.append(
                    f"{path.relative_to(REPO_ROOT)}: module docstring missing {term}"
                )

    assert not missing, "module docstring issues:\n" + "\n".join(sorted(missing))
