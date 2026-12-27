"""Test configuration for the repository scripts.

The tests under ``scripts/tests`` import the scheduler modules by their
production module names. This module adds the repository ``scripts``
directory to ``sys.path`` before pytest collects those tests, so the suite
also works when pytest is run without the ``PYTHONPATH=scripts`` that the
Makefile's ``test`` and ``spelling`` targets set, and lends those tests the
helper that imports a module through that path.

The Makefile's ``test`` target collects ``scripts`` under the DF12 interpreter,
as the ``lint`` target already does for the DF12 pylint suite.
"""

import importlib
import sys
import types
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

# Hypothesis fails an example that takes more than 200 ms of wall time, and a
# property whose inputs are slow to draw (HealthCheck.too_slow). On a loaded host
# both measure the load and not the code. Naming no parent keeps the other
# settings already in force, and the health checks already suppressed, such as
# those Hypothesis chooses on a CI host, stay suppressed.
settings.register_profile(
    "df12-ansible",
    deadline=None,
    suppress_health_check={
        *settings().suppress_health_check,
        HealthCheck.too_slow,
    },
)
settings.load_profile("df12-ansible")

SCRIPTS_DIRECTORY = Path(__file__).resolve().parents[1]
# Appended, not prepended. Neither ``tests/`` nor ``scripts/`` carries an
# ``__init__.py``, so ``tests`` is a PEP 420 namespace package spanning both;
# putting ``scripts/`` first would make ``tests.conftest`` resolve to a scripts
# module of that name and break the importers of the root conftest's helpers.
if str(SCRIPTS_DIRECTORY) not in sys.path:
    sys.path.append(str(SCRIPTS_DIRECTORY))


@pytest.fixture(name="scheduler_modules")
def scheduler_modules_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[types.ModuleType, types.ModuleType]:
    """Import the scheduler modules through the same path used by tests.

    Returns
    -------
    tuple[types.ModuleType, types.ModuleType]
        The runner and the scenario-process modules, imported by their
        production names.
    """
    monkeypatch.syspath_prepend(str(SCRIPTS_DIRECTORY))
    importlib.invalidate_caches()
    return (
        importlib.import_module("molecule_scenario_runner"),
        importlib.import_module("molecule_scenario_processes"),
    )
