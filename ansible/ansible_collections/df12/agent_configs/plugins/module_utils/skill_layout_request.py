"""Validate the structured request for a skill layout observation.

The caller owns the matrix: groups pair a stable identity and an absolute root
with the skill-directory names expected beneath it. This module turns that
untrusted value into immutable groups, rejecting malformed input with messages
that name the offending group and skill position. It reads no filesystem state
and observes nothing; :mod:`skill_layout_matrix` turns accepted groups into
observations.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_pack_discovery,
)

_GROUP_KEYS = frozenset({"id", "root", "skills"})


class SkillLayoutRequestError(ValueError):
    """Report an invalid layout request with indexed caller context."""


@dataclasses.dataclass(frozen=True, slots=True)
class SkillGroup:
    """One requested root and the skill names to observe beneath it."""

    id: str
    root: str
    skills: tuple[str, ...]


def _reject(index: int, message: str) -> typ.NoReturn:
    """Raise one indexed request-rejection message.

    Raises
    ------
    SkillLayoutRequestError
        Always, with the group index prepended to the message.
    """
    msg = f"groups[{index}]: {message}"
    raise SkillLayoutRequestError(msg)


def _require_text(value: object, index: int, field: str) -> str:
    """Return a required non-empty string or reject its position.

    Returns
    -------
    str
        The accepted non-empty string.
    """
    if not isinstance(value, str) or not value:
        _reject(index, f"{field} must be a non-empty string")
    return value


def _reject_embedded_nul(value: str, index: int, field: str) -> None:
    """Reject a field that carries a NUL before any filesystem call sees it."""
    if "\x00" in value:
        _reject(index, f"{field} {value!r} must not contain a NUL character")


def _validated_root(value: object, index: int) -> str:
    """Expand one root and require an absolute path without collapsing ``..``.

    Python 3.12 raises ``RuntimeError`` from ``expanduser()`` when a ``~user``
    prefix names no resolvable home directory. That is a malformed request, so
    it is translated into the indexed rejection rather than escaping as a
    traceback. An embedded NUL is rejected for the same reason: it survives
    string validation, then makes every later filesystem call raise
    ``ValueError``, which is not an ``OSError`` the observations classify.

    Returns
    -------
    str
        The expanded absolute root.
    """
    raw = _require_text(value, index, "root")
    _reject_embedded_nul(raw, index, "root")
    try:
        expanded = Path(raw).expanduser()
    except RuntimeError:
        _reject(index, f"root {raw!r} cannot be expanded to a home directory")
    if not expanded.is_absolute():
        _reject(index, f"root must be an absolute path, got {raw!r}")
    return str(expanded)


def _validated_skill_name(value: object, index: int, position: int) -> str:
    """Validate one skill name with the shared pack-name rule.

    The shared rule rejects only empty, hidden and separator-bearing names, so
    an embedded NUL is checked here: it would reach ``lstat`` and raise a
    ``ValueError`` that neither the observations nor the entry point handle.

    Returns
    -------
    str
        The accepted skill name.
    """
    name = _require_text(value, index, f"skills[{position}]")
    _reject_embedded_nul(name, index, f"skills[{position}]")
    try:
        skill_pack_discovery.validate_pack_name(name)
    except ValueError as exc:
        _reject(index, f"skills[{position}]: {exc}")
    return name


def _validated_skills(value: object, index: int) -> tuple[str, ...]:
    """Return unique skill names in input order.

    Returns
    -------
    tuple[str, ...]
        Accepted names, in input order.
    """
    if not isinstance(value, list) or not value:
        _reject(index, "skills must be a non-empty list of skill names")
    names: list[str] = []
    for position, item in enumerate(value):
        name = _validated_skill_name(item, index, position)
        if name in names:
            _reject(index, f"skills[{position}] duplicates {name!r}")
        names.append(name)
    return tuple(names)


def _group_keys_message(keys: cabc.Set[str]) -> str:
    """Describe missing and unknown group keys for one rejection.

    Returns
    -------
    str
        A clause naming whichever expected keys are missing or unknown.
    """
    details = []
    missing = sorted(_GROUP_KEYS - keys)
    if missing:
        details.append(f"missing {missing}")
    unknown = sorted(keys - _GROUP_KEYS)
    if unknown:
        details.append(f"unknown {unknown}")
    return f"must contain exactly id, root and skills ({'; '.join(details)})"


def _validated_group_keys(value: cabc.Mapping, index: int) -> set[str]:
    """Return a group mapping's string keys, rejecting any other key type.

    A direct Python caller can supply an integer key, which JSON never can.
    Sorting a set that mixes key types would raise ``TypeError`` before the
    request error, so the type is checked before the keys are described.

    Returns
    -------
    set[str]
        The mapping's keys, all strings.
    """
    offending = sorted(repr(key) for key in value if not isinstance(key, str))
    if offending:
        _reject(index, f"keys must be strings, got {offending}")
    return {key for key in value if isinstance(key, str)}


def _validated_group(value: object, index: int) -> SkillGroup:
    """Validate one group mapping and expand its root.

    Returns
    -------
    SkillGroup
        The validated group with its expanded root.
    """
    if not isinstance(value, cabc.Mapping):
        _reject(index, "must be a mapping with exactly id, root and skills")
    keys = _validated_group_keys(value, index)
    if keys != _GROUP_KEYS:
        _reject(index, _group_keys_message(keys))
    return SkillGroup(
        id=_require_text(value["id"], index, "id"),
        root=_validated_root(value["root"], index),
        skills=_validated_skills(value["skills"], index),
    )


def _reject_duplicate_ids(groups: list[SkillGroup]) -> None:
    """Reject a reused group identifier, naming both positions."""
    seen: dict[str, int] = {}
    for index, group in enumerate(groups):
        first = seen.setdefault(group.id, index)
        if first != index:
            _reject(index, f"id {group.id!r} duplicates groups[{first}].id")


def validate_groups(raw: object) -> list[SkillGroup]:
    """Validate one structured layout request and expand its roots.

    Parameters
    ----------
    raw
        Value supplied for the module's ``groups`` option: a non-empty list of
        mappings with exactly ``id``, ``root`` and ``skills``. Group ids and the
        skill names within a group must be unique. Roots are expanded with
        ``~`` but their ``..`` components are preserved.

    Returns
    -------
    list[SkillGroup]
        Requested groups in input order.

    Raises
    ------
    SkillLayoutRequestError
        If the vector, a group, or a skill name is malformed. The message names
        the group index and, where relevant, the skill index.
    """
    if not isinstance(raw, list) or not raw:
        msg = "groups must be a non-empty list of mappings with id, root and skills"
        raise SkillLayoutRequestError(msg)
    groups = [_validated_group(value, index) for index, value in enumerate(raw)]
    _reject_duplicate_ids(groups)
    return groups
