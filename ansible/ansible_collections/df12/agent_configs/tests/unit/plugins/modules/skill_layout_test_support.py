"""Shared fixtures and snapshots for the skill layout observation tests.

The support module keeps the mixed filesystem tree, request builders, and
immutability snapshot in one place so the classification, validation, and
safety suites assert over the same shapes rather than drifting apart.
"""

from __future__ import annotations

import os
import stat
import typing as typ
from pathlib import Path

SKILL_NAMES = (
    "complete",
    "missing-marker",
    "marker-directory",
    "marker-symlink",
    "marker-dangling",
    "directory-symlink",
    "directory-dangling",
    "directory-is-file",
    "missing-directory",
)
"""Skill names whose entries cover every observed type and state."""


def group(
    root: Path,
    *,
    group_id: str = "group",
    skills: list[object] | None = None,
) -> dict[str, object]:
    """Return one valid request group with optional overrides.

    Returns
    -------
    dict
        A group mapping accepted by the module boundary.
    """
    return {
        "id": group_id,
        "root": str(root),
        "skills": ["skill"] if skills is None else skills,
    }


def _populate_skill_entries(home: Path, root: Path) -> None:
    """Create the mixed directory and marker entries beneath one root."""
    complete = root / "complete"
    complete.mkdir()
    (complete / "SKILL.md").write_text("---\n", encoding="utf-8")
    (root / "missing-marker").mkdir()
    (root / "marker-directory" / "SKILL.md").mkdir(parents=True)
    marker_target = home / "marker-target.md"
    marker_target.write_text("marker target\n", encoding="utf-8")
    marker_symlink = root / "marker-symlink"
    marker_symlink.mkdir()
    (marker_symlink / "SKILL.md").symlink_to(marker_target)
    marker_dangling = root / "marker-dangling"
    marker_dangling.mkdir()
    (marker_dangling / "SKILL.md").symlink_to(home / "absent-marker.md")
    (root / "directory-symlink").symlink_to(complete, target_is_directory=True)
    (root / "directory-dangling").symlink_to(
        home / "absent-directory", target_is_directory=True
    )
    (root / "directory-is-file").write_text("not a directory\n", encoding="utf-8")


def build_tree(tmp_path: Path) -> dict[str, Path]:
    """Build the mixed directory, marker, and symlink tree under a test home.

    Returns
    -------
    dict[str, Path]
        Named paths in the built tree, for assertions about link targets.
    """
    home = tmp_path / "home"
    root = home / "skills"
    root.mkdir(parents=True)
    _populate_skill_entries(home, root)
    file_root = home / "file-root"
    file_root.write_text("not a root\n", encoding="utf-8")
    linked_root = home / "linked-root"
    linked_root.symlink_to(root, target_is_directory=True)
    return {
        "home": home,
        "root": root,
        "complete": root / "complete",
        "marker_target": home / "marker-target.md",
        "absent_marker": home / "absent-marker.md",
        "absent_directory": home / "absent-directory",
        "missing_root": home / "missing-root",
        "file_root": file_root,
        "linked_root": linked_root,
    }


def mixed_groups(tree: dict[str, Path]) -> list[dict[str, object]]:
    """Return the five-group matrix that covers every tree shape.

    Returns
    -------
    list[dict]
        Groups covering real, missing, blocked, linked, and duplicated roots.
    """
    return [
        {"id": "main", "root": str(tree["root"]), "skills": list(SKILL_NAMES)},
        {
            "id": "missing-root",
            "root": str(tree["missing_root"]),
            "skills": ["anything"],
        },
        {
            "id": "file-root",
            "root": str(tree["file_root"]),
            "skills": ["anything"],
        },
        {
            "id": "linked-root",
            "root": str(tree["linked_root"]),
            "skills": ["complete"],
        },
        {
            "id": "duplicate-root",
            "root": str(tree["root"]),
            "skills": ["complete"],
        },
    ]


def target(result: dict[str, object], group_id: str, name: str) -> dict[str, object]:
    """Return the one flat target for a group and skill name.

    Returns
    -------
    dict
        The unique target whose group and skill name match.
    """
    targets = typ.cast("list[dict[str, object]]", result["targets"])
    matches = [
        item for item in targets if item["group"] == group_id and item["name"] == name
    ]
    assert len(matches) == 1, (
        f"expected exactly one target for {group_id!r}/{name!r}, got {matches!r}"
    )
    return matches[0]


def observation(item: dict[str, object], field: str) -> dict[str, object]:
    """Return a target's nested directory or marker observation.

    Returns
    -------
    dict
        The observation stored under ``field``.
    """
    return typ.cast("dict[str, object]", item[field])


def _snapshot_payload(path: Path, metadata: os.stat_result) -> tuple[object, ...]:
    """Classify one snapshot entry and capture its link-aware payload.

    Returns
    -------
    tuple
        The entry's kind, permission bits, size, and mtime, plus a symlink's
        target or a regular file's bytes.
    """
    mode = metadata.st_mode
    common = (stat.S_IMODE(mode), metadata.st_size, metadata.st_mtime_ns)
    if stat.S_ISLNK(mode):
        return ("symlink", *common, str(path.readlink()))
    if stat.S_ISREG(mode):
        return ("file", *common, path.read_bytes())
    if stat.S_ISDIR(mode):
        return ("directory", *common, None)
    return ("other", stat.S_IMODE(mode))


def snapshot(root: Path) -> dict[str, tuple[object, ...]]:
    """Snapshot paths, types, modes, sizes, mtimes, links, and file bytes.

    Returns
    -------
    dict[str, tuple]
        Relative paths mapped to their link-aware metadata and contents.
    """
    entries: dict[str, tuple[object, ...]] = {}
    for directory, child_dirs, files in os.walk(root, followlinks=False):
        for name in (*child_dirs, *files):
            path = Path(directory) / name
            entries[path.relative_to(root).as_posix()] = _snapshot_payload(
                path, path.lstat()
            )
    return entries
