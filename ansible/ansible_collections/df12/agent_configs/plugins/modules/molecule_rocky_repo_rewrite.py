#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Rewrite the Rocky Linux repository files of a disposable Molecule container.

The Rocky 10 container image names its repositories with ``mirrorlist=`` URLs,
and a transiently empty mirrorlist makes DNF fail before package resolution.
The shared Molecule bootstrap used to find the repository files and then call
``ansible.builtin.replace`` once per file for each substitution, which is one
remote dispatch per file and substitution in every scenario that runs DNF.
This module does the whole rewrite in one run: it matches the files once,
applies every substitution to each file in memory and writes a file only if
its text changed.

It edits system repository sources, which production roles must never do, so
it refuses to run anywhere but inside a container.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import stat
import tempfile
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: molecule_rocky_repo_rewrite
short_description: Rewrite Rocky repository files in a Molecule container
version_added: "1.0.0"
description:
  - Apply every substitution to every repository file in C(directory) whose
    name matches one of C(patterns), in one run.
  - Each substitution follows C(ansible.builtin.replace): the regular
    expression is compiled with C(re.MULTILINE), every match is replaced, and
    C(replace) may use group back-references.
  - A file is rewritten, atomically and with its owner and mode kept, only if
    its text changes, so a second run changes nothing.
  - For Molecule fixtures only. The module fails unless one of
    C(container_markers) exists, because production roles must leave
    repository sources unchanged.
options:
  directory:
    description:
      - Directory holding the repository files.
    type: path
    default: /etc/yum.repos.d
  patterns:
    description:
      - Shell-style patterns for the file names to rewrite.
      - Only regular files directly inside C(directory) match.
    type: list
    elements: str
    default: ["rocky*.repo"]
  substitutions:
    description:
      - Substitutions applied to each file, in order.
    type: list
    elements: dict
    required: true
    suboptions:
      regexp:
        description:
          - Regular expression to find, compiled with C(re.MULTILINE).
        type: str
        required: true
      replace:
        description:
          - Replacement text; group back-references are expanded.
        type: str
        required: true
  container_markers:
    description:
      - Paths whose presence shows the host is a container.
    type: list
    elements: path
    default: ["/run/.containerenv", "/.dockerenv"]
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Use the direct Rocky baseurls instead of the mirrorlists
  df12.agent_configs.molecule_rocky_repo_rewrite:
    substitutions:
      - {regexp: '^mirrorlist=', replace: '#mirrorlist='}
      - {regexp: '^#baseurl=', replace: 'baseurl='}
"""

RETURN = r"""
changed:
  description: Whether any file was rewritten.
  returned: always
  type: bool
files:
  description: One entry per matched file, in name order.
  returned: always
  type: list
  elements: dict
  contains:
    path:
      description: The repository file.
      type: str
    changed:
      description: Whether the file's text changed.
      type: bool
    replacements:
      description: Matches replaced by each substitution, in request order.
      type: list
      elements: int
"""

ARGUMENT_SPEC: dict[str, typ.Any] = {
    "directory": {"type": "path", "default": "/etc/yum.repos.d"},
    "patterns": {"type": "list", "elements": "str", "default": ["rocky*.repo"]},
    "substitutions": {
        "type": "list",
        "elements": "dict",
        "required": True,
        "options": {
            "regexp": {"type": "str", "required": True},
            "replace": {"type": "str", "required": True},
        },
    },
    "container_markers": {
        "type": "list",
        "elements": "path",
        "default": ["/run/.containerenv", "/.dockerenv"],
    },
}


def matching_files(directory: Path, patterns: list[str]) -> list[Path]:
    """Return the regular files in directory that match any pattern, by name.

    A listing or ``lstat`` failure propagates as ``OSError``; ``rewrite_all``
    handles it and reports it as the run's failure.

    Returns
    -------
    list[Path]
        Matching regular files; none when the directory is absent.
    """
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if any(fnmatch.fnmatchcase(path.name, pattern) for pattern in patterns)
        and stat.S_ISREG(path.lstat().st_mode)
    )


def apply_substitutions(
    text: str, compiled: list[tuple[re.Pattern[str], str]]
) -> tuple[str, list[int]]:
    """Apply each substitution in order.

    Returns
    -------
    tuple[str, list[int]]
        The rewritten text and the number of matches each substitution made.
    """
    counts: list[int] = []
    for pattern, replacement in compiled:
        text, count = pattern.subn(replacement, text)
        counts.append(count)
    return text, counts


def write_atomically(path: Path, text: str) -> None:
    """Replace path with text, keeping its mode and owner.

    Raises
    ------
    OSError
        If the replacement cannot be staged or moved into place; the staged
        file is removed first.
    """
    info = path.stat()
    handle, staged = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        staged_path = Path(staged)
        staged_path.chmod(stat.S_IMODE(info.st_mode))
        shutil.chown(staged_path, user=info.st_uid, group=info.st_gid)
        staged_path.replace(path)
    except OSError:
        Path(staged).unlink(missing_ok=True)
        raise


def rewrite_file(
    path: Path, compiled: list[tuple[re.Pattern[str], str]], *, check_mode: bool
) -> dict[str, object]:
    """Rewrite one repository file and describe the outcome.

    Returns
    -------
    dict[str, object]
        The file's ``path``, whether its text ``changed`` and the per-
        substitution ``replacements`` counts.
    """
    with path.open(encoding="utf-8", newline="") as stream:
        before = stream.read()
    after, counts = apply_substitutions(before, compiled)
    changed = after != before
    if changed and not check_mode:
        write_atomically(path, after)
    return {"path": str(path), "changed": changed, "replacements": counts}


def compile_substitutions(
    params: dict[str, typ.Any],
) -> list[tuple[re.Pattern[str], str]]:
    """Compile every substitution so an invalid one is found before any write.

    Returns
    -------
    list[tuple[re.Pattern[str], str]]
        Each compiled expression with its replacement, in request order.

    Raises
    ------
    ValueError
        If a regexp is invalid.
    """
    try:
        return [
            (re.compile(item["regexp"], re.MULTILINE), item["replace"])
            for item in params["substitutions"]
        ]
    except re.error as exc:
        msg = f"Invalid substitution regexp: {exc}"
        raise ValueError(msg) from exc


def rewrite_all(
    params: dict[str, typ.Any],
    compiled: list[tuple[re.Pattern[str], str]],
    *,
    check_mode: bool,
) -> tuple[list[dict[str, object]], str | None]:
    """Rewrite each matching file, keeping the outcomes of those already done.

    A directory that cannot be listed, or a file that cannot be read, decoded
    or written, stops the run, but the files rewritten before it stay in the
    report so a partial run is visible.

    Returns
    -------
    tuple[list[dict[str, object]], str | None]
        One outcome per file rewritten, in name order, and the failure message
        for the directory or file that stopped the run, or ``None`` when all
        succeeded.
    """
    outcomes: list[dict[str, object]] = []
    directory = Path(params["directory"])
    try:
        paths = matching_files(directory, params["patterns"])
    except OSError as exc:
        return outcomes, f"Cannot list Rocky repository directory {directory}: {exc}"
    for path in paths:
        try:
            outcomes.append(rewrite_file(path, compiled, check_mode=check_mode))
        except (OSError, UnicodeDecodeError) as exc:
            return outcomes, f"Cannot rewrite Rocky repository file {path}: {exc}"
    return outcomes, None


def main() -> None:
    """Refuse outside a container, then rewrite every matching file."""
    module = AnsibleModule(argument_spec=ARGUMENT_SPEC, supports_check_mode=True)
    params = module.params
    if not any(Path(marker).exists() for marker in params["container_markers"]):
        module.fail_json(
            msg=(
                "molecule_rocky_repo_rewrite edits system repository sources and "
                "runs only inside a container; none of "
                f"{params['container_markers']} exists"
            )
        )
    try:
        compiled = compile_substitutions(params)
    except ValueError as exc:
        module.fail_json(msg=str(exc))
    files, failure = rewrite_all(params, compiled, check_mode=module.check_mode)
    changed = any(entry["changed"] for entry in files)
    if failure is not None:
        module.fail_json(msg=failure, changed=changed, files=files)
    module.exit_json(changed=changed, files=files)


if __name__ == "__main__":
    main()
