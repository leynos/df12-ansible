#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Observe many filesystem paths in one module invocation.

Molecule verifiers used to call ``ansible.builtin.stat`` once per path, which
costs one remote dispatch per path. This information module answers for a
vector of paths at once and reports what ``ansible.builtin.stat`` would
report for the fields verifiers read, under the same names. It only observes:
it never reads content, takes locks or changes the filesystem, and the
expected values stay in the calling play so that production code cannot become
its own oracle.

Dry-run checks need more than the type and mode: they must show that a path was
left exactly as it was. ``detail`` adds the identity and timestamps that a
change would move (never ``atime``, which a read can update), and ``checksum``
adds the SHA-1 of a regular file, as ``ansible.builtin.stat`` does by default.
"""

from __future__ import annotations

import hashlib
import stat
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: path_stat_info
short_description: Observe several paths with stat semantics
version_added: "1.0.0"
description:
  - Report the type, mode and link details of every requested path in one run.
  - Each observation uses the field names of C(ansible.builtin.stat) for the
    fields it carries, so a verifier can compare the same names.
  - It reports a chosen subset of the C(ansible.builtin.stat) fields, not all
    of them (for example, no link count or device). With C(detail) and
    C(checksum) it covers what a rewrite, a chmod, a chown or a replacement
    moves, but it observes only the listed paths, not their descendants.
  - Read-only. It reads file content only when C(checksum) is set, and reports
    C(changed=false) in normal and check mode.
  - A path that does not exist is reported with C(exists=false); only an
    unexpected filesystem error (for example a permission failure on a parent
    directory) fails the run.
options:
  paths:
    description:
      - Paths to observe, in the order the observations are returned.
      - Each entry is a string, or a mapping with C(path) and optional
        C(follow). C(follow) defaults to false, so a symbolic link is
        described rather than traversed.
      - Paths are expanded with C(~) and must then be absolute.
    type: list
    elements: raw
    required: true
  detail:
    description:
      - Also report C(uid), C(gid), C(inode), C(mtime_ns) and C(ctime_ns) so a
        verifier can prove a path was not touched.
      - C(atime) is never reported, because merely reading a file can update it.
    type: bool
    default: false
  checksum:
    description:
      - Also report the C(checksum) (SHA-1) of every regular file observed.
      - This reads file content, so leave it off unless a verifier needs it.
    type: bool
    default: false
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Observe the manual page links
  df12.agent_configs.path_stat_info:
    paths:
      - /root/.local/share/man/man1/git-in.1
      - path: /root/.local/bin/shellcheck
        follow: true
  register: observed

- name: Compare against the play's own expectation
  ansible.builtin.assert:
    that:
      - observed.observations[0].islnk
"""

RETURN = r"""
changed:
  description: Always false.
  returned: always
  type: bool
observations:
  description: One observation per requested path, in request order.
  returned: always
  type: list
  elements: dict
  contains:
    path:
      description: The path as requested, after C(~) expansion.
      type: str
    exists:
      description: Whether the path exists (after following links when requested).
      type: bool
    islnk:
      description: Whether the path itself is a symbolic link (not followed).
      type: bool
    isreg:
      description: Whether the observed entry is a regular file.
      type: bool
    isdir:
      description: Whether the observed entry is a directory.
      type: bool
    lnk_target:
      description: The raw link text, for a symbolic link.
      type: str
    lnk_source:
      description: The resolved path a symbolic link leads to.
      type: str
    mode:
      description: Permission bits as a four-digit octal string.
      type: str
    xusr:
      description: Whether the owner execute bit is set.
      type: bool
    size:
      description: Size in bytes.
      type: int
    uid:
      description: Owner user ID, when C(detail) is set.
      type: int
    gid:
      description: Owner group ID, when C(detail) is set.
      type: int
    inode:
      description: Inode number, when C(detail) is set.
      type: int
    mtime_ns:
      description: Modification time in nanoseconds, when C(detail) is set.
      type: int
    ctime_ns:
      description: Status-change time in nanoseconds, when C(detail) is set.
      type: int
    checksum:
      description: SHA-1 of a regular file, when C(checksum) is set.
      type: str
"""


ARGUMENT_SPEC = {
    "paths": {"type": "list", "elements": "raw", "required": True},
    "detail": {"type": "bool", "default": False},
    "checksum": {"type": "bool", "default": False},
}
_CHUNK = 1024 * 1024


def split_request(entry: object, index: int) -> tuple[object, object]:
    """Return the raw path and follow values of one request entry.

    Parameters
    ----------
    entry : object
        A path string, or a mapping with ``path`` and optional ``follow``.
    index : int
        Position of the entry, used in diagnostics.

    Returns
    -------
    tuple[object, object]
        The unvalidated path and follow values.

    Raises
    ------
    TypeError
        If the entry is neither a string nor a mapping of the documented keys.
    """
    match entry:
        case str():
            return entry, False
        case dict() if set(entry) <= {"path", "follow"}:
            return entry.get("path"), entry.get("follow", False)
        case _:
            msg = f"paths[{index}] must be a string or a mapping with path and follow"
            raise TypeError(msg)


def parse_request(entry: object, index: int) -> tuple[Path, bool]:
    """Return the expanded path and follow flag of one request entry.

    Parameters
    ----------
    entry : object
        A path string, or a mapping with ``path`` and optional ``follow``.
    index : int
        Position of the entry, used in diagnostics.

    Returns
    -------
    tuple[Path, bool]
        The ``~``-expanded absolute path and whether to follow a final link.

    Raises
    ------
    TypeError
        If the entry is malformed, or ``follow`` is not a boolean.
    ValueError
        If the path is empty, not a string, or not absolute.
    """
    raw, follow = split_request(entry, index)
    if not isinstance(raw, str) or not raw:
        msg = f"paths[{index}].path must be a non-empty string"
        raise ValueError(msg)
    if not isinstance(follow, bool):
        msg = f"paths[{index}].follow must be a boolean"
        raise TypeError(msg)
    path = Path(raw).expanduser()
    if not path.is_absolute():
        msg = f"paths[{index}] must be absolute, got {raw!r}"
        raise ValueError(msg)
    return path, follow


def file_checksum(path: Path) -> str:
    """Return the SHA-1 of a file, read in chunks.

    Returns
    -------
    str
        The hexadecimal digest, matching ``ansible.builtin.stat``'s checksum.
    """
    digest = hashlib.sha1(usedforsecurity=False)
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def observe(
    path: Path, *, follow: bool, detail: bool = False, checksum: bool = False
) -> dict[str, object]:
    """Return the observation for one path.

    Parameters
    ----------
    path : Path
        Absolute path to observe.
    follow : bool
        Whether to describe the target of a final symbolic link.
    detail : bool
        Whether to add identity and timestamp fields.
    checksum : bool
        Whether to add the SHA-1 of a regular file.

    Returns
    -------
    dict[str, object]
        The ``stat``-style fields of the entry; a missing path carries only
        ``path`` and ``exists``.
    """
    observation: dict[str, object] = {"path": str(path), "exists": False}
    try:
        link_info = path.lstat()
        info = path.stat() if follow else link_info
    except (FileNotFoundError, NotADirectoryError):
        # A dangling link that is followed is reported as absent, as stat does.
        if follow and path.is_symlink():
            observation["islnk"] = True
            observation["lnk_target"] = str(path.readlink())
        return observation
    is_link = stat.S_ISLNK(link_info.st_mode)
    observation.update(
        exists=True,
        islnk=is_link,
        isreg=stat.S_ISREG(info.st_mode),
        isdir=stat.S_ISDIR(info.st_mode),
        mode=f"{stat.S_IMODE(info.st_mode):04o}",
        xusr=bool(info.st_mode & stat.S_IXUSR),
        size=info.st_size,
    )
    if detail:
        observation.update(
            uid=info.st_uid,
            gid=info.st_gid,
            inode=info.st_ino,
            mtime_ns=info.st_mtime_ns,
            ctime_ns=info.st_ctime_ns,
        )
    if checksum and stat.S_ISREG(info.st_mode):
        observation["checksum"] = file_checksum(path)
    if is_link:
        observation["lnk_target"] = str(path.readlink())
        observation["lnk_source"] = str(path.resolve())
    return observation


class PathStatInfoParameters(typ.TypedDict):
    """Validated module parameters for one batched observation."""

    paths: list[object]
    detail: bool
    checksum: bool


def observe_all(params: PathStatInfoParameters) -> list[dict[str, object]]:
    """Validate every request, then observe each path in request order.

    Parameters
    ----------
    params : PathStatInfoParameters
        The module parameters: ``paths`` and the ``detail`` and ``checksum``
        switches that add identity fields and file digests.

    Returns
    -------
    list[dict[str, object]]
        One observation per entry, in request order.

    Raises
    ------
    ValueError
        If a path cannot be examined; validation completes before the first
        path is observed.
    """
    requests = [
        parse_request(entry, index) for index, entry in enumerate(params["paths"])
    ]
    try:
        return [
            observe(
                path,
                follow=follow,
                detail=params["detail"],
                checksum=params["checksum"],
            )
            for path, follow in requests
        ]
    except OSError as exc:
        msg = f"Path observation failed: {exc}"
        raise ValueError(msg) from exc


def main() -> None:
    """Observe every requested path and exit with one observation per path."""
    module = AnsibleModule(argument_spec=ARGUMENT_SPEC, supports_check_mode=True)
    try:
        observations = observe_all(typ.cast("PathStatInfoParameters", module.params))
    except (TypeError, ValueError) as exc:
        module.fail_json(msg=str(exc))
    module.exit_json(changed=False, observations=typ.cast("list", observations))


if __name__ == "__main__":
    main()
