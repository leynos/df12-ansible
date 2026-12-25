"""Check that this collection's ``bun_global`` shares the trust decision."""

from __future__ import annotations

import json
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import bun_global_state
from ansible_collections.df12.agent_configs.plugins.modules import bun_global
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.module_test_utils import (
    run_module,
)

if typ.TYPE_CHECKING:
    from pathlib import Path


def test_a_package_without_install_scripts_needs_no_trust(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing runs and nothing changes."""
    package = tmp_path / "node_modules/tool"
    package.mkdir(parents=True)
    (package / "package.json").write_text(
        json.dumps({"name": "tool", "version": "1.0.0"})
    )
    monkeypatch.setattr(
        bun_global_state._bun_common,
        "resolve_binary",
        lambda value: pytest.fail("unexpected lookup"),
    )

    result = run_module(
        bun_global,
        {"name": "tool", "global_dir": str(tmp_path), "trust_postinstall": True},
    )

    assert result["changed"] is False, "an idle package reported a change"
