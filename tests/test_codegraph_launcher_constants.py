"""Keep the managed launcher's fixed values in step with the role.

The launcher hard-codes the engine's unit, user, group, socket, install
directory and version, and the role declares the same values in
``vars/main.yml``. Neither side reads the other at run time, so a change to one
alone would leave clients refusing a correctly provisioned engine, or trusting
an engine the role no longer provisions. The test reads the launcher's
assignments statically, so it needs no importable launcher.

Run with::

    uv run pytest tests/test_codegraph_launcher_constants.py
"""

import ast
from pathlib import Path

import pytest
from test_yaml_task_utils import load_yaml_mapping

ROLE_DIR = (
    Path(__file__).resolve().parents[1]
    / "ansible/ansible_collections/df12/workstation/roles/agent_tools"
)
LAUNCHER_PACKAGE = ROLE_DIR / "files/codegraph_mcp"
CONSTANTS = ROLE_DIR / "vars/main.yml"
# (launcher module, launcher constant, role variable)
PAIRS = (
    ("common.py", "ENGINE_UNIT", "agent_tools_codegraph_engine_unit"),
    ("common.py", "ENGINE_USER", "agent_tools_codegraph_engine_user"),
    ("common.py", "ENGINE_GROUP", "agent_tools_codegraph_engine_group"),
    ("common.py", "ENGINE_SOCKET", "agent_tools_codegraph_engine_socket"),
    ("common.py", "ENGINE_INSTALL_DIR", "agent_tools_codegraph_engine_install_dir"),
    ("workspace.py", "ENGINE_VERSION", "agent_tools_codegraph_engine_version"),
)


def _string_constant(module: str, name: str) -> str:
    """Return the string literal assigned to *name* at module level."""
    tree = ast.parse((LAUNCHER_PACKAGE / module).read_text(encoding="utf-8"))
    values: list[str] = []
    for node in tree.body:
        match node:
            case ast.Assign(
                targets=[ast.Name(id=assigned)],
                value=ast.Constant(value=str() as value),
            ) if assigned == name:
                values.append(value)
    assert len(values) == 1, f"{module} must assign {name} one string literal"
    return values[0]


@pytest.mark.parametrize(
    ("module", "constant", "variable"), PAIRS, ids=[pair[1] for pair in PAIRS]
)
def test_launcher_constant_matches_the_role(
    module: str, constant: str, variable: str
) -> None:
    """Each fixed launcher value must equal the role's deployment constant."""
    expected = load_yaml_mapping(CONSTANTS)[variable]
    assert _string_constant(module, constant) == expected, (
        f"{module}:{constant} must equal vars/main.yml:{variable} ({expected!r})"
    )
