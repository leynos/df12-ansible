"""Unit contracts for the cached-work fixtures' adapter diagnostics.

The adapter emits heartbeat lines while a build waits. The fixtures do not
read those lines until a wait fails, so the lines must not be held in a pipe
that nobody drains: a heartbeat interval short enough to fill it would block
the build the exercise is waiting on, however successful the recovery.
"""

from __future__ import annotations

import types
from pathlib import Path

import pytest
from cached_fixture_modules import load_fixture

NOISY_LINES = 40_000
NOISY_ADAPTER = (
    "#!/bin/sh\n"
    "i=0\n"
    'while [ "$i" -lt {lines} ]; do\n'
    '  echo "[build-limits] waiting for a compile slot (0 ahead, $i s)" >&2\n'
    "  i=$((i + 1))\n"
    "done\n"
    "exit 3\n"
)


@pytest.fixture(name="driver")
def driver_fixture(monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    """Load the build module with its scenario-only package stubbed."""
    return load_fixture(monkeypatch, "cached_build_under_test", "cached_build.py")


def test_a_noisy_adapter_never_blocks_on_unread_diagnostics(
    driver: types.ModuleType, tmp_path: Path
) -> None:
    """Heartbeats written while queued cannot fill a pipe nobody reads."""
    adapter = tmp_path / "noisy-adapter"
    adapter.write_text(NOISY_ADAPTER.format(lines=NOISY_LINES), encoding="utf-8")
    adapter.chmod(0o755)

    process = driver.start(str(adapter), tmp_path, None)

    assert process.wait(timeout=20) == 3, (
        "the adapter must finish writing diagnostics that nobody read"
    )
    diagnostics = driver.refusal(process)
    assert "returncode=3" in diagnostics, diagnostics
    assert f"0 ahead, {NOISY_LINES - 1} s" in diagnostics, (
        "the last heartbeat line must be retained for a failed wait"
    )
