"""Load the CodeGraph Molecule fixture modules for tests.

The fixture scripts are not an importable package, so the tests load them by
path from the scenario's ``files`` directory. This module is the single loader;
the test modules state their contracts and import it.
"""

from __future__ import annotations

import importlib.util
import sys
import typing as typ

from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import types

SCENARIO_FILES = REPO_ROOT / (
    "ansible/ansible_collections/df12/workstation/roles/agent_tools"
    "/molecule/rocky10-codegraph-daemon/files"
)


def load_fixture_module(name: str) -> types.ModuleType:
    """Load one scenario fixture module by name.

    Parameters
    ----------
    name
        The module's file stem, resolved inside the scenario's files directory.

    Returns
    -------
    types.ModuleType
        The executed fixture module.

    Raises
    ------
    RuntimeError
        If the module file cannot be loaded.
    """
    if str(SCENARIO_FILES) not in sys.path:
        sys.path.insert(0, str(SCENARIO_FILES))
    spec = importlib.util.spec_from_file_location(
        f"{name}_under_test", SCENARIO_FILES / f"{name}.py"
    )
    if spec is None or spec.loader is None:
        msg = f"cannot load {name} from {SCENARIO_FILES}"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    # Register the module before executing it: dataclasses with slots look their
    # defining module up in `sys.modules`, and a future fixture may use one.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
