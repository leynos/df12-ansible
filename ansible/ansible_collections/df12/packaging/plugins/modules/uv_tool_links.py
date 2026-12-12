#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Publish the files of a uv tool environment as symbolic links.

A uv tool environment can ship files that uv itself never links into the
user's tree, such as manual pages. The role used to ``find`` them, create the
destination directory, ``stat`` every destination and then ``file`` every link,
which is one remote dispatch per file. This module does the whole job in one
run: it matches the source files, creates the destination directory, and links
every file whose destination is free or already a symbolic link, leaving any
other entry (an operator's own file or directory) untouched.

Example playbook task::

    - name: Publish git-donkey manual pages
      df12.packaging.uv_tool_links:
        source_dir: /root/.local/share/uv/tools/git-donkey/share/man/man1
        pattern: "*.1"
        dest_dir: /root/.local/share/man/man1
"""

from __future__ import annotations

import stat
import tempfile
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: uv_tool_links
short_description: Link uv tool files into a user directory
version_added: "1.0.0"
description:
  - Create the destination directory (or correct its mode), then link every
    regular file in C(source_dir) that matches C(pattern) into it, in one run.
  - A destination that does not exist, or is already a symbolic link, is
    linked to the source file; a link that already points there is left
    alone and a stale or dangling link is replaced atomically.
  - Any other destination (a regular file, a directory) belongs to the
    operator and is never changed. It is reported in C(preserved).
  - A missing C(source_dir) matches nothing. The destination directory is
    still created, as the role's earlier C(file) task did.
options:
  source_dir:
    description:
      - Directory holding the files to publish. Only regular files directly
        inside it match; symbolic links and subdirectories are ignored.
    type: path
    required: true
  pattern:
    description:
      - Shell-style pattern matched against file names.
    type: str
    default: "*"
  dest_dir:
    description:
      - Directory that receives the links.
    type: path
    required: true
  mode:
    description:
      - Mode of C(dest_dir), applied when it is created or differs.
    type: str
    default: "0755"
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Publish manual pages without replacing operator-owned files
  df12.packaging.uv_tool_links:
    source_dir: "{{ uv_tools_directory.stdout }}/git-donkey/share/man/man1"
    pattern: "*.1"
    dest_dir: "{{ uv_tools_man1_dir }}"
"""

RETURN = r"""
changed:
  description:
    - Whether the directory was created or corrected, or any link was created
      or replaced.
  returned: always
  type: bool
created_dest_dir:
  description: Whether C(dest_dir) was created.
  returned: always
  type: bool
linked:
  description: File names whose link was created or replaced.
  returned: always
  type: list
  elements: str
unchanged:
  description: File names whose link already pointed at the source file.
  returned: always
  type: list
  elements: str
preserved:
  description: File names whose destination is operator-owned and was left alone.
  returned: always
  type: list
  elements: str
"""


def matching_files(source_dir: Path, pattern: str) -> list[Path]:
    """Return regular files directly in source_dir that match pattern, sorted.

    Returns
    -------
    list[Path]
        The matching regular files, or nothing when ``source_dir`` is absent.
    """
    if not source_dir.is_dir():
        return []
    return sorted(
        path
        for path in source_dir.glob(pattern)
        if path.parent == source_dir and stat.S_ISREG(path.lstat().st_mode)
    )


def classify(source: Path, dest: Path) -> str:
    """Return ``link``, ``unchanged`` or ``skip`` for one destination.

    Returns
    -------
    str
        ``link`` when the destination is free or a stale link, ``unchanged``
        when it already links to the source, ``skip`` when it is operator-owned.
    """
    try:
        info = dest.lstat()
    except FileNotFoundError:
        return "link"
    if not stat.S_ISLNK(info.st_mode):
        return "skip"
    return "unchanged" if dest.readlink() == source else "link"


def replace_link(source: Path, dest: Path) -> None:
    """Point dest at source atomically, so a reader never sees a gap.

    The link is staged inside a private directory that this call creates, so no
    name the operator already owns can be reused or removed. Both the link and
    the directory are cleaned up if the move fails.

    Raises
    ------
    OSError
        If the staged link cannot be created or moved into place.
    """
    staging = Path(tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}."))
    staged = staging / "link"
    try:
        staged.symlink_to(source)
        staged.replace(dest)
    except OSError:
        staged.unlink(missing_ok=True)
        raise
    finally:
        staging.rmdir()


def publish(
    module: AnsibleModule, files: list[Path], dest_dir: Path
) -> dict[str, list[str]]:
    """Link every file into dest_dir (or plan to, in check mode).

    Returns
    -------
    dict[str, list[str]]
        File names grouped as ``linked``, ``unchanged`` and ``preserved``.
    """
    outcome: dict[str, list[str]] = {"linked": [], "unchanged": [], "preserved": []}
    for source in files:
        dest = dest_dir / source.name
        action = classify(source, dest) if dest_dir.is_dir() else "link"
        match action:
            case "skip":
                outcome["preserved"].append(source.name)
            case "unchanged":
                outcome["unchanged"].append(source.name)
            case _:
                if not module.check_mode:
                    replace_link(source, dest)
                outcome["linked"].append(source.name)
    return outcome


def ensure_dest_dir(module: AnsibleModule, dest_dir: Path, mode: int) -> bool:
    """Create dest_dir or correct its mode, unless the run is a check.

    Returns
    -------
    bool
        Whether the directory was created or its mode differed.
    """
    exists = dest_dir.is_dir()
    drifted = not exists or stat.S_IMODE(dest_dir.stat().st_mode) != mode
    if drifted and not module.check_mode:
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_dir.chmod(mode)
    return drifted


def main() -> None:
    """Create the destination directory and publish every matching file."""
    module = AnsibleModule(
        argument_spec={
            "source_dir": {"type": "path", "required": True},
            "pattern": {"type": "str", "default": "*"},
            "dest_dir": {"type": "path", "required": True},
            "mode": {"type": "str", "default": "0755"},
        },
        supports_check_mode=True,
    )
    params = module.params
    dest_dir = Path(typ.cast("str", params["dest_dir"]))
    pattern: str = params["pattern"]
    if "/" in pattern:
        module.fail_json(msg=f"pattern must match file names, not paths: {pattern!r}")
    try:
        mode = int(params["mode"], 8)
    except ValueError:
        module.fail_json(msg=f"mode must be an octal string, got {params['mode']!r}")

    files = matching_files(Path(typ.cast("str", params["source_dir"])), pattern)
    created = not dest_dir.is_dir()
    try:
        dir_changed = ensure_dest_dir(module, dest_dir, mode)
        outcome = publish(module, files, dest_dir)
    except OSError as exc:
        module.fail_json(msg=f"Cannot publish links into {dest_dir}: {exc}")
    module.exit_json(
        changed=dir_changed or bool(outcome["linked"]),
        created_dest_dir=created,
        **outcome,
    )


if __name__ == "__main__":
    main()
