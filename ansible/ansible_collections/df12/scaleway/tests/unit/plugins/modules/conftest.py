"""Fixtures for df12.scaleway module unit tests."""

from __future__ import annotations

import threading
import typing as typ

import pytest
from ansible.module_utils import basic
from ansible_collections.df12.buildlimits.tests.unit.plugins.modules import (
    module_test_utils,
)
from ansible_collections.df12.scaleway.plugins.module_utils import block_storage
from ansible_collections.df12.scaleway.tests.unit.plugins.modules.fake_scaleway import (
    FakeScaleway,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@pytest.fixture(autouse=True)
def patch_ansible_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``exit_json`` and ``fail_json`` raise, and poll without delay."""
    monkeypatch.setattr(basic.AnsibleModule, "exit_json", module_test_utils.exit_json)
    monkeypatch.setattr(basic.AnsibleModule, "fail_json", module_test_utils.fail_json)
    monkeypatch.setattr(basic, "_ANSIBLE_ARGS", None)
    monkeypatch.setattr(block_storage, "POLL_SECONDS", 0)


@pytest.fixture
def scaleway() -> cabc.Iterator[FakeScaleway]:
    """Serve a fake Scaleway API on a loopback port.

    Yields
    ------
    FakeScaleway
        The running server.
    """
    server = FakeScaleway()
    thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()
