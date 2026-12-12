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
"""

from __future__ import annotations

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
  - Read-only. It never reads file content and reports C(changed=false) in
    normal and check mode.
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
"""


ARGUMENT_SPEC = {"paths": {"type": "list", "elements": "raw", "required": True}}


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


def observe(path: Path, *, follow: bool) -> dict[str, object]:
    """Return the observation for one path.

    Parameters
    ----------
    path : Path
        Absolute path to observe.
    follow : bool
        Whether to describe the target of a final symbolic link.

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
    if is_link:
        observation["lnk_target"] = str(path.readlink())
        observation["lnk_source"] = str(path.resolve())
    return observation


def observe_all(entries: list[object]) -> list[dict[str, object]]:
    """Validate every request, then observe each path in request order.

    Parameters
    ----------
    entries : list[object]
        The raw ``paths`` parameter.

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
    requests = [parse_request(entry, index) for index, entry in enumerate(entries)]
    try:
        return [observe(path, follow=follow) for path, follow in requests]
    except OSError as exc:
        msg = f"Path observation failed: {exc}"
        raise ValueError(msg) from exc


def main() -> None:
    """Observe every requested path and exit with one observation per path."""
    module = AnsibleModule(argument_spec=ARGUMENT_SPEC, supports_check_mode=True)
    try:
        observations = observe_all(module.params["paths"])
    except (TypeError, ValueError) as exc:
        module.fail_json(msg=str(exc))
    module.exit_json(changed=False, observations=typ.cast("list", observations))


if __name__ == "__main__":
    main()
