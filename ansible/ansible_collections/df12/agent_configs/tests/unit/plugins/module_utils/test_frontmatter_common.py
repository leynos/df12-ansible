"""Unit tests for the shared frontmatter_common helper.

These tests exercise the merge-and-order helper directly so callers can
rely on its precedence rule (extras win on conflict) and key-order
guarantee without standing up an ``AnsibleModule`` or a provider module.
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    frontmatter_common as common,
)

_KEY_ORDER = ("name", "description", "allowed-tools", "disable-model-invocation")


def test_build_managed_frontmatter_orders_managed_keys_first() -> None:
    """Managed keys render in the supplied order, before extras."""
    result = common.build_managed_frontmatter(
        managed={
            "description": "x",
            "name": "demo",
            "allowed-tools": ["Bash"],
            "disable-model-invocation": False,
        },
        extras={"color": "blue"},
        managed_key_order=_KEY_ORDER,
    )
    rendered_keys = list(result.keys())
    managed_positions = [rendered_keys.index(key) for key in _KEY_ORDER]
    assert managed_positions == sorted(managed_positions), (
        "managed keys must render in declared order before extras"
    )
    assert rendered_keys.index("color") > rendered_keys.index(_KEY_ORDER[-1]), (
        "expected rendered_keys.index('color') greater than rendered_keys.index(_KEY_ORDER[-1])"
    )


def test_build_managed_frontmatter_accepts_none_extras() -> None:
    """``None`` extras is accepted and treated as an empty mapping."""
    result = common.build_managed_frontmatter(
        managed={"name": "demo"},
        extras=None,
        managed_key_order=("name",),
    )
    assert result == {"name": "demo"}, "expected result to match expected output"


def test_build_managed_frontmatter_lets_extras_override_managed_on_conflict() -> None:
    """The helper's precedence rule is "extras win" on conflict.

    Callers that need to protect managed keys must reject overlapping
    extras in their own validation pass. The helper is documented as
    delegating that responsibility to the caller.
    """
    result = common.build_managed_frontmatter(
        managed={"name": "managed"},
        extras={"name": "extras"},
        managed_key_order=("name",),
    )
    assert result["name"] == "extras", "expected result['name'] to equal 'extras'"


def test_build_managed_frontmatter_preserves_non_overlapping_extras() -> None:
    """Non-managed extras land in the rendered mapping intact."""
    result = common.build_managed_frontmatter(
        managed={"name": "demo"},
        extras={"color": "blue", "shape": "ellipse"},
        managed_key_order=("name",),
    )
    assert result["color"] == "blue", "expected result['color'] to equal 'blue'"
    assert result["shape"] == "ellipse", "expected result['shape'] to equal 'ellipse'"


_DESCRIPTION_CASES = [
    ({"state": "present", "description": "Review the tree"}, False),
    ({"state": "present", "description": "  Review the tree  "}, False),
    ({"state": "present"}, True),
    ({"state": "present", "description": ""}, True),
    ({"state": "present", "description": "   \n"}, True),
    ({"state": "present", "description": None}, True),
    ({"state": "present", "description": 123}, True),
    ({"state": "present", "description": ["Review"]}, True),
    ({"state": "absent"}, False),
    ({"state": "absent", "description": "   \n"}, False),
    ({"description": "Review the tree"}, False),
    ({}, True),
]


@pytest.mark.parametrize(("params", "expected"), _DESCRIPTION_CASES)
def test_needs_description_reports_only_a_present_definition_without_text(
    params: dict[str, object],
    expected: bool,
) -> None:
    """Judge the description on its text, and only while the state is present.

    Parameters
    ----------
    params : dict[str, object]
        Parameter mapping under test.
    expected : bool
        Whether that mapping needs a description.

    Notes
    -----
    A present-state definition needs a description that holds text, and
    padding alone does not count. A description that is not a string holds
    no text either, which the two non-string rows pin. The table carries
    both controls that stop the predicate from being a constant: a
    definition with text does not need one, and neither does a removal. The
    state falls back to ``present`` when the parameter is absent, which the
    final row pins.
    """
    assert common.needs_description(params) is expected, (
        f"{params} should {'need' if expected else 'not need'} a description"
    )


_DECLARED_DEFINITION = common.FrontmatterDefinition(
    managed_fields={"name": "name", "description": "description"},
    protected_keys=("name",),
)


def test_build_declared_frontmatter_returns_the_ordered_mapping() -> None:
    """Render managed keys first, then the operator's unprotected extras."""
    result = common.build_declared_frontmatter(
        {
            "name": "demo",
            "description": "A demonstration skill.",
            "state": "present",
            "metadata": {"owner": "team", "name": "ignored"},
        },
        _DECLARED_DEFINITION,
    )

    assert list(result) == ["name", "description", "owner"], (
        "managed keys must render in declared order before unprotected extras"
    )
    assert result["name"] == "demo", "the protected key keeps its managed value"


def test_build_declared_frontmatter_raises_without_a_description() -> None:
    """Refuse a present definition that carries no usable description.

    Notes
    -----
    This is the rule the helper used to report itself through ``fail_json``.
    It now raises, so the assertion needs no ``AnsibleModule``: the failure is
    a plain ``ValueError`` whose message the module boundary forwards verbatim.
    """
    with pytest.raises(ValueError, match="description is required"):
        common.build_declared_frontmatter(
            {"name": "demo", "state": "present"},
            _DECLARED_DEFINITION,
        )


def test_build_declared_frontmatter_accepts_a_removal_without_description() -> None:
    """Build front matter for an absent resource with no description.

    Notes
    -----
    The negative control for the rule above: without it, a helper that always
    raised would pass the previous test just as well. The unset description is
    omitted rather than rendered as an empty value, because
    :func:`normalize_mapping_order` drops ``None``.
    """
    result = common.build_declared_frontmatter(
        {"name": "demo", "state": "absent", "metadata": {}},
        _DECLARED_DEFINITION,
    )

    assert result == {"name": "demo"}, (
        "an absent definition renders its managed keys without requiring text"
    )
