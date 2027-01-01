"""Decide keep or remove from facts alone, with no files."""

from __future__ import annotations

import dataclasses

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    skill_retirement,
)
from hypothesis import given
from hypothesis import strategies as st

_TREE = "a" * 40
_REMOVABLE = skill_retirement.PackFacts(
    managed=False,
    symlink=False,
    tree_id=_TREE,
    unreadable=False,
    deletable=True,
    trees=frozenset({_TREE}),
)
_TREE_IDS = st.one_of(st.none(), st.sampled_from([_TREE, "b" * 40]))
_FACTS = st.builds(
    skill_retirement.PackFacts,
    managed=st.booleans(),
    symlink=st.booleans(),
    tree_id=_TREE_IDS,
    unreadable=st.booleans(),
    deletable=st.booleans(),
    trees=st.frozensets(st.sampled_from([_TREE, "b" * 40])),
)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({}, None),
        ({"managed": True, "symlink": True, "unreadable": True}, "managed"),
        ({"symlink": True, "unreadable": True}, "symlink"),
        ({"unreadable": True, "tree_id": None, "deletable": False}, "unreadable"),
        ({"tree_id": "b" * 40, "deletable": False}, "modified"),
        ({"tree_id": None}, "modified"),
        ({"trees": frozenset()}, "modified"),
        ({"deletable": False}, "read-only"),
    ],
)
def test_reasons_are_given_in_order(
    changes: dict[str, object], reason: str | None
) -> None:
    """The first fact that forbids removal names the reason."""
    facts = dataclasses.replace(_REMOVABLE, **changes)

    assert skill_retirement.kept_reason(facts) == reason, facts


@given(facts=_FACTS)
def test_removal_needs_every_condition(facts: skill_retirement.PackFacts) -> None:
    """A pack is removed only when nothing at all speaks for keeping it."""
    removable = (
        not (facts.managed or facts.symlink or facts.unreadable)
        and facts.tree_id in facts.trees
        and facts.deletable
    )

    assert (skill_retirement.kept_reason(facts) is None) is removable, facts
