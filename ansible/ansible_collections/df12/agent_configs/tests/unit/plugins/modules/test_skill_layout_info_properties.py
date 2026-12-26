"""Hypothesis property tests for the layout request and observation matrix.

The sibling suites state the contract for named malformed cases and one mixed
tree. These properties generalise it: any accepted vector keeps caller order,
every rejection names the offending position, and every observation correlates
with the request that produced it. A generated tree then checks that the
summary states partition the observed targets.
"""

from __future__ import annotations

import operator
import string
import tempfile
import typing as typ
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_layout_matrix,
    skill_layout_request,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

# ``[a-z][a-z0-9-]{0,9}``, built from a head and a tail: the same names as a
# regular expression strategy gives, for under half the generation time.
_NAME = st.builds(
    str.__add__,
    st.sampled_from(string.ascii_lowercase),
    st.text(string.ascii_lowercase + string.digits + "-", max_size=9),
)
_STATE = st.sampled_from(["absent", "present", "symlink"])
_LAYOUT = st.lists(st.lists(_STATE, min_size=1, max_size=2), min_size=1, max_size=2)


def _groups() -> st.SearchStrategy[list[tuple[str, tuple[str, ...]]]]:
    """Return unique group ids, each with unique skill names."""
    skills = st.lists(_NAME, min_size=1, max_size=3, unique=True).map(tuple)
    return st.lists(
        st.tuples(_NAME, skills),
        min_size=1,
        max_size=3,
        unique_by=operator.itemgetter(0),
    )


def _raw(groups: list[tuple[str, tuple[str, ...]]]) -> list[dict[str, object]]:
    """Return the module request for one generated group list."""
    return [
        {
            "id": group_id,
            "root": f"/skill-layout-property/{group_id}",
            "skills": list(names),
        }
        for group_id, names in groups
    ]


def _materialise(base: Path, layout: list[list[str]]) -> list[dict[str, object]]:
    """Create each requested entry in its generated state and return the request."""
    request: list[dict[str, object]] = []
    for group_index, states in enumerate(layout):
        group_id = f"g{group_index}"
        root = base / group_id
        root.mkdir(parents=True)
        names = [f"s{group_index}-{index}" for index in range(len(states))]
        for name, state in zip(names, states, strict=True):
            directory = root / name
            match state:
                case "present":
                    directory.mkdir()
                    (directory / "SKILL.md").write_text("x", encoding="utf-8")
                case "symlink":
                    target = base / f"target-{group_id}-{name}"
                    target.mkdir()
                    directory.symlink_to(target)
        request.append({"id": group_id, "root": str(root), "skills": names})
    return request


def _observed(
    layout: list[list[str]],
) -> tuple[dict[str, object], list[skill_layout_request.SkillGroup]]:
    """Observe one generated tree before its temporary directory is removed."""
    with tempfile.TemporaryDirectory() as base:
        groups = skill_layout_request.validate_groups(_materialise(Path(base), layout))
        result = skill_layout_matrix.observe_groups(groups)
    return result, groups


# A single draw has stalled for 2.7 s on a loaded machine where the others took
# milliseconds, after many earlier text draws in the same process, so the time
# was not the strategy's. Only that one health check is off, and only here.
@settings(suppress_health_check=[HealthCheck.too_slow])
@given(groups=_groups())
def test_validate_groups_preserves_order_and_uniqueness(
    groups: list[tuple[str, tuple[str, ...]]],
) -> None:
    """Any accepted vector keeps input order and rejects no unseen duplicate."""
    validated = skill_layout_request.validate_groups(_raw(groups))

    assert [group.id for group in validated] == [group_id for group_id, _ in groups], (
        "group order must match the request"
    )
    assert [group.skills for group in validated] == [names for _, names in groups], (
        "skill order must match each group's request"
    )
    assert len({group.id for group in validated}) == len(validated), (
        "accepted group ids must be unique"
    )
    for group in validated:
        assert len(set(group.skills)) == len(group.skills), (
            f"accepted skills of {group.id!r} must be unique"
        )


@given(groups=_groups())
def test_duplicate_id_rejection_names_both_positions(
    groups: list[tuple[str, tuple[str, ...]]],
) -> None:
    """The repeated id is reported with the position it duplicates."""
    request = [*_raw(groups), _raw(groups)[-1]]
    repeated = len(request) - 1

    with pytest.raises(skill_layout_request.SkillLayoutRequestError) as raised:
        skill_layout_request.validate_groups(request)

    message = str(raised.value)
    assert f"groups[{repeated}]: id" in message, (
        "the rejection must name the repeated id's position"
    )
    assert f"duplicates groups[{repeated - 1}].id" in message, (
        "the rejection must name the repeated id and its first position"
    )


@given(groups=_groups(), data=st.data())
def test_duplicate_skill_rejection_names_the_repeated_position(
    groups: list[tuple[str, tuple[str, ...]]], data: st.DataObject
) -> None:
    """The repeated skill is reported at its own group and skill position."""
    group_index = data.draw(st.integers(min_value=0, max_value=len(groups) - 1))
    request = _raw(groups)
    names = typ.cast("list[str]", request[group_index]["skills"])
    request[group_index]["skills"] = [*names, names[0]]

    with pytest.raises(skill_layout_request.SkillLayoutRequestError) as raised:
        skill_layout_request.validate_groups(request)

    message = str(raised.value)
    assert f"groups[{group_index}]: skills[{len(names)}] duplicates" in message, (
        "the rejection must name the repeated skill's group and position"
    )


@given(groups=_groups(), data=st.data())
def test_nul_root_rejection_names_the_group(
    groups: list[tuple[str, tuple[str, ...]]], data: st.DataObject
) -> None:
    """A root carrying a NUL is rejected at its own group index."""
    group_index = data.draw(st.integers(min_value=0, max_value=len(groups) - 1))
    request = _raw(groups)
    request[group_index]["root"] = "/skill-layout-property/bad\x00root"

    with pytest.raises(skill_layout_request.SkillLayoutRequestError) as raised:
        skill_layout_request.validate_groups(request)

    message = str(raised.value)
    assert f"groups[{group_index}]: root" in message, (
        "the rejection must name the group whose root carries the NUL"
    )


@settings(max_examples=15, deadline=None)
@given(layout=_LAYOUT)
def test_observation_correlates_every_target_with_its_request(
    layout: list[list[str]],
) -> None:
    """Each target repeats the group and skill position that requested it."""
    result, groups = _observed(layout)
    targets = typ.cast("list[dict[str, object]]", result["targets"])

    assert len(targets) == sum(len(group.skills) for group in groups), (
        "every requested skill must produce exactly one target"
    )
    offset = 0
    for group_index, group in enumerate(groups):
        for index, name in enumerate(group.skills):
            target = targets[offset]
            offset += 1
            assert target["group_index"] == group_index, (
                "the target must name its requesting group"
            )
            assert target["index"] == index, (
                "the target must name its position within the group"
            )
            assert target["group"] == group.id, "the target must repeat the group id"
            assert target["name"] == name, "the target must repeat the skill name"


@settings(max_examples=15, deadline=None)
@given(layout=_LAYOUT)
def test_summary_states_partition_the_observed_targets(
    layout: list[list[str]],
) -> None:
    """Every directory and marker state is counted exactly once."""
    result, groups = _observed(layout)
    summary = typ.cast("dict[str, object]", result["summary"])
    expected = sum(len(group.skills) for group in groups)

    for field in ("directory_states", "marker_states"):
        counts = typ.cast("dict[str, int]", summary[field])
        assert sum(counts.values()) == expected, (
            f"the {field} counts must total the observed targets"
        )
    root_counts = typ.cast("dict[str, int]", summary["root_states"])
    assert sum(root_counts.values()) == len(groups), (
        "the root states must total the requested groups"
    )
    assert summary["targets"] == expected, "the summary must count every target"
