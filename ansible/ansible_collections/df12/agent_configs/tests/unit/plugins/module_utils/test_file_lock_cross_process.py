"""Cross-process tests for advisory locking of configuration transactions."""

from __future__ import annotations

import json
import multiprocessing
import os
import time
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
)

if typ.TYPE_CHECKING:
    from multiprocessing.synchronize import Barrier


def _locked_json_update(path: str, key: str, barrier: Barrier) -> None:
    """Add one key to a JSON document under the sibling lock."""
    barrier.wait(timeout=10)
    with config_lock.file_lock(path):
        config_path = Path(path)
        document = (
            json.loads(config_path.read_text(encoding="utf-8"))
            if config_path.exists()
            else {}
        )
        # Hold the lock long enough that an unlocked writer would read the
        # pre-change document and lose its own update.
        time.sleep(0.05)
        document[key] = True
        replacement = config_path.with_name(f"{config_path.name}.{os.getpid()}.tmp")
        replacement.write_text(json.dumps(document), encoding="utf-8")
        replacement.replace(config_path)


def test_file_lock_serializes_concurrent_processes(tmp_path: Path) -> None:
    """Two processes each keep their own key in one JSON document."""
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    context = multiprocessing.get_context("fork")
    barrier = context.Barrier(2)
    processes = [
        context.Process(target=_locked_json_update, args=(str(path), key, barrier))
        for key in ("alpha", "beta")
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
        assert process.exitcode == 0, "each locked writer should finish cleanly"

    assert json.loads(path.read_text(encoding="utf-8")) == {
        "alpha": True,
        "beta": True,
    }, "the lock should serialize both read-modify-write transactions"
