"""Test the absent-state decision that guards the configuration lock.

An absent-state transaction whose parent directory is missing reports no change
without taking the lock, so the decision that establishes "missing" is the only
thing standing between an unreadable parent and a silent no-change result.
"""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_module_lock,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    ModuleFailureError,
    RecordingModule,
)


def _events(module: RecordingModule) -> list[dict[str, object]]:
    """Decode the structured log events recorded by a fake module."""
    return [json.loads(line) for line in module.logs]


def test_absent_state_parent_permission_error_fails_the_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An undecidable parent fails the module instead of skipping the write."""
    parent = tmp_path / "config"
    path = parent / "settings.json"
    real_stat = Path.stat

    def deny_parent(candidate: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        """Raise a permission error when the check inspects the parent."""
        if candidate == parent:
            message = "Permission denied"
            raise PermissionError(13, message, str(candidate))
        return real_stat(candidate, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", deny_parent)
    module = RecordingModule()

    with pytest.raises(PermissionError):
        config_module_lock.parent_missing_for_absent(str(path), state="absent")

    with pytest.raises(ModuleFailureError, match="absent_state failed"):
        config_module_lock.absent_state_skips_transaction(
            module, str(path), state="absent"
        )

    failure = _events(module)[-1]
    assert failure["operation"] == "absent_state_failed", (
        "an undecidable parent should be reported as an absent-state failure"
    )
    assert failure["path"] == str(path), (
        "the failure should name the configuration file it could not check"
    )


def test_absent_state_symlink_loop_parent_fails_the_module(tmp_path: Path) -> None:
    """A parent loop is undecidable, not missing, and fails the transaction."""
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    path = loop / "settings.json"
    module = RecordingModule()

    # Every OSError but the two absence errnos must propagate, so a narrowed
    # match would assert less than the contract; the errno check narrows it.
    with pytest.raises(OSError) as raised:  # ruff: ignore[pytest-raises-too-broad] - any other OSError must propagate.
        config_module_lock.parent_missing_for_absent(str(path), state="absent")

    assert raised.value.errno == errno.ELOOP, (
        "a symbolic-link loop must propagate instead of reading as absent"
    )

    with pytest.raises(ModuleFailureError, match="absent_state failed"):
        config_module_lock.absent_state_skips_transaction(
            module, str(path), state="absent"
        )

    failure = _events(module)[-1]
    assert failure["operation"] == "absent_state_failed", (
        "a symbolic-link loop should be reported as an absent-state failure"
    )
