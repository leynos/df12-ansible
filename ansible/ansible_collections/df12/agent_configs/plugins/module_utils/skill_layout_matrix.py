"""Observe a validated skill layout matrix in one pass.

The matrix preserves the caller's group and skill input order and correlates
every observation with the group that requested it, so a playbook can assert
over a flat target list. It counts root, directory, and marker states, and it
distinguishes an observation error from an absent, blocked, or deliberately
unobserved entry.
"""

from __future__ import annotations

import collections
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_layout_observation,
    skill_layout_request,
)

_STATES = ("absent", "blocked", "error", "present", "unobserved")


def _observe_group(
    group: skill_layout_request.SkillGroup, group_index: int
) -> tuple[dict[str, object], list[skill_layout_observation.Observation]]:
    """Observe one group's root and skills.

    Returns
    -------
    tuple
        The group observation and its flat target observations.
    """
    root = skill_layout_observation.observe_path(group.root)
    skills: list[dict[str, object]] = []
    targets: list[skill_layout_observation.Observation] = []
    for index, name in enumerate(group.skills):
        directory = skill_layout_observation.observe_path(str(Path(group.root) / name))
        marker = skill_layout_observation.observe_marker(directory)
        skills.append({"name": name, "directory": directory, "marker": marker})
        targets.append({
            "group": group.id,
            "group_index": group_index,
            "index": index,
            "root": group.root,
            "name": name,
            "directory": directory,
            "marker": marker,
        })
    return {"id": group.id, "root": root, "skills": skills}, targets


def _state_counts(counts: collections.Counter[str]) -> dict[str, int]:
    """Return every known state count, including zero entries.

    Returns
    -------
    dict
        State names mapped to their observed counts.
    """
    return {state: counts.get(state, 0) for state in _STATES}


def _state_of(observation: object) -> str:
    """Read the state from one nested observation mapping.

    Returns
    -------
    str
        The nested observation's state.
    """
    return typ.cast("str", typ.cast("dict[str, object]", observation)["state"])


def _summarise(
    groups: list[dict[str, object]],
    targets: list[skill_layout_observation.Observation],
) -> dict[str, object]:
    """Count root, directory, and marker states for the observed matrix.

    Returns
    -------
    dict
        Group and target counts, per-state counts, and the error total.
    """
    root_states = collections.Counter(_state_of(group["root"]) for group in groups)
    directory_states = collections.Counter(
        _state_of(target["directory"]) for target in targets
    )
    marker_states = collections.Counter(
        _state_of(target["marker"]) for target in targets
    )
    errors = (
        root_states.get("error", 0)
        + directory_states.get("error", 0)
        + marker_states.get("error", 0)
    )
    return {
        "groups": len(groups),
        "targets": len(targets),
        "root_states": _state_counts(root_states),
        "directory_states": _state_counts(directory_states),
        "marker_states": _state_counts(marker_states),
        "errors": errors,
    }


def observe_groups(
    groups: list[skill_layout_request.SkillGroup],
) -> dict[str, object]:
    """Observe every requested skill directory and marker in input order.

    Parameters
    ----------
    groups
        Validated groups from
        :func:`skill_layout_request.validate_groups`.

    Returns
    -------
    dict
        ``groups`` holds one root observation and its skill observations per
        requested group. ``targets`` is the flat, correlated list in group and
        input order. ``summary`` counts states, and ``complete`` is ``False``
        when any root, directory, or marker observation failed with ``error``.
        Absent, blocked, and unobserved entries are observations, not errors.
    """
    group_observations: list[dict[str, object]] = []
    targets: list[skill_layout_observation.Observation] = []
    for group_index, group in enumerate(groups):
        observation, group_targets = _observe_group(group, group_index)
        group_observations.append(observation)
        targets.extend(group_targets)
    summary = _summarise(group_observations, targets)
    return {
        "groups": group_observations,
        "targets": targets,
        "summary": summary,
        "complete": summary["errors"] == 0,
    }
