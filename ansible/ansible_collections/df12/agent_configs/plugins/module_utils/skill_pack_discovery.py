"""Validate and discover complete packs from immutable cached Git trees."""

from __future__ import annotations

import collections
import dataclasses
import os
import typing as typ
from pathlib import PurePosixPath

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)

if typ.TYPE_CHECKING:
    from ansible_collections.df12.agent_configs.plugins.module_utils import (
        skill_repo_cache as repo_cache,
    )

_MAX_SYMLINKS = 40


@dataclasses.dataclass(frozen=True, slots=True)
class PackFile:
    """One Git blob and its exact publication mode."""

    blob: str
    mode: str


@dataclasses.dataclass(slots=True)
class SkillPack:
    """A validated immediate-child skill directory from one source commit."""

    name: str
    repository: repo_cache.CachedRepository
    files: dict[str, PackFile]

    def manifest_entry(self, owners: list[str]) -> dict:
        """Describe immutable content and the accounts that manage it.

        Parameters
        ----------
        owners
            Agent owner identifiers sharing this pack.

        Returns
        -------
        dict
            Serializable source, commit, blob, mode, and ownership information.
        """
        return {
            "source": self.repository.spec.url,
            "commit": self.repository.commit,
            "version": self.repository.spec.version,
            "files": {
                name: {"blob": item.blob, "mode": item.mode}
                for name, item in self.files.items()
            },
            "owners": sorted(set(owners)),
        }


def validate_pack_name(name: str) -> None:
    """Reject pack names that cannot be safe immediate destination children.

    Parameters
    ----------
    name
        Discovered or manifest-supplied pack name.

    Notes
    -----
    Validation raises ValueError through the shared rejection boundary.
        When a name is empty, hidden, or contains a path separator.
    """
    if not name or name.startswith("."):
        repo_errors.reject(f"Invalid skill pack name: {name!r}")
    if "/" in name or "\\" in name:
        repo_errors.reject(f"Invalid skill pack name: {name!r}")


def _tree(
    repository: repo_cache.CachedRepository, tree: str, *, recursive: bool = False
) -> list[tuple[str, str, str, str]]:
    """Read NUL-delimited entries without interpreting whitespace in paths.

    Returns
    -------
    list
        Mode, object kind, object identifier, and path for each entry.
    """
    arguments = ["ls-tree", "-z"]
    if recursive:
        arguments.append("-r")
    output = repository.read(*arguments, tree)
    return _parse_tree(output)


def _parse_tree(output: bytes) -> list[tuple[str, str, str, str]]:
    """Decode NUL-framed Git entries without splitting their path whitespace.

    Returns
    -------
    list
        Mode, object kind, object identifier, and decoded path for each entry.
    """
    result = []
    for entry in output.split(b"\0"):
        if not entry:
            continue
        metadata, name = entry.split(b"\t", 1)
        mode, kind, blob = metadata.decode("ascii").split()
        result.append((mode, kind, blob, os.fsdecode(name)))
    return result


def _link_target(repository: repo_cache.CachedRepository, item: PackFile) -> str:
    """Decode a symlink blob as a filesystem path.

    Returns
    -------
    str
        Pack-relative link target from the symlink blob.
    """
    target = os.fsdecode(repository.read("cat-file", "blob", item.blob))
    if not target or "\0" in target:
        repo_errors.reject("Invalid skill pack symlink")
    if target.startswith("/"):
        repo_errors.reject("Escaping or invalid skill pack symlink")
    return target


def _append_component(parts: list[str], component: str) -> None:
    """Apply a path component without allowing traversal above the pack root."""
    if component in {"", "."}:
        return
    if component == "..":
        if not parts:
            repo_errors.reject("Escaping skill pack symlink")
        parts.pop()
        return
    parts.append(component)


def _resolve_link(path: str, links: dict[str, str]) -> str:
    """Resolve links before parent components, as the filesystem does.

    Returns
    -------
    str
        Resolved path confined to the pack, including dangling internal targets.
    """
    pending = collections.deque(path.split("/"))
    parts = []
    expansions = 0
    while pending:
        _append_component(parts, pending.popleft())
        prefix = "/".join(parts)
        if prefix not in links:
            continue
        expansions += 1
        if expansions > _MAX_SYMLINKS:
            repo_errors.reject("Cyclic or excessive skill pack symlink chain")
        parts.pop()
        pending.extendleft(reversed(links[prefix].split("/")))
    return "/".join(parts)


def _validate_tree_path(path: str) -> None:
    """Validate a Git path independently of its object type and mode."""
    parts = PurePosixPath(path).parts
    if not parts or path.startswith("/"):
        repo_errors.reject("Invalid file path in skill pack")
    if any(part in {".", ".."} for part in parts):
        repo_errors.reject("Invalid file path in skill pack")


def _validate_tree_file(mode: str, kind: str, path: str) -> None:
    """Reject unsafe pack-relative paths and unsupported Git object modes."""
    _validate_tree_path(path)
    if mode == "160000":
        repo_errors.reject("Skill packs must not contain gitlinks")
    if kind != "blob" or mode not in {"100644", "100755", "120000"}:
        repo_errors.reject(f"Unsupported skill pack mode {mode}")


def _pack_files(
    repository: repo_cache.CachedRepository, tree: str
) -> dict[str, PackFile]:
    """Validate file modes and symlink resolution for one complete pack.

    Returns
    -------
    dict
        Validated relative paths with their blob identifiers and modes.
    """
    files = {}
    links = {}
    for mode, kind, blob, path in _tree(repository, tree, recursive=True):
        _validate_tree_file(mode, kind, path)
        item = PackFile(blob, mode)
        files[path] = item
        if mode == "120000":
            links[path] = _link_target(repository, item)
    for path in links:
        _resolve_link(path, links)
    return files


def _select_packs(
    repository: repo_cache.CachedRepository, packs: list[SkillPack]
) -> list[SkillPack]:
    """Apply an include selection only after validating every discovered pack.

    Returns
    -------
    list[SkillPack]
        Selected validated packs in discovery order.
    """
    includes = repository.spec.include
    if includes is None:
        return packs
    unknown = set(includes) - {pack.name for pack in packs}
    if unknown:
        repo_errors.reject(
            f"Unknown include {sorted(unknown)} in {repository.spec.url}"
        )
    return [pack for pack in packs if pack.name in includes]


def _pack_root(repository: repo_cache.CachedRepository) -> str:
    """Locate exactly one supported tree root at the cached commit.

    Returns
    -------
    str
        The accepted immediate root name.
    """
    commit = repository.commit
    if commit is None:
        repo_errors.reject("Skill discovery requires a cached repository commit")
    roots = [
        entry
        for entry in _tree(repository, commit)
        if entry[3] in {"skills", "skill"} and entry[1] == "tree"
    ]
    if len(roots) != 1:
        repo_errors.reject(
            f"Require exactly one skills/ or skill/ root in {repository.spec.url}"
        )
    return roots[0][3]


def _discover_child(
    repository: repo_cache.CachedRepository, kind: str, tree: str, name: str
) -> SkillPack | None:
    """Classify one child and fully validate any pack it represents.

    Returns
    -------
    SkillPack or None
        Complete validated pack, or none for a non-pack child.
    """
    if kind != "tree":
        return None
    children = _tree(repository, tree)
    if not any(child[3] == "SKILL.md" and child[1] == "blob" for child in children):
        return None
    validate_pack_name(name)
    return SkillPack(name, repository, _pack_files(repository, tree))


def discover_skill_packs(
    repository: repo_cache.CachedRepository,
) -> tuple[list[SkillPack], list[str]]:
    """Discover immediate child packs under exactly one accepted root.

    Parameters
    ----------
    repository
        Repository with a locally readable immutable commit.

    Returns
    -------
    tuple
        Selected complete packs and reported non-pack children.

    Notes
    -----
    Validation raises ValueError through the shared rejection boundary.
        For ambiguous or absent roots, empty layouts, unknown includes, invalid
        names, unsupported modes, or unsafe symlinks.
    """
    root = _pack_root(repository)
    packs = []
    ignored = []
    for _, kind, tree, name in _tree(repository, f"{repository.commit}:{root}"):
        pack = _discover_child(repository, kind, tree, name)
        if pack is None:
            ignored.append(f"{repository.spec.url}:{root}/{name}")
            continue
        packs.append(pack)
    if not packs:
        repo_errors.reject(f"No skill packs in {repository.spec.url}")
    return _select_packs(repository, packs), ignored
