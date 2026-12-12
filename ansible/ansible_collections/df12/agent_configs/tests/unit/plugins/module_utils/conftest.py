"""Pytest fixtures for the module-utility unit tests.

The importable helpers — ``FakeModule``, ``ModuleFailureError``,
``RecordingModule``, ``assert_equal``, and ``assert_is`` — live in
``test_support``; this file holds only fixtures. It must not import from
``agent_config_common``.
"""

from __future__ import annotations

import typing as typ

import pytest
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils import (
    test_support,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def fake_module() -> test_support.FakeModule:
    """Provide the default fake module used by helper tests.

    Returns
    -------
    test_support.FakeModule
        An Ansible-compatible fake module with check mode disabled.
    """
    return test_support.FakeModule()


@pytest.fixture
def settings_path(tmp_path: Path) -> Path:
    """Provide a temporary settings JSON path.

    Parameters
    ----------
    tmp_path
        Pytest's isolated temporary directory for this test.

    Returns
    -------
    Path
        The path at which settings fixtures can be written.
    """
    return tmp_path / "settings.json"
