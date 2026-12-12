"""Check the pure helpers apply each module's declared parameter defaults.

Every helper in the collection is reachable with a plain mapping, because
``main()`` casts ``module.params`` and passes the result on.  ``AnsibleModule``
is no longer the component that fills in the defaults for those calls, so each
helper has to apply the default its own ``argument_spec`` declares.  A helper
that subscripts an optional key instead raises ``KeyError``, which tells a
direct caller nothing about the parameters it is missing.

The cases below cover the three keys the helpers read with a declared default:
``state``, ``scope``, and ``body``.

Run this focused module with ``uv run pytest -q
ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_optional_param_defaults.py``.
"""

from __future__ import annotations

import collections.abc as cabc

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    frontmatter_common,
)
from ansible_collections.df12.agent_configs.plugins.modules import (
    claude_code_command,
    claude_code_skill,
    codex_cli_hook,
    codex_cli_skill,
    cursor_cli_skill,
    factory_droid_droid,
    factory_droid_skill,
)

_DESCRIPTION_REQUIRED_MSG = "description is required when state=present"
_BODY_REQUIRED_MSG = "body must be non-empty when state=present"

# The smallest mapping each module's own contract accepts: ``name`` for the
# skill and command modules, ``command`` for the hook.
_NAME_ONLY: cabc.Mapping[str, object] = {"name": "Review Skill"}

# Builders that read ``state``, with the message each reports once an absent
# state is treated as the declared ``present`` default.
#
# The table is heterogeneous by construction: each module builds front matter
# from its own TypedDict contract, so the builders are erased to their shared
# shape here and each module's precise contract is checked by that module's own
# tests instead.
_STATE_DEFAULT_CASES: dict[str, tuple[cabc.Callable[..., object], str]] = {
    "claude-code-command": (
        frontmatter_common.build_claude_code_frontmatter,
        _DESCRIPTION_REQUIRED_MSG,
    ),
    "claude-code-skill": (
        frontmatter_common.build_claude_code_frontmatter,
        _DESCRIPTION_REQUIRED_MSG,
    ),
    "codex-cli-skill": (codex_cli_skill.build_frontmatter, _DESCRIPTION_REQUIRED_MSG),
    "cursor-cli-skill": (
        cursor_cli_skill.build_frontmatter,
        _DESCRIPTION_REQUIRED_MSG,
    ),
    "factory-droid-droid": (
        factory_droid_droid.build_frontmatter,
        _BODY_REQUIRED_MSG,
    ),
    "factory-droid-skill": (
        factory_droid_skill.build_frontmatter,
        _DESCRIPTION_REQUIRED_MSG,
    ),
}

# Resolvers that read ``scope``, paired with the mapping that reaches each of
# them.  ``claude_code_skill`` and ``factory_droid_droid`` resolve through their
# own directory helpers, so they are erased alongside the rest.
_SCOPE_RESOLVERS: dict[
    str, tuple[cabc.Callable[..., object], cabc.Mapping[str, object]]
] = {
    "claude-code-command": (claude_code_command.resolve_path, _NAME_ONLY),
    "claude-code-skill": (claude_code_skill.resolve_directory, _NAME_ONLY),
    "codex-cli-hook": (
        codex_cli_hook._resolve_hook_paths,
        {"command": "echo review"},
    ),
    "codex-cli-skill": (codex_cli_skill.resolve_directory, _NAME_ONLY),
    "cursor-cli-skill": (cursor_cli_skill.resolve_directory, _NAME_ONLY),
    "factory-droid-droid": (factory_droid_droid.resolve_path, _NAME_ONLY),
    "factory-droid-skill": (factory_droid_skill.resolve_directory, _NAME_ONLY),
}


@pytest.mark.parametrize("module_name", sorted(_STATE_DEFAULT_CASES))
def test_build_frontmatter_applies_state_default(module_name: str) -> None:
    """Read an absent ``state`` as the declared ``present`` default.

    Parameters
    ----------
    module_name : str
        Key of the module under test.

    Notes
    -----
    A mapping that names only the resource is validated as a present-state
    definition, so the builder reports the module's own ``ValueError`` rather
    than a ``KeyError``.  The Factory Droid row covers its other defaulted key
    at the same time: the absent ``body`` that a present-state run requires is
    read as the declared empty string and reported as an empty body.
    """
    builder, message = _STATE_DEFAULT_CASES[module_name]

    with pytest.raises(ValueError, match=f"^{message}$"):
        builder(_NAME_ONLY)


@pytest.mark.parametrize("module_name", sorted(_SCOPE_RESOLVERS))
def test_resolve_path_applies_user_scope_default(module_name: str) -> None:
    """Read an absent ``scope`` as the declared ``user`` default.

    Parameters
    ----------
    module_name : str
        Key of the module under test.

    Notes
    -----
    A mapping that omits ``scope`` resolves to the same path, or pair of paths,
    as the same mapping naming ``scope="user"``.  Resolution for the other
    scopes, and the rejection of a project scope without its directory, are
    covered by each module's own tests; this case pins only the equivalence
    between an absent scope and the declared default.
    """
    resolve, params = _SCOPE_RESOLVERS[module_name]

    assert resolve(params) == resolve({**params, "scope": "user"}), (
        f"{module_name} should resolve an absent scope as user"
    )
