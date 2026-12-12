"""Load the admission scenario's cached-work fixture modules under test.

The fixture drivers import the pinned package only inside Molecule. This
helper installs a stub for the one module they import and executes a driver
by path, so unit tests can exercise the fixture code without the package and
without repeating the stub in every test module.
"""

from __future__ import annotations

import importlib.util
import sys
import types
import typing as typ

from conftest import REPO_ROOT

if typ.TYPE_CHECKING:
    import pytest

FIXTURE_FILES = (
    REPO_ROOT
    / "ansible/ansible_collections/df12/buildlimits/roles/admission"
    / "molecule/rocky10/files"
)


def load_fixture(
    monkeypatch: pytest.MonkeyPatch, module_name: str, filename: str
) -> types.ModuleType:
    """Load one fixture driver with the pinned package's client stubbed.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Fixture-scoped patching, so the stub and import path are reverted.
    module_name : str
        The name the loaded module is registered under.
    filename : str
        The driver's file name inside the scenario's fixture directory.

    Returns
    -------
    types.ModuleType
        The executed fixture module.

    Raises
    ------
    RuntimeError
        If the driver cannot be loaded from its path.
    """
    monkeypatch.syspath_prepend(str(FIXTURE_FILES))
    status_client = types.ModuleType("buildlimits.status_client")
    status_client.__dict__["StatusQueryError"] = type(
        "StatusQueryError", (Exception,), {}
    )
    status_client.__dict__["query"] = lambda: {}
    config = types.ModuleType("buildlimits.config")
    config.__dict__["runtime_dir"] = lambda: FIXTURE_FILES
    monkeypatch.setitem(sys.modules, "buildlimits", types.ModuleType("buildlimits"))
    monkeypatch.setitem(sys.modules, "buildlimits.status_client", status_client)
    monkeypatch.setitem(sys.modules, "buildlimits.config", config)
    driver = FIXTURE_FILES / filename
    spec = importlib.util.spec_from_file_location(module_name, driver)
    if spec is None or spec.loader is None:
        msg = f"cannot load {driver}"
        raise RuntimeError(msg)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
