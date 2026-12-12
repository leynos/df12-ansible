"""Pytest fixtures for fake-uv Molecule fixture tests."""

from __future__ import annotations

import importlib.util
import typing as typ
from pathlib import Path

import pytest

if typ.TYPE_CHECKING:
    from fake_uv_helpers import FakeUvModule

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
