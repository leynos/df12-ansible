#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Build one deterministic tar bundle from an explicit fixture manifest.

This is the controller half of fixture staging for the
``rocky10-codegraph-daemon`` Molecule scenario. The play runs it on the
controller, where the checkout lives, and transfers the result with one
``unarchive`` task. Target Python cannot open controller paths, so the two
halves stay separate.

The manifest is the only input: each entry names a source file below
``src_root``, the archive member it becomes, and its mode. Nothing is
discovered, so no cache, backup or unrelated file can enter the bundle. Every
member is a regular file owned by root with a fixed modification time, so the
same manifest always yields the same bytes and a repeat run changes nothing.
"""

from __future__ import annotations

import dataclasses as dc
import hashlib
import io
import os
import re
import tarfile
import typing as typ
from pathlib import Path, PurePosixPath

from ansible.module_utils.basic import AnsibleModule

ERROR_PREFIX = "[codegraph-fixture-bundle]"
_ENTRY_KEYS = frozenset({"src", "dest", "mode"})
_MODE = re.compile(r"0?[0-7]{3}")
# A fixed instant (2000-01-01 UTC) so identical manifests give identical bytes.
_MTIME = 946684800

DOCUMENTATION = r"""
---
module: codegraph_fixture_bundle
short_description: Build a deterministic tar bundle from a fixture manifest
version_added: "1.0.0"
description:
  - Read the files an explicit manifest names from the controller checkout and
    write them into one uncompressed tar archive.
  - This is a container-only fixture interface for the
    C(rocky10-codegraph-daemon) Molecule scenario; run it on the controller
    and extract the archive on the target with C(ansible.builtin.unarchive).
  - Members are root-owned regular files with the manifest's modes and a
    fixed modification time, so the archive is reproducible and a repeat run
    reports no change.
  - Check mode builds the archive in memory and reports whether it would
    change the file on disk.
options:
  src_root:
    description: Absolute directory every C(src) is resolved below.
    type: path
    required: true
  archive:
    description: Absolute path of the tar archive to write.
    type: path
    required: true
  files:
    description:
      - Ordered manifest. Each entry has a C(src) relative to C(src_root), a
        C(dest) archive member name relative to the extraction directory, and
        an octal C(mode) such as C('0644').
      - A C(src) must be a regular file that stays below C(src_root) once
        resolved; symbolic links are refused. Each C(dest) is unique, relative,
        normalised and a bare path with no C(..).
    type: list
    elements: dict
    required: true
author:
  - df12 project contributors
"""

EXAMPLES = r"""
- codegraph_fixture_bundle:
    src_root: "{{ playbook_dir }}/files"
    archive: "{{ molecule_ephemeral_directory }}/codegraph-support.tar"
    files:
      - src: codegraph_fixture_support.py
        dest: codegraph_fixture_support.py
        mode: '0644'
  delegate_to: localhost
"""

RETURN = r"""
changed:
  description: Whether the archive on disk was, or in check mode would be, replaced.
  returned: always
  type: bool
check_mode:
  description: Whether the module ran in check mode.
  returned: always
  type: bool
archive:
  description: The archive path.
  returned: success
  type: str
sha256:
  description: Digest of the complete archive.
  returned: success
  type: str
members:
  description: One entry per member in manifest order, with C(dest), C(mode),
    C(size) and the C(sha256) of its contents.
  returned: success
  type: list
  elements: dict
"""


class BundleError(Exception):
    """Report an invalid manifest, an unusable source or a failed write."""


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class Member:
    """One validated manifest entry with its source bytes read."""

    dest: str
    mode: int
    content: bytes

    @property
    def digest(self) -> str:
        """SHA-256 of the member's contents."""
        return hashlib.sha256(self.content).hexdigest()


def _fail(message: str, cause: BaseException | None = None) -> typ.NoReturn:
    """Raise a bundle failure carrying *message*.

    Raises
    ------
    BundleError
    """
    raise BundleError(message) from cause


def _dest(value: object, where: str) -> str:
    """Return a validated archive member name.

    Returns
    -------
    str
    """
    if not isinstance(value, str) or not value:
        _fail(f"{ERROR_PREFIX} {where}.dest: must be a non-empty string")
    path = PurePosixPath(value)
    unsafe = (path.is_absolute(), ".." in path.parts, "." in path.parts)
    if any(unsafe) or str(path) != value:
        _fail(f"{ERROR_PREFIX} {where}.dest: must be a relative, normalised name")
    return value


def _mode(value: object, where: str) -> int:
    """Return a validated permission integer.

    Returns
    -------
    int
    """
    if not isinstance(value, str) or _MODE.fullmatch(value) is None:
        _fail(f"{ERROR_PREFIX} {where}.mode: must be an octal string such as '0644'")
    return int(value, 8)


def _source(root: Path, value: object, where: str) -> bytes:
    """Return the bytes of a source file that stays below *root*.

    Returns
    -------
    bytes
    """
    if not isinstance(value, str) or not value:
        _fail(f"{ERROR_PREFIX} {where}.src: must be a path relative to src_root")
    if value.startswith("/"):
        _fail(f"{ERROR_PREFIX} {where}.src: must be a path relative to src_root")
    candidate = root / value
    try:
        if candidate.is_symlink():
            _fail(f"{ERROR_PREFIX} {where}.src: {value} is a symbolic link")
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(root.resolve(strict=True)):
            _fail(f"{ERROR_PREFIX} {where}.src: {value} escapes src_root")
        if not resolved.is_file():
            _fail(f"{ERROR_PREFIX} {where}.src: {value} is not a regular file")
        return resolved.read_bytes()
    except OSError as exc:
        _fail(f"{ERROR_PREFIX} {where}.src: could not read {value}: {exc}", exc)


def _member(root: Path, entry: object, index: int) -> Member:
    """Return the validated member one manifest entry describes.

    Returns
    -------
    Member
    """
    where = f"files[{index}]"
    if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
        _fail(f"{ERROR_PREFIX} {where}: keys must be {sorted(_ENTRY_KEYS)}")
    return Member(
        dest=_dest(entry["dest"], where),
        mode=_mode(entry["mode"], where),
        content=_source(root, entry["src"], where),
    )


def validate_manifest(root: Path, files: object) -> tuple[Member, ...]:
    """Validate the whole manifest and read every source before any write.

    Returns
    -------
    tuple[Member, ...]
    """
    if not isinstance(files, list) or not files:
        _fail(f"{ERROR_PREFIX} files: must be a non-empty list")
    members = tuple(_member(root, entry, index) for index, entry in enumerate(files))
    seen: dict[str, int] = {}
    for index, member in enumerate(members):
        if member.dest in seen:
            _fail(
                f"{ERROR_PREFIX} files[{index}].dest: already used at "
                f"files[{seen[member.dest]}]"
            )
        seen[member.dest] = index
    return members


def build_archive(members: tuple[Member, ...]) -> bytes:
    """Return the reproducible tar bytes for *members*.

    Returns
    -------
    bytes
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for member in members:
            info = tarfile.TarInfo(member.dest)
            info.size = len(member.content)
            info.mode = member.mode
            info.mtime = _MTIME
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            tar.addfile(info, io.BytesIO(member.content))
    return buffer.getvalue()


def _write(path: Path, data: bytes) -> bool:
    """Replace *path* with *data* atomically unless it already holds it.

    Returns
    -------
    bool
        Whether the file changed.
    """
    try:
        if path.is_file() and path.read_bytes() == data:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        staging = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        staging.write_bytes(data)
        staging.replace(path)
    except OSError as exc:
        _fail(f"{ERROR_PREFIX} could not write {path}: {exc}", exc)
    return True


def _absolute(label: str, path: Path) -> Path:
    """Return *path*, failing when it is not absolute.

    Returns
    -------
    Path
    """
    if not path.is_absolute():
        _fail(f"{ERROR_PREFIX} {label}: must be an absolute path")
    return path


def _differs(archive: Path, data: bytes) -> bool:
    """Report whether *archive* does not already hold *data*.

    Returns
    -------
    bool
    """
    return not (archive.is_file() and archive.read_bytes() == data)


def _report(member: Member) -> dict[str, object]:
    """Return the result entry for one archived member.

    Returns
    -------
    dict[str, object]
    """
    return {
        "dest": member.dest,
        "mode": f"{member.mode:04o}",
        "size": len(member.content),
        "sha256": member.digest,
    }


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec={
            "src_root": {"type": "path", "required": True},
            "archive": {"type": "path", "required": True},
            "files": {"type": "list", "elements": "dict", "required": True},
        },
        supports_check_mode=True,
    )
    try:
        root = _absolute("src_root", Path(module.params["src_root"]))
        archive = _absolute("archive", Path(module.params["archive"]))
        members = validate_manifest(root, module.params["files"])
        data = build_archive(members)
        changed = (
            _differs(archive, data) if module.check_mode else _write(archive, data)
        )
    except BundleError as exc:
        module.fail_json(msg=str(exc))
        return
    module.exit_json(
        changed=changed,
        check_mode=module.check_mode,
        archive=str(archive),
        sha256=hashlib.sha256(data).hexdigest(),
        members=[_report(member) for member in members],
    )


if __name__ == "__main__":
    main()
