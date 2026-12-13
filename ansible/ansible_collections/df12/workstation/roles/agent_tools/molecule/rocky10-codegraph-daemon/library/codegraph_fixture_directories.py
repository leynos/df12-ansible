#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Create a vector of fixture directories with their owner, group and mode.

This container-only fixture interface replaces a per-directory ``file`` loop in
the ``rocky10-codegraph-daemon`` Molecule scenario with one invocation. It
plans the complete vector from read-only observations before it changes
anything, so a malformed or conflicting request leaves the target untouched,
and it then applies the plan in the order submitted.

A missing parent must be listed before its child, and an existing
non-directory, including a symbolic link, is a conflict, not something to replace.
"""

from __future__ import annotations

import dataclasses as dc
import grp
import os
import pwd
import re
import stat
import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

ERROR_PREFIX = "[codegraph-fixture-directories]"
_ENTRY_KEYS = frozenset({"path", "owner", "group", "mode"})
_REQUIRED_KEYS = frozenset({"path", "mode"})
_MODE = re.compile(r"[0-7]{3,4}")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")

DOCUMENTATION = r"""
---
module: codegraph_fixture_directories
short_description: Create a vector of fixture directories in one invocation
version_added: "1.0.0"
description:
  - Create or correct every directory in an ordered vector, each with an
    explicit mode and optional owner and group, in a single module call.
  - This is a container-only fixture interface for the
    C(rocky10-codegraph-daemon) Molecule scenario; no role installs it.
  - The whole vector is validated and planned from read-only observations
    before any change, so an invalid or conflicting request changes nothing.
  - Existing correct state is a no-op. Check mode reports the planned changes
    without making them.
options:
  directories:
    description:
      - Ordered vector of directory specifications.
      - Each entry has an absolute, normalised C(path), an octal C(mode) such
        as C('0755'), and optionally C(owner) and C(group) names. An omitted
        owner or group is left unchanged on an existing directory.
      - Every missing parent must appear earlier in the vector.
    type: list
    elements: dict
    required: true
author:
  - df12 project contributors
"""

EXAMPLES = r"""
- codegraph_fixture_directories:
    directories:
      - {path: /home/cgowner/.bun, owner: cgowner, group: cgowner, mode: '0755'}
      - {path: /home/cgowner/.bun/bin, owner: cgowner, group: cgowner, mode: '0755'}
"""

RETURN = r"""
changed:
  description: Whether any directory was, or in check mode would be, changed.
  returned: always
  type: bool
check_mode:
  description: Whether the module ran in check mode.
  returned: always
  type: bool
results:
  description: One entry per directory, in submitted order, with C(path),
    C(changed) and the C(actions) among C(created), C(owner), C(group) and
    C(mode) that were applied or planned.
  returned: always
  type: list
  elements: dict
"""


class DirectoryError(Exception):
    """Report an invalid request, a conflicting object or a failed change."""

    def __init__(self, message: str) -> None:
        """Store *message* and start with no completed results."""
        super().__init__(message)
        self.results: list[dict[str, object]] = []


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class DirectorySpec:
    """One validated directory specification."""

    path: Path
    mode: int
    owner: str | None
    group: str | None


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class Plan:
    """The changes one directory needs, as observed before any change."""

    spec: DirectorySpec
    actions: tuple[str, ...]
    uid: int | None
    gid: int | None


def _fail(message: str, cause: BaseException | None = None) -> typ.NoReturn:
    """Raise a directory failure carrying *message*.

    Raises
    ------
    DirectoryError
    """
    raise DirectoryError(message) from cause


def _name(value: object, where: str) -> str | None:
    """Return an optional owner or group name, or fail when malformed.

    Returns
    -------
    str | None
    """
    if value is None:
        return None
    if not isinstance(value, str) or _NAME.fullmatch(value) is None:
        _fail(f"{ERROR_PREFIX} {where}: must be an account name")
    return value


def _mode(value: object, where: str) -> int:
    """Return *value* as a permission integer, or fail when malformed.

    Returns
    -------
    int
    """
    if not isinstance(value, str) or _MODE.fullmatch(value) is None:
        _fail(f"{ERROR_PREFIX} {where}.mode: must be an octal string such as '0755'")
    return int(value, 8)


def _path(value: object, where: str) -> Path:
    """Return *value* as an absolute normalised path, or fail.

    Returns
    -------
    Path
    """
    if not isinstance(value, str) or not value.startswith("/"):
        _fail(f"{ERROR_PREFIX} {where}.path: must be an absolute path")
    if value != "/" and os.path.normpath(value) != value:
        _fail(f"{ERROR_PREFIX} {where}.path: must be normalised, got {value!r}")
    if "\x00" in value:
        _fail(f"{ERROR_PREFIX} {where}.path: must not contain a null byte")
    return Path(value)


def _spec(entry: object, index: int) -> DirectorySpec:
    """Return one validated specification.

    Returns
    -------
    DirectorySpec
    """
    where = f"directories[{index}]"
    if not isinstance(entry, dict):
        _fail(f"{ERROR_PREFIX} {where}: must be a mapping")
    mapping = typ.cast("dict[str, object]", entry)
    keys = set(mapping)
    if _REQUIRED_KEYS - keys or keys - _ENTRY_KEYS:
        _fail(
            f"{ERROR_PREFIX} {where}: keys must include {sorted(_REQUIRED_KEYS)} "
            f"and be within {sorted(_ENTRY_KEYS)}, got {sorted(keys)}"
        )
    return DirectorySpec(
        path=_path(mapping["path"], where),
        mode=_mode(mapping["mode"], where),
        owner=_name(mapping.get("owner"), f"{where}.owner"),
        group=_name(mapping.get("group"), f"{where}.group"),
    )


def validate_directories(directories: object) -> tuple[DirectorySpec, ...]:
    """Validate the complete vector before any observation or change.

    Parameters
    ----------
    directories
        Raw ``directories`` argument from the playbook.

    Returns
    -------
    tuple[DirectorySpec, ...]
        Validated specifications in request order, or a raised ``DirectoryError``.
    """
    if not isinstance(directories, list) or not directories:
        _fail(f"{ERROR_PREFIX} directories: must be a non-empty list")
    specs = tuple(_spec(entry, index) for index, entry in enumerate(directories))
    seen: dict[Path, int] = {}
    for index, spec in enumerate(specs):
        if spec.path in seen:
            _fail(
                f"{ERROR_PREFIX} directories[{index}].path: already used at "
                f"directories[{seen[spec.path]}]"
            )
        seen[spec.path] = index
    return specs


def _ids(spec: DirectorySpec) -> tuple[int | None, int | None]:
    """Return the numeric owner and group a specification names.

    Returns
    -------
    tuple[int | None, int | None]
    """
    try:
        uid = None if spec.owner is None else pwd.getpwnam(spec.owner).pw_uid
        gid = None if spec.group is None else grp.getgrnam(spec.group).gr_gid
    except KeyError as exc:
        _fail(f"{ERROR_PREFIX} {spec.path}: unknown account or group {exc}", exc)
    return uid, gid


def _parent_available(parent: Path, path: Path, created: frozenset[Path]) -> bool:
    """Report whether *parent* exists or is listed earlier in the vector.

    Returns
    -------
    bool
    """
    return parent == path or parent in created or parent.is_dir()


def _observe(spec: DirectorySpec, created: frozenset[Path]) -> Plan:
    """Return what *spec* needs, failing on a conflict or missing parent.

    Returns
    -------
    Plan
    """
    uid, gid = _ids(spec)
    try:
        info = os.lstat(spec.path)
    except FileNotFoundError:
        return _plan_missing(spec, created, uid, gid)
    except OSError as exc:
        _fail(f"{ERROR_PREFIX} {spec.path}: could not observe it: {exc}", exc)
    return _plan_existing(spec, info, uid, gid)


def _plan_missing(
    spec: DirectorySpec, created: frozenset[Path], uid: int | None, gid: int | None
) -> Plan:
    """Plan creating an absent directory whose parent will exist.

    Returns
    -------
    Plan
    """
    parent = spec.path.parent
    if not _parent_available(parent, spec.path, created):
        _fail(
            f"{ERROR_PREFIX} {spec.path}: parent {parent} is missing and is "
            "not listed earlier"
        )
    return Plan(spec=spec, actions=("created",), uid=uid, gid=gid)


def _plan_existing(
    spec: DirectorySpec, info: os.stat_result, uid: int | None, gid: int | None
) -> Plan:
    """Plan correcting an existing directory, refusing anything else.

    Returns
    -------
    Plan
    """
    if not stat.S_ISDIR(info.st_mode):
        kind = "symbolic link" if stat.S_ISLNK(info.st_mode) else "non-directory"
        _fail(f"{ERROR_PREFIX} {spec.path}: exists as a {kind}, not a directory")
    differences = (
        ("owner", uid is not None and info.st_uid != uid),
        ("group", gid is not None and info.st_gid != gid),
        ("mode", stat.S_IMODE(info.st_mode) != spec.mode),
    )
    actions = tuple(name for name, differs in differences if differs)
    return Plan(spec=spec, actions=actions, uid=uid, gid=gid)


def plan_directories(specs: tuple[DirectorySpec, ...]) -> tuple[Plan, ...]:
    """Observe every directory and plan the whole vector without changing any.

    Returns
    -------
    tuple[Plan, ...]
    """
    created: set[Path] = set()
    plans: list[Plan] = []
    for spec in specs:
        plan = _observe(spec, frozenset(created))
        if "created" in plan.actions:
            created.add(spec.path)
        plans.append(plan)
    return tuple(plans)


def _apply(plan: Plan) -> None:
    """Make one planned change, raising ``OSError`` on a filesystem failure."""
    spec = plan.spec
    if "created" in plan.actions:
        spec.path.mkdir()
    if "created" in plan.actions or "mode" in plan.actions:
        # An explicit chmod, because mkdir's mode argument is masked by umask.
        spec.path.chmod(spec.mode)
    if plan.uid is not None or plan.gid is not None:
        uid = -1 if plan.uid is None else plan.uid
        gid = -1 if plan.gid is None else plan.gid
        current = os.lstat(spec.path)
        if uid not in {-1, current.st_uid} or gid not in {-1, current.st_gid}:
            os.chown(spec.path, uid, gid)


def _result(plan: Plan) -> dict[str, object]:
    """Return the report entry for *plan*.

    Returns
    -------
    dict[str, object]
    """
    return {
        "path": str(plan.spec.path),
        "changed": bool(plan.actions),
        "actions": list(plan.actions),
    }


def apply_plans(
    plans: tuple[Plan, ...], *, check_mode: bool
) -> list[dict[str, object]]:
    """Apply *plans* in order, or only report them in check mode.

    Returns
    -------
    list[dict[str, object]]

    """
    results: list[dict[str, object]] = []
    for plan in plans:
        if plan.actions and not check_mode:
            try:
                _apply(plan)
            except OSError as exc:
                failure = DirectoryError(
                    f"{ERROR_PREFIX} {plan.spec.path}: failed after "
                    f"{len(results)} of {len(plans)} directories: {exc}"
                )
                failure.results = results
                raise failure from exc
        results.append(_result(plan))
    return results


def main() -> None:
    """Run the Ansible module entrypoint."""
    module = AnsibleModule(
        argument_spec={
            "directories": {"type": "list", "elements": "dict", "required": True},
        },
        supports_check_mode=True,
    )
    try:
        specs = validate_directories(module.params["directories"])
        plans = plan_directories(specs)
        results = apply_plans(plans, check_mode=module.check_mode)
    except DirectoryError as exc:
        module.fail_json(msg=str(exc), results=exc.results)
        return
    module.exit_json(
        changed=any(result["changed"] for result in results),
        check_mode=module.check_mode,
        results=results,
    )


if __name__ == "__main__":
    main()
