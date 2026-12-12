"""Write validated Git pack contents into private publication staging.

Only repository-pack transactions use this utility. Discovery owns validation;
the publication transaction owns destination swaps, rollback and cleanup.
"""

from __future__ import annotations

import os
import typing as typ

if typ.TYPE_CHECKING:
    from pathlib import Path

    from ansible_collections.df12.agent_configs.plugins.module_utils import (
        skill_pack_discovery as pack_discovery,
    )


def materialize_skill_pack(pack: pack_discovery.SkillPack, stage: Path) -> None:
    """Materialize a validated pack before any destination swap occurs.

    Parameters
    ----------
    pack
        Immutable source whose paths, modes and link targets passed discovery.
    stage
        New pack directory beneath a private publication transaction.

    Notes
    -----
    Regular files precede symlinks. Filesystem and repository errors propagate
    to the transaction owner, which controls rollback and cleanup.
    """
    stage.mkdir(mode=0o755)
    _stage_regular_files(pack, stage)
    _stage_symlinks(pack, stage)


def _stage_regular_files(pack: pack_discovery.SkillPack, stage: Path) -> None:
    """Write validated regular blobs with exact executable or data modes."""
    for name, item in pack.files.items():
        if item.mode == "120000":
            continue
        path = stage / name
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        path.write_bytes(pack.repository.read("cat-file", "blob", item.blob))
        path.chmod(0o755 if item.mode == "100755" else 0o644)


def _stage_symlinks(pack: pack_discovery.SkillPack, stage: Path) -> None:
    """Create validated links only after all regular blobs have been written."""
    for name, item in pack.files.items():
        if item.mode != "120000":
            continue
        path = stage / name
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        path.symlink_to(
            os.fsdecode(pack.repository.read("cat-file", "blob", item.blob))
        )
