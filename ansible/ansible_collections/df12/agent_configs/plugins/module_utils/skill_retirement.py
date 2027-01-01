"""Remove retired skill packs that still match a published Git tree.

Repository publication prunes only what its manifest owns. A pack installed
before the manifest existed stays behind when its repository drops it, and the
manifest cannot say whether anyone has edited it since. The Git tree ID of the
directory can: it matches only the files and Git modes the repository published.
"""

from __future__ import annotations

import bisect
import dataclasses
import operator
import os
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


@dataclasses.dataclass(frozen=True, slots=True)
class PackFacts:
    """What is known of one retired name, which is all that decides its fate.

    Parameters
    ----------
    managed
        Whether an ownership manifest tracks the name.
    symlink
        Whether the path is a link.
    tree_id
        Git tree ID of the directory, or none when it has no such ID.
    unreadable
        Whether the directory could not be read in full.
    deletable
        Whether every directory in it lets its entries be removed.
    trees
        Tree IDs the source repository published.
    """

    managed: bool
    symlink: bool
    tree_id: str | None
    unreadable: bool
    deletable: bool
    trees: frozenset[str]


def kept_reason(facts: PackFacts) -> str | None:
    """Say why a retired pack must stay, or none when it may be removed.

    Returns
    -------
    str or None
        The first reason that applies: ``managed``, ``symlink``,
        ``unreadable``, ``modified`` or ``read-only``.

    Examples
    --------
    >>> kept_reason(PackFacts(True, False, None, False, True, frozenset()))
    'managed'
    """
    reasons = (
        ("managed", facts.managed),
        ("symlink", facts.symlink),
        ("unreadable", facts.unreadable),
        ("modified", facts.tree_id not in facts.trees),
        ("read-only", not facts.deletable),
    )
    return next((reason for reason, applies in reasons if applies), None)


def _probe(path: Path, trees: frozenset[str], *, managed: bool) -> PackFacts:
    """Read from disk what the decision needs, and no more.

    A managed pack or a link is never read: nothing found there could change
    the answer.

    Returns
    -------
    PackFacts
        The facts about this path.
    """
    symlink = path.is_symlink()
    tree_id, unreadable = None, False
    if not (managed or symlink):
        try:
            tree_id = pack_inventory.pack_tree_id(path)
        except OSError:
            unreadable = True
    deletable = tree_id not in trees or _is_deletable(path)
    return PackFacts(managed, symlink, tree_id, unreadable, deletable, trees)


def _is_deletable(path: Path) -> bool:
    """Say whether every directory lets its entries be removed.

    Returns
    -------
    bool
        False when deletion would stop partway.
    """
    return all(
        os.access(directory, os.W_OK | os.X_OK) for directory, _, _ in os.walk(path)
    )


def _may_be_skill(path: Path) -> bool:
    """Count a directory that cannot be searched, rather than hide it.

    Returns
    -------
    bool
        Whether the directory holds, or may hold, a skill.
    """
    marker = path / "SKILL.md"
    try:
        # From Python 3.14 on, is_file() alone hides an unsearchable directory.
        marker.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return marker.is_file()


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
            reason = kept_reason(_probe(path, selections[name], managed=name in owned))
            if reason is None:
                survey.removed.append(name)
                continue
            survey.kept.append({"name": name, "reason": reason})
        if name not in owned and _may_be_skill(path):
            survey.untracked.append(name)
    return survey


def _put_back(staged: Path, original: Path) -> None:
    """Return a pack to its place, never overwriting what has appeared there.

    Raises
    ------
    OSError
        If something else now occupies the pack's path.
    """
    if original.exists() or original.is_symlink():
        message = f"{original} reappeared; its earlier content is kept at {staged}"
        raise OSError(message)
    staged.rename(original)


def _delete(staged: Path, original: Path) -> None:
    """Delete a verified pack, returning to view whatever cannot be deleted.

    Raises
    ------
    OSError
        The deletion failure, once what is left is back in place.
    """
    try:
        shutil.rmtree(staged)
    except OSError:
        _put_back(staged, original)
        staged.parent.rmdir()
        raise


def _report_kept(path: Path, reason: str, survey: _Survey) -> None:
    """Report a pack that was put back as the survey would have reported it."""
    survey.removed.remove(path.name)
    bisect.insort(
        survey.kept,
        {"name": path.name, "reason": reason},
        key=operator.itemgetter("name"),
    )
    # Only unowned packs are ever moved, so any skill among them is untracked.
    if _may_be_skill(path):
        bisect.insort(survey.untracked, path.name)


def _remove(root: Path, selections: dict, survey: _Survey) -> None:
    """Move each pack aside and delete it only if it still matches there.

    A pack can change between the survey and the move. The staged copy is
    fingerprinted again, and anything that no longer matches goes back.
    """
    staging = Path(tempfile.mkdtemp(prefix=".agent-skills-stage-", dir=root))
    for name in list(survey.removed):
        staged = staging / name
        (root / name).rename(staged)
        reason = kept_reason(_probe(staged, selections[name], managed=False))
        if reason is None:
            _delete(staged, root / name)
            continue
        _put_back(staged, root / name)
        _report_kept(root / name, reason, survey)
    # Only an empty directory goes: nothing unverified is ever deleted.
    staging.rmdir()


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
    The survey reads only: it creates nothing and takes no lock, so a report or
    a dry run neither writes nor waits. Only when something is to be removed,
    outside check mode, is this root's publication lock taken, and the root
    surveyed again under it.
    """
    selections = validate_retired(retired)
    root = pack_inventory.resolve_skills_root(Path(skills_root).expanduser().absolute())
    survey = _survey(root, selections)
    if survey.removed and not module.check_mode:
        with pack_publish.destination_lock(module, root):
            # A publisher may have changed the root since the first survey, or
            # something may have turned it into a link that leaves its parent.
            pack_inventory.resolve_skills_root(root)
            survey = _survey(root, selections)
            if survey.removed:
                _remove(root, selections, survey)
    return {"changed": bool(survey.removed), **dataclasses.asdict(survey)}
