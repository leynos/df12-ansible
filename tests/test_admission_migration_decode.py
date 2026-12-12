"""Prove the migration decode reads compressed archive members.

A persistent timer firing can move sealed history into
``cache-outcomes.archive`` before the Molecule migration check runs. This case
puts every seeded row only in an XZ archive member, so a decode that skipped
the archive would lose them and the production predicate would fail.
"""

from __future__ import annotations

import json
import lzma
import typing as typ
from pathlib import Path

import yaml
from admission_package_install import (
    ADMISSION_ROLE,
    _disposable_collection,
    role_defaults,
    task_named,
)
from role_harness import RoleHarness, RoleHarnessConfig

RETENTION = ADMISSION_ROLE / "molecule/rocky10/tasks/retention.yml"
TASKS = (
    "Find the sealed retained record files",
    "Read the active and sealed retained record files",
    "Find the compressed retained archive members",
    "Read the compressed retained archive members",
    "Decode the retained record documents",
)
HEADER = {
    "format": "buildlimits-cache-outcomes",
    "version": 1,
    "salt_id": "a" * 64,
    "written_at": "2026-01-01T00:00:00Z",
}
ROW = {
    "kind": "window_summary",
    "observed_at": "2026-01-01T00:01:00Z",
    "server_version": "0.14.0",
    "window_groups": 1,
    "requests_not_compile": 0,
    "requests_not_cacheable": 0,
    "predicted_not_compile": 0,
    "predicted_declined": 0,
    "predicted_cacheable": 1,
}


def _document() -> bytes:
    """Return one header and row as newline-terminated JSON Lines.

    Returns
    -------
    bytes
        The encoded document.
    """
    lines = [json.dumps(value, separators=(",", ":")) for value in (HEADER, ROW)]
    return ("\n".join(lines) + "\n").encode()


def test_rows_only_in_an_archive_member_are_decoded(tmp_path: Path) -> None:
    """The decode finds the seeded row when only the archive holds it."""
    home = tmp_path / "home"
    state = home / ".local/state/buildlimits"
    (state / "cache-outcomes.sealed").mkdir(parents=True)
    archive = state / "cache-outcomes.archive"
    archive.mkdir()
    (state / "cache-outcomes.jsonl").write_text(
        json.dumps(HEADER, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    (archive / "segment-000000000001.jsonl.xz").write_bytes(lzma.compress(_document()))

    task_list = tmp_path / "decode.yml"
    task_list.write_text(
        yaml.safe_dump([task_named(RETENTION, name) for name in TASKS]),
        encoding="utf-8",
    )
    collections = _disposable_collection(tmp_path, "decode", (task_list,), [])
    harness = RoleHarness(
        tmp_path / "runner",
        "install_tests.contracts.decode",
        config=RoleHarnessConfig(
            repo_root=tmp_path,
            collections_path=collections,
            result_registers=("admission_verify_records",),
        ),
    )

    result = harness.converge({
        **role_defaults(),
        "ansible_env": {"HOME": str(home)},
    })

    assert result.is_successful(), result
    outcomes = typ.cast(
        "dict[str, list[dict[str, object]]]",
        json.loads(harness.outcomes_path.read_text(encoding="utf-8")),
    )
    assert ROW in outcomes["admission_verify_records"], (
        "the archived row must be decoded"
    )
