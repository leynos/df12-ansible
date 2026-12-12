"""Negative control for the shared contention harness.

The positive tests assert that lock-wrapped transactions observe a peer write.
That only proves read-after-lock if the harness makes a pre-lock read lose the
write, so this test runs an intentionally incorrect transaction that reads
before locking and asserts it loses it.
"""

from __future__ import annotations

import json
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.modules.lock_contention_support import (
    contend,
)


def test_contend_exposes_a_transaction_that_reads_before_locking(
    tmp_path: Path,
) -> None:
    """A pre-lock read must lose the peer write, so the harness can detect it."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"peer": "original"}))

    def stale_update() -> dict[str, str]:
        """Read before locking, then persist the stale document under the lock."""
        stale = json.loads(path.read_text())
        with config_lock.file_lock(str(path)):
            stale["worker"] = "written"
            path.write_text(json.dumps(stale))
        return stale

    def concurrent_write() -> None:
        """Commit the peer document while the worker waits for the lock."""
        path.write_text(json.dumps({"peer": "kept"}))

    contend(path, stale_update, while_held=concurrent_write)

    document = json.loads(path.read_text())
    assert document == {"peer": "original", "worker": "written"}, (
        "a transaction that reads before locking must overwrite the peer write; "
        "if it observed the peer's document the harness cannot detect the defect"
    )
