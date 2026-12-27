"""Pytest fixtures for fake-uv Molecule fixture tests."""

from __future__ import annotations

import importlib.util
import typing as typ
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

if typ.TYPE_CHECKING:
    from fake_uv_helpers import FakeUvModule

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

FAKE_UV_PATH = Path(__file__).resolve().parents[1] / "files" / "fake-uv.py"


@pytest.fixture
def fake_uv() -> FakeUvModule:
    """Load the fake uv fixture as an importable module."""
    spec = importlib.util.spec_from_file_location("fake_uv", FAKE_UV_PATH)
    if spec is None:
        raise AssertionError("fake-uv module spec should be loadable")
    if spec.loader is None:
        raise AssertionError("fake-uv module spec should include a loader")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return typ.cast("FakeUvModule", module)
