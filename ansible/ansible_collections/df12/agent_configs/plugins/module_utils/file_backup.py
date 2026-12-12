# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Capture and restore on-disk text files for coordinated module rollback.

Several Ansible modules need to coordinate writes to more than one file
(for example the Codex CLI subagent module writes both a subagent TOML
file and a Codex ``config.toml`` registry entry). When a later step fails
after an earlier one already changed disk, the operator should see no
partial update. This module provides the snapshot and restore primitives
that let those callers reverse a partial change without each one
reimplementing the same read/write/permission dance.

The primitives are deliberately small: ``snapshot_path`` records the
current text content and permission bits (or marks the file as absent),
and ``restore_snapshot`` puts the captured state back. Callers compose
these into whatever rollback policy they need; this module has no opinion
on which failures should trigger a rollback.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)


@dataclasses.dataclass(frozen=True, slots=True)
class FileSnapshot:
    """Capture one file's rollback state.

    ``content`` of ``None`` records that the file did not exist at
    snapshot time; ``mode`` of ``None`` is interpreted the same way so
    ``restore_snapshot`` will remove the path rather than try to re-apply
    a missing permission set.
    """

    path: Path
    content: str | None
    mode: int | None


def snapshot_path(path: str) -> tuple[FileSnapshot | None, str | None]:
    """Capture the current text content and mode bits for later rollback.

    Resolves ``path`` against the operator's home directory and follows
    symlinks so the snapshot records the file the writer would actually
    edit. Failures are returned as ``(None, error_message)`` so callers
    can decide whether to fail, log, or continue; this module never
    raises through an Ansible module boundary.

    Returns
    -------
    tuple[FileSnapshot | None, str | None]
        The captured snapshot and ``None`` on success, or ``None`` and a
        diagnostic message when the path cannot be resolved or read.
    """
    try:
        expanded_path = Path(path).expanduser()
        resolved_path = expanded_path.resolve()
        try:
            mode = resolved_path.stat().st_mode & 0o7777
        except FileNotFoundError:
            mode = None
        return (
            FileSnapshot(
                resolved_path, _agent_config_common.read_text(str(resolved_path)), mode
            ),
            None,
        )
    except (OSError, RuntimeError, UnicodeDecodeError) as exc:
        # A file that is not valid UTF-8 raises UnicodeDecodeError, which is
        # a ValueError rather than an OSError; it must not escape the tuple
        # contract this helper promises its callers.
        return None, f"Failed to snapshot {path}: {exc}"


def restore_snapshot(snapshot: FileSnapshot) -> tuple[bool, str | None]:
    """Restore one file snapshot after a coordinated update fails.

    A ``None`` content marks the file as previously absent and is
    removed; a captured string content is written atomically and the
    recorded permission bits are reapplied. Failures are returned as
    ``(False, error_message)`` so callers can report both the original
    error and the rollback diagnostic without a silent partial update.

    Returns
    -------
    tuple[bool, str | None]
        ``(True, None)`` when the snapshot state is restored, or
        ``(False, diagnostic)`` when the restore operation fails.
    """
    try:
        if snapshot.content is None:
            snapshot.path.unlink(missing_ok=True)
        else:
            _agent_config_common.atomic_write_text(str(snapshot.path), snapshot.content)
            if snapshot.mode is not None:
                snapshot.path.chmod(snapshot.mode)
    except OSError as exc:
        return False, f"Failed to roll back {snapshot.path}: {exc}"
    return True, None
