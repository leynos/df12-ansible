"""Direct unit tests for the spec-driven skill builders.

Goose and DeepSeek-TUI are the two CLIs whose schema, front matter and run
sequence are derived from a :class:`SkillModuleSpec`, so these tests exercise
the pure builders directly rather than through an ``AnsibleModule``. The same
shared ``build_skill_frontmatter`` rules are exercised through the
module-level suites for the other skill CLIs; what is particular here is that
the spec supplies the fields.
"""

import collections.abc as cabc
import typing as typ

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils.skill_specs import (
    SkillModuleSpec,
    build_skill_frontmatter,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    deepseek_tui_skill,
    goose_skill,
)

SKILL_SPECS = (
    pytest.param(deepseek_tui_skill.SKILL, id="deepseek_tui"),
    pytest.param(goose_skill.SKILL, id="goose"),
)


def _frontmatter(
    spec: SkillModuleSpec, params: cabc.Mapping[str, typ.Any]
) -> dict[str, typ.Any]:
    """Build one CLI's front matter from a parameter mapping."""
    return build_skill_frontmatter(
        params,
        managed_fields=spec.managed_fields,
        protected_keys=spec.protected_keys,
    )


@pytest.mark.parametrize("spec", SKILL_SPECS)
def test_build_skill_frontmatter_raises_without_description(
    spec: SkillModuleSpec,
) -> None:
    """A present skill must name a description."""
    with pytest.raises(ValueError, match="description is required when state=present"):
        _frontmatter(spec, {"state": "present", "name": "demo"})


@pytest.mark.parametrize("spec", SKILL_SPECS)
def test_build_skill_frontmatter_orders_managed_keys_first(
    spec: SkillModuleSpec,
) -> None:
    """Managed keys render in declaration order ahead of operator metadata."""
    params: dict[str, typ.Any] = {
        "state": "present",
        "name": "demo",
        "description": "A demo skill",
        "metadata": {"zeta": 1},
    }
    for parameter in spec.managed_fields.values():
        params.setdefault(parameter, "value")

    frontmatter = _frontmatter(spec, params)

    assert list(frontmatter) == [
        *spec.managed_fields,
        "zeta",
    ], "managed keys should render first, in declaration order"


@pytest.mark.parametrize("spec", SKILL_SPECS)
def test_build_skill_frontmatter_protects_managed_keys_from_metadata(
    spec: SkillModuleSpec,
) -> None:
    """Operator metadata cannot replace any key the CLI reserves.

    Every reserved key is challenged, so an implementation that protects only
    some of them fails the test rather than passing on a single guarded key.
    """
    managed = {"name": "demo", "description": "A demo skill"}
    metadata: dict[str, typ.Any] = {
        key: f"hijacked-{key}" for key in spec.protected_keys
    }
    metadata["extra"] = 1

    frontmatter = _frontmatter(
        spec,
        {
            "state": "present",
            "name": managed["name"],
            "description": managed["description"],
            "metadata": metadata,
        },
    )

    for key in spec.protected_keys:
        assert frontmatter[key] == managed[key], (
            f"the CLI's reserved {key} must survive operator metadata"
        )
    assert frontmatter["extra"] == 1, "unreserved metadata keys should still apply"
