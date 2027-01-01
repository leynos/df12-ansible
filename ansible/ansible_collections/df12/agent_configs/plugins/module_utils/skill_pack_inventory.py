"""Fingerprint installed skill pack bytes and modes without following links.

This utility owns filesystem inventory and destination-path validation.
Manifest validation and ownership
planning remain in skill_pack_manifest; callers can retain its installed_files
import while this module supplies the implementation.
"""

from __future__ import annotations

import hashlib
import os
import stat
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_repo_errors as repo_errors,
)


def _git_object(kind: str, content: bytes) -> str:
    """Hash bytes with Git's object framing independently of the Git executable.

    Returns
    -------
    str
        SHA-1 object identifier, used for content comparison only.
    """
    header = f"{kind} {len(content)}\0".encode("ascii")
    return hashlib.sha1(header + content, usedforsecurity=False).hexdigest()


def _fingerprint_file(path: Path) -> dict | None:
    """Fingerprint a regular file or symlink without following links.

    Returns
    -------
    dict or None
        Content and mode metadata, or none for non-regular content.
    """
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        # Path.readlink normalizes spelling; Git hashes the raw target (#250).
        # site issue 250
        # ruff: ignore[os-readlink]
        return {
            "blob": _git_object("blob", os.fsencode(os.readlink(path))),
            "mode": "120000",
        }
    if not stat.S_ISREG(mode):
        return None
    git_mode = _regular_file_mode(mode)
    return {"blob": _git_object("blob", path.read_bytes()), "mode": git_mode}


def _regular_file_mode(mode: int) -> str:
    """Classify executable bits and retain any permission drift.

    Returns
    -------
    str
        Git mode for exact managed permissions, or a drift marker.
    """
    git_mode = "100755" if mode & 0o111 else "100644"
    expected_mode = 0o755 if git_mode == "100755" else 0o644
    if stat.S_IMODE(mode) != expected_mode:
        git_mode = f"drift-{stat.S_IMODE(mode):o}"
    return git_mode


def installed_files(path: Path) -> dict[str, dict] | None:
    """Fingerprint pack files, including unexpected content as drift.

    Parameters
    ----------
    path
        Immediate pack directory to compare with immutable source metadata.

    Returns
    -------
    dict or None
        Relative names with Git blob identifiers and modes; none for an unsafe
        root or non-regular content. Empty extra directories count as drift.

    Notes
    -----
    Any traversal or read failure raises ``OSError``. A directory that cannot
    be listed must never be read as an empty one, or the rest of the pack could
    pass for the whole.
    """
    if path.is_symlink() or not path.is_dir():
        return None
    files = {}
    for directory, children, names in os.walk(
        path, onerror=_raise_walk_error, followlinks=False
    ):
        parent = Path(directory)
        _classify_directory_links(parent, children, names)
        if not children and not names:
            files[parent.relative_to(path).as_posix() + "/"] = {"mode": "directory"}
        metadata = _fingerprint_directory(parent, names, path)
        if metadata is None:
            return None
        files.update(metadata)
    return files


def _raise_walk_error(error: OSError) -> None:
    """Stop the walk, which would otherwise skip what it cannot list."""
    raise error


def _classify_directory_links(
    parent: Path, children: list[str], names: list[str]
) -> None:
    """Keep symlinked directories as leaf entries instead of walking their targets."""
    for child in list(children):
        if (parent / child).is_symlink():
            children.remove(child)
            names.append(child)


def _fingerprint_directory(parent: Path, names: list[str], root: Path) -> dict | None:
    """Read leaf metadata and reject non-regular content in one walked directory.

    Returns
    -------
    dict or None
        Pack-relative fingerprints, or none for unsupported content.
    """
    files = {}
    for name in names:
        item = parent / name
        metadata = _fingerprint_file(item)
        if metadata is None:
            return None
        files[item.relative_to(root).as_posix()] = metadata
    return files


def _tree_entry(mode: str, name: str, object_id: str) -> tuple[bytes, bytes]:
    """Frame one Git tree entry, keyed as Git sorts it.

    Returns
    -------
    tuple of bytes
        The sort key and the framed entry.
    """
    encoded = name.encode("utf-8", "surrogateescape")
    key = encoded + b"/" if mode == "40000" else encoded
    return key, mode.encode() + b" " + encoded + b"\0" + bytes.fromhex(object_id)


def _recorded_mode(mode: str) -> str:
    """Reduce owner-only permission drift to the mode Git would record.

    Returns
    -------
    str
        The Git file mode.
    """
    if not mode.startswith("drift-"):
        return mode
    return "100755" if int(mode.removeprefix("drift-"), 8) & 0o100 else "100644"


class _Blob(typ.NamedTuple):
    """A file or link leaf; a mapping in the same tree is a directory."""

    mode: str
    object_id: str


def _hash_tree(node: dict) -> str:
    """Hash one nested directory mapping as a Git tree object.

    Returns
    -------
    str
        The tree object ID.
    """
    entries = sorted(
        _tree_entry(_recorded_mode(child.mode), name, child.object_id)
        if isinstance(child, _Blob)
        else _tree_entry("40000", name, _hash_tree(child))
        for name, child in node.items()
    )
    return _git_object("tree", b"".join(entry for _, entry in entries))


def pack_tree_id(path: Path) -> str | None:
    """Return the Git tree ID of an installed pack directory.

    Parameters
    ----------
    path
        Pack directory to fingerprint without following links.

    Returns
    -------
    str or None
        Tree ID, or none when the directory holds anything Git would not
        record, such as an empty directory or a named pipe.

    Examples
    --------
    >>> pack_tree_id(Path("/nonexistent/skill")) is None
    True
    """
    files = installed_files(path)
    if files is None:
        return None
    root: dict = {}
    for name, item in files.items():
        if item["mode"] == "directory":
            return None
        *parents, leaf = name.split("/")
        node = root
        for parent in parents:
            node = node.setdefault(parent, {})
        node[leaf] = _Blob(item["mode"], item["blob"])
    return _hash_tree(root)


def resolve_skills_root(root: Path) -> Path:
    """Reject skill-root links that leave their expected parent directory.

    Parameters
    ----------
    root
        Agent destination whose resolved path must stay below its parent.

    Returns
    -------
    Path
        Resolved destination within the expected parent.

    """
    parent = root.parent.resolve()
    resolved = root.resolve()
    if not resolved.is_relative_to(parent) or resolved == parent:
        repo_errors.reject(
            f"Skills root {root} resolves to {resolved}, not strictly inside {parent}; "
            "pass the real directory as an explicit path"
        )
    if root.exists() and not root.is_dir():
        repo_errors.reject("Skills root must be a directory")
    return resolved
