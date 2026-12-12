"""Negative controls for the skill layout content-read guard.

Each supported read path must trip the guard. Without these controls, a guard
that silently failed to install itself would let the immutability test pass
while reading marker bytes.
"""

from __future__ import annotations

import collections.abc as cabc
import os
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules import (
    skill_layout_read_guard as guard,
)


@pytest.mark.parametrize(
    "read_marker",
    [
        lambda marker: marker.read_text(encoding="utf-8"),
        lambda marker: marker.read_bytes(),
        lambda marker: marker.open("rb"),
        guard.read_with_builtin_open,
        guard.read_with_io_open,
        lambda marker: os.open(marker, os.O_RDONLY),
        guard.read_with_directory_descriptor,
    ],
    ids=[
        "read_text",
        "read_bytes",
        "path_open",
        "builtin_open",
        "io_open",
        "os_open",
        "os_open_dir_fd",
    ],
)
def test_marker_guard_rejects_a_content_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    read_marker: cabc.Callable[[Path], object],
) -> None:
    """Each supported read path trips the guard, so its silence is meaningful."""
    marker = tmp_path / "SKILL.md"
    marker.write_text("contents\n", encoding="utf-8")

    with monkeypatch.context() as guard_patch:
        attempts = guard.refuse_marker_reads(guard_patch, [marker])
        with pytest.raises(AssertionError, match="read the contents"):
            read_marker(marker)

    assert attempts == [marker], "the guard must record the refused read"
