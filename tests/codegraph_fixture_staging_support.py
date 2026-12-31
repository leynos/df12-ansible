"""Load the scenario-owned staging modules and drive their entrypoints.

The modules are fixture interfaces beside the Molecule scenario that runs
them, not importable package code, so tests load them by path and drive them
through the repository's in-process module harness.
"""

from __future__ import annotations

import importlib.util
import sys
import typing as typ
from pathlib import Path

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    module_test_utils,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import types

# The scenario's module path moved with the public role under the df12.workstation
# collection, so the segments are spelled out to keep each line within the limit.
LIBRARY = (
    Path(__file__).resolve().parent.parent
    / "ansible"
    / "ansible_collections"
    / "df12"
    / "workstation"
    / "roles"
    / "agent_tools"
    / "molecule"
    / "rocky10-codegraph-daemon"
    / "library"
)


def load_module(name: str) -> types.ModuleType:
    """Load the library module *name* afresh by path.

    Returns
    -------
    types.ModuleType

    Raises
    ------
    RuntimeError
        Raised when the module cannot be loaded.
    """
    path = LIBRARY / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", path)
    if spec is None or spec.loader is None:
        msg = f"cannot load {path}"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run(
    module: types.ModuleType,
    args: cabc.Mapping[str, object],
    *,
    check_mode: bool = False,
) -> dict[str, object]:
    """Run the entrypoint and return its success payload.

    Returns
    -------
    dict[str, object]
    """
    payload = dict(args)
    if check_mode:
        payload["_ansible_check_mode"] = True
    module_test_utils.set_module_args(payload)
    with pytest.raises(module_test_utils.AnsibleExitJsonError) as raised:
        module.main()
    return typ.cast("dict[str, object]", raised.value.args[0])


def fail(
    module: types.ModuleType, args: cabc.Mapping[str, object]
) -> dict[str, object]:
    """Run the entrypoint and return its failure payload.

    Returns
    -------
    dict[str, object]
    """
    module_test_utils.set_module_args(dict(args))
    with pytest.raises(module_test_utils.AnsibleFailJsonError) as raised:
        module.main()
    return typ.cast("dict[str, object]", raised.value.args[0])


__all__ = ["basic", "fail", "load_module", "run"]
