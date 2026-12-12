"""Tests for the _commit_toml_entry helper.

Run them with:

    PYTHONPATH=ansible pytest \
        ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_commit_toml_entry.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    FakeModule,
)


def test_commit_toml_entry_no_change_does_not_write(
    fake_module: FakeModule, tmp_path: Path
) -> None:
    """With no change and no legacy block the file is not written."""
    config_path = tmp_path / "config.toml"

    changed, data = common._commit_toml_entry(
        fake_module,
        str(config_path),
        "agents",
        name="scribe",
        state="present",
        data={"agents": {"scribe": {"x": 1}}},
        changed=False,
        removed_legacy_block=False,
    )

    assert changed is False, "an unchanged commit must report no change"
    assert data == {"agents": {"scribe": {"x": 1}}}, "data must be returned unchanged"
    assert not config_path.exists(), "no write should occur without a change"


def test_commit_toml_entry_check_mode_does_not_write(tmp_path: Path) -> None:
    """Check mode reports a change without writing the file."""
    config_path = tmp_path / "config.toml"

    changed, _data = common._commit_toml_entry(
        FakeModule(check_mode=True),
        str(config_path),
        "agents",
        name="scribe",
        state="present",
        data={"agents": {"scribe": {"x": 1}}},
        changed=True,
        removed_legacy_block=False,
    )

    assert changed is True, "check mode must still report the pending change"
    assert not config_path.exists(), "check mode must not write the file"


@pytest.mark.parametrize(
    ("changed_in", "removed_legacy_block"),
    [
        pytest.param(False, True, id="legacy_block_only"),
        pytest.param(True, False, id="explicit_change"),
    ],
)
def test_commit_toml_entry_writes_and_reports_changed(
    fake_module: FakeModule,
    tmp_path: Path,
    changed_in: bool,
    removed_legacy_block: bool,
) -> None:
    """Either a real change or a stripped legacy block writes the document.

    Both trigger ``changed=True`` and persist the rendered TOML to disk.
    """
    config_path = tmp_path / "config.toml"

    changed, _data = common._commit_toml_entry(
        fake_module,
        str(config_path),
        "agents",
        name="scribe",
        state="present",
        data={"agents": {"scribe": {"x": 1}}},
        changed=changed_in,
        removed_legacy_block=removed_legacy_block,
    )

    assert changed is True, (
        "legacy-block strip must promote changed to True"
        if removed_legacy_block
        else "a real change must be reported"
    )
    assert "[agents.scribe]" in config_path.read_text(encoding="utf-8"), (
        "expected config_path.read_text(encoding='utf-8') to contain '[agents.scribe]'"
    )
