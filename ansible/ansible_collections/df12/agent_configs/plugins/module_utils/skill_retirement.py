"""Remove retired skill packs that still match a published Git tree.

Repository publication prunes only what its manifest owns. A pack installed
before the manifest existed stays behind when its repository drops it, and the
manifest cannot say whether anyone has edited it since. The Git tree ID of the
directory can: it matches only an exact copy of what the repository published.
"""

from __future__ import annotations

import dataclasses
import re
import shutil
import tempfile
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_discovery as pack_discovery,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_inventory as pack_inventory,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_manifest as pack_manifest,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_publish as pack_publish,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)

if typ.TYPE_CHECKING:
    from .skill_repo_cache import RepositoryModule


@dataclasses.dataclass(slots=True)
class _Survey:
    """What one skills root holds, sorted by what may be done with it."""

    removed: list[str] = dataclasses.field(default_factory=list)
    kept: list[dict[str, str]] = dataclasses.field(default_factory=list)
    untracked: list[str] = dataclasses.field(default_factory=list)


def validate_retired(retired: list[dict]) -> dict[str, frozenset[str]]:
    """Map each retired pack name to the tree IDs its repository published.

    Parameters
    ----------
    retired
        Selections with a ``name`` and a list of ``trees``.

    Returns
    -------
    dict
        Pack name to the accepted tree IDs.

    Notes
    -----
    Raises ``ValueError`` for an unsafe name or an abbreviated tree ID.

    Examples
    --------
    >>> validate_retired([{"name": "old", "trees": ["0" * 40]}])["old"] == {"0" * 40}
    True
    """
    selections = {}
    for item in retired:
        name = item["name"]
        pack_discovery.validate_pack_name(name)
        if not all(re.fullmatch(r"[0-9a-f]{40}", tree) for tree in item["trees"]):
            repo_errors.reject(f"Invalid tree ID for retired skill pack {name}")
        selections[name] = frozenset(item["trees"])
    return selections


def _kept_reason(path: Path, trees: frozenset[str], *, managed: bool) -> str | None:
    """Say why a retired name must stay, or none when it may be removed.

    Returns
    -------
    str or None
        The reason reported to the operator.
    """
    if managed:
        return "managed"
    if path.is_symlink():
        return "symlink"
    return None if pack_inventory.pack_tree_id(path) in trees else "modified"


def _survey(root: Path, selections: dict[str, frozenset[str]]) -> _Survey:
    """Classify a skills root without changing it.

    Returns
    -------
    _Survey
        Names sorted by what may be done with them.
    """
    survey = _Survey()
    if not root.is_dir():
        return survey
    owned = pack_manifest.read_manifest(root)["packs"]
    for path in sorted(root.iterdir()):
        name = path.name
        if name.startswith("."):
            continue
        if name in selections:
            reason = _kept_reason(path, selections[name], managed=name in owned)
            if reason is None:
                survey.removed.append(name)
                continue
            survey.kept.append({"name": name, "reason": reason})
        if name not in owned and (path / "SKILL.md").is_file():
            survey.untracked.append(name)
    return survey


def _remove(root: Path, names: list[str]) -> None:
    """Move each pack aside before deleting it, so none is left half removed."""
    staging = Path(tempfile.mkdtemp(prefix=".agent-skills-stage-", dir=root))
    try:
        for name in names:
            (root / name).rename(staging / name)
    finally:
        shutil.rmtree(staging)


def retire_skill_packs(
    module: RepositoryModule, skills_root: str, retired: list[dict]
) -> dict:
    """Remove unchanged retired packs from one skills root and report the rest.

    Parameters
    ----------
    module
        Ansible module providing check mode.
    skills_root
        Agent's native skill root.
    retired
        Selections with a ``name`` and a list of published ``trees``.

    Returns
    -------
    dict
        ``changed``, the ``removed`` names, the retired names ``kept`` with a
        reason, and the ``untracked`` skills no manifest owns.

    Notes
    -----
    Holds the publication lock of this root, and writes nothing in check mode.
    """
    selections = validate_retired(retired)
    root = pack_inventory.resolve_skills_root(Path(skills_root).expanduser().absolute())
    with pack_publish.destination_lock(module, root):
        survey = _survey(root, selections)
        if survey.removed and not module.check_mode:
            _remove(root, survey.removed)
    return {"changed": bool(survey.removed), **dataclasses.asdict(survey)}
