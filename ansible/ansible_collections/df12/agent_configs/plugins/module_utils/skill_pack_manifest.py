"""Plan manifest-owned publication while preserving unrelated operator skills."""

from __future__ import annotations

import copy
import dataclasses
import json
import re
import typing as typ
from itertools import starmap

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_discovery as pack_discovery,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)

from .skill_pack_inventory import installed_files as installed_files

if typ.TYPE_CHECKING:
    from pathlib import Path

MANIFEST = ".agent-skills-git.json"


@dataclasses.dataclass(frozen=True, slots=True)
class OwnerRequest:
    """One agent's desired ownership policy for a destination transaction.

    Attributes
    ----------
    owner : str
        Identifier whose selection is being converged or released.
    conflict : str
        Policy for collisions with unmanaged packs.
    release : bool
        Whether this owner relinquishes all managed packs.
    complete : bool
        Whether discovery is complete enough to prune unselected packs.
    coordinated_owners : frozenset[str]
        Owners explicitly declared to want this same repository selection.
        Their provenance may advance together when a release ref changes.
    """

    owner: str
    conflict: str = "fail"
    release: bool = False
    complete: bool = True
    coordinated_owners: frozenset[str] = frozenset()


@dataclasses.dataclass(slots=True)
class PublicationPlan:
    """Desired ownership and the minimal set of pack replacement operations."""

    manifest: dict
    packs: list[dict] = dataclasses.field(default_factory=list)
    replacements: list[pack_discovery.SkillPack] = dataclasses.field(
        default_factory=list
    )
    removed: list[str] = dataclasses.field(default_factory=list)
    changed: bool = False


def _valid_file_path(name: object) -> bool:
    """Validate the raw pack-relative path without normalizing unsafe components.

    Returns
    -------
    bool
        Whether the stored path is a non-empty relative blob name.
    """
    if not isinstance(name, str):
        return False
    if name.startswith("/"):
        return False
    return not any(part in {"", ".", ".."} for part in name.split("/"))


def _valid_file(name: object, item: object) -> bool:
    """Validate an owned file's path, mode, and SHA-1 object identifier.

    Returns
    -------
    bool
        Whether this entry can safely describe one pack-relative blob.
    """
    if not _valid_file_path(name):
        return False
    if not isinstance(item, dict):
        return False
    if item.get("mode") not in {"100644", "100755", "120000"}:
        return False
    blob = item.get("blob")
    return isinstance(blob, str) and re.fullmatch(r"[0-9a-f]{40}", blob) is not None


def _validate_entry(entry: object) -> None:
    """Validate files and owner selections before treating them as authority."""
    if not isinstance(entry, dict):
        repo_errors.reject("Invalid skill ownership manifest entry")
    _validate_files(entry.get("files"))
    _validate_owners(entry)


def _validate_files(files: object) -> None:
    """Validate the complete blob inventory before granting ownership authority."""
    if not isinstance(files, dict) or not files:
        repo_errors.reject("Invalid skill ownership manifest files")
    if not all(starmap(_valid_file, files.items())):
        repo_errors.reject("Invalid skill ownership manifest files")


def _validate_owners(entry: dict) -> None:
    """Validate owner sets and provenance before modifying pack ownership."""
    owners = _validate_owner_names(entry.get("owners"))
    if not _valid_selection(entry):
        repo_errors.reject("Invalid skill ownership manifest source")
    _validate_selections(entry.get("selections"), owners)


def _valid_owner_name(owner: object) -> bool:
    """Identify a non-empty string owner identifier.

    Returns
    -------
    bool
        Whether this value can safely identify a manifest owner.
    """
    return isinstance(owner, str) and bool(owner)


def _validate_owner_names(owners: object) -> list[str]:
    """Validate the raw non-empty list of owner identifiers.

    Returns
    -------
    list[str]
        Validated names, preserving the original list and its order.
    """
    if not isinstance(owners, list) or not owners:
        repo_errors.reject("Invalid skill ownership manifest owners")
    if not all(map(_valid_owner_name, owners)):
        repo_errors.reject("Invalid skill ownership manifest owners")
    if len(set(owners)) != len(owners):
        repo_errors.reject("Invalid skill ownership manifest owners")
    # Every element has passed the string check; keep the manifest's list intact.
    return typ.cast("list[str]", owners)


def _validate_selections(selections: object, owners: list[str]) -> None:
    """Require one valid provenance record for every declared owner."""
    if not isinstance(selections, dict) or set(selections) != set(owners):
        repo_errors.reject("Invalid skill ownership manifest selections")
    if not all(_valid_selection(selection) for selection in selections.values()):
        repo_errors.reject("Invalid skill ownership manifest selections")


def _valid_selection(selection: object) -> bool:
    """Validate source provenance without disclosing malformed stored values.

    Returns
    -------
    bool
        Whether source, version, and commit metadata are present as strings.
    """
    if not isinstance(selection, dict):
        return False
    return all(
        isinstance(selection.get(key), str) for key in ("source", "version", "commit")
    )


def read_manifest(root: Path) -> dict:
    """Read the complete ownership boundary before publication.

    Parameters
    ----------
    root
        Agent native skill root.

    Returns
    -------
    dict
        Version-one ownership document, or an empty document when absent.

    Notes
    -----
    Corrupt or symlinked manifests are rejected before any publication.
    """
    path = root / MANIFEST
    if path.is_symlink():
        repo_errors.reject("Skill ownership manifest must not be a symlink")
    if not path.exists():
        return {"version": 1, "packs": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    _validate_manifest_document(data)
    for name, entry in data["packs"].items():
        pack_discovery.validate_pack_name(name)
        _validate_entry(entry)
    return data


def _validate_manifest_document(data: object) -> None:
    """Validate the document envelope before inspecting individual pack entries."""
    if not isinstance(data, dict) or data.get("version") != 1:
        repo_errors.reject("Invalid skill ownership manifest")
    if not isinstance(data.get("packs"), dict):
        repo_errors.reject("Invalid skill ownership manifest")


def _release_packs(
    plan: PublicationPlan, selected: set[str], request: OwnerRequest
) -> None:
    """Release unselected ownership and remove only packs with no owners left."""
    if not request.complete and not request.release:
        return
    for name, entry in list(plan.manifest["packs"].items()):
        if name in selected and not request.release:
            continue
        if request.owner not in entry["owners"]:
            continue
        _release_owner(entry, request.owner)
        if entry["owners"]:
            continue
        del plan.manifest["packs"][name]
        plan.removed.append(name)
        plan.packs.append({
            "name": name,
            "repository": entry["source"],
            "state": "removed",
        })


def _release_owner(entry: dict, owner: str) -> None:
    """Remove one selection and retain a stable surviving owner's provenance."""
    entry["owners"].remove(owner)
    del entry["selections"][owner]
    if entry["owners"]:
        entry.update(entry["selections"][min(entry["owners"])])


def _owned_entry(
    pack: pack_discovery.SkillPack, entry: dict | None, request: OwnerRequest
) -> dict:
    """Reconcile provenance and reject conflicting co-owner selections.

    Returns
    -------
    dict
        Complete ownership metadata with stable representative source fields.
    """
    desired = pack.manifest_entry([request.owner])
    selections = _reconcile_owner_selections(pack.name, entry, desired, request)
    desired["selections"] = selections
    desired["owners"] = sorted(selections)
    desired.update(selections[desired["owners"][0]])
    return desired


def _reconcile_owner_selections(
    name: str, entry: dict | None, desired: dict, request: OwnerRequest
) -> dict:
    """Reconcile copied provenance records before assembling ownership metadata.

    Returns
    -------
    dict
        Authorized peer updates plus the requesting owner's desired selection.
    """
    selection = {key: desired[key] for key in ("source", "version", "commit")}
    selections = copy.deepcopy(entry["selections"]) if entry else {}
    different_content = entry is not None and entry["files"] != desired["files"]
    for coowner, previous in selections.items():
        if coowner == request.owner:
            continue
        can_refresh = _can_refresh_selection(previous, selection, coowner, request)
        if different_content and not can_refresh:
            repo_errors.reject(
                f"Skill {name} conflicts with owner {coowner}: "
                f"{previous['source']} and {selection['source']}"
            )
        if can_refresh:
            selections[coowner] = selection.copy()
    selections[request.owner] = selection
    return selections


def _can_refresh_selection(
    previous: dict, selection: dict, coowner: str, request: OwnerRequest
) -> bool:
    """Authorize equal-source refreshes or explicitly coordinated peer updates.

    Returns
    -------
    bool
        Whether this peer's provenance can advance to the desired selection.
    """
    same_source = all(previous[key] == selection[key] for key in ("source", "version"))
    return same_source or coowner in request.coordinated_owners


def _validate_collision(
    name: str, entry: dict | None, request: OwnerRequest, *, exists: bool
) -> None:
    """Apply the unmanaged-pack policy before granting manifest ownership."""
    is_unmanaged = entry is None and exists
    if is_unmanaged and request.conflict == "fail":
        repo_errors.reject(f"Unmanaged skill pack collision: {name}")


def _plan_pack(
    root: Path,
    pack: pack_discovery.SkillPack,
    plan: PublicationPlan,
    request: OwnerRequest,
) -> None:
    """Classify one desired pack and record only necessary replacements."""
    path = root / pack.name
    entry = plan.manifest["packs"].get(pack.name)
    exists = path.exists() or path.is_symlink()
    _validate_collision(pack.name, entry, request, exists=exists)
    desired = _owned_entry(pack, entry, request)
    same = installed_files(path) == desired["files"]
    state = "unchanged" if same else ("updated" if exists else "created")
    plan.packs.append({
        "name": pack.name,
        "repository": pack.repository.spec.url,
        "state": state,
    })
    plan.manifest["packs"][pack.name] = desired
    if not same:
        plan.replacements.append(pack)


def build_publication_plan(
    root: Path, packs: list[pack_discovery.SkillPack], request: OwnerRequest
) -> PublicationPlan:
    """Compare desired packs with owner selections and installed bytes.

    Parameters
    ----------
    root
        Native skill directory.
    packs
        Desired validated source packs.
    request
        Owner, collision policy, release state, and source completeness.

    Returns
    -------
    PublicationPlan
        Ownership transitions and minimal replacement operations.

    Notes
    -----
    Unmanaged collisions and conflicting co-owner selections are rejected.
    """
    previous = read_manifest(root)
    plan = PublicationPlan(copy.deepcopy(previous))
    _release_packs(plan, {pack.name for pack in packs}, request)
    for pack in packs:
        _plan_pack(root, pack, plan, request)
    plan.changed = plan.manifest != previous or bool(plan.replacements)
    return plan
