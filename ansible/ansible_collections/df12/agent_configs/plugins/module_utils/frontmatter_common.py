# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Shared helpers for Claude Code-style Markdown front matter.

``claude_code_command``, ``claude_code_skill``, and the dasher Claude
resource modules render YAML front matter from the same shape: a fixed
sequence of managed keys (``name``, ``description``, ``allowed-tools``,
``disable-model-invocation``) merged with an operator-supplied extras
mapping, then normalised so the managed keys precede the extras in the
rendered output. Extracting that pattern into a single helper means the
key list and the precedence rule live in exactly one place, so a change
to the managed schema does not require updating each provider module.

The same providers agree on one validation rule as well: a definition
whose state is ``present`` must carry a description holding some text.
That predicate lives beside the builder so the rule is stated once.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


_CLAUDE_CODE_MANAGED_KEYS: tuple[str, ...] = (
    "name",
    "description",
    "allowed-tools",
    "disable-model-invocation",
)


@dataclasses.dataclass(frozen=True, slots=True)
class FrontmatterDefinition:
    """One resource module's managed front-matter keys.

    A module declares which front-matter keys it owns by mapping each key to
    the module parameter holding its value, in the order the keys should
    render, and which of those keys the operator's ``metadata`` may not
    replace. The three travel together through the collection's shared
    builders, so naming them once keeps a call site from transposing the
    ordered mapping and the protection set, which are both sequences of key
    names.

    Attributes
    ----------
    managed_fields : Mapping[str, str]
        Front-matter key to module parameter name, in render order.
    protected_keys : Sequence[str]
        Managed keys the operator's ``metadata`` must not replace.
    """

    managed_fields: cabc.Mapping[str, str]
    protected_keys: cabc.Sequence[str] = ()


def build_managed_frontmatter(
    managed: cabc.Mapping[str, typ.Any],
    extras: cabc.Mapping[str, typ.Any] | None,
    managed_key_order: cabc.Sequence[str],
) -> dict[str, typ.Any]:
    """Merge managed front matter values with operator-supplied extras.

    Managed keys always appear first in the rendered mapping, in the
    order given by ``managed_key_order``; non-managed extras land after
    them. On a key conflict the ``extras`` value wins (``merge_dicts``
    treats its second argument as the override), so callers that need to
    protect managed keys must reject overlapping extras during their own
    validation pass. ``extras`` of ``None`` is treated as "operator did
    not supply any extras" and accepted without complaint.

    Returns
    -------
    dict[str, Any]
        The merged front matter mapping with managed keys in the requested
        order.
    """
    return _agent_config_common.normalize_mapping_order(
        _agent_config_common.merge_dicts(managed, extras or {}),
        list(managed_key_order),
    )


def build_declared_frontmatter(
    params: cabc.Mapping[str, typ.Any],
    definition: FrontmatterDefinition,
) -> dict[str, typ.Any]:
    """Build one module's front matter from its declared managed fields.

    Every Markdown CLI answers the same question before rendering: a
    description is required while the resource exists, and the managed
    mapping is merged with the operator's ``metadata`` so the managed keys
    render first. Both were written out per module; the module now declares
    only its own schema.

    The builder is a pure function of the parameters: it raises
    :class:`ValueError` for a missing description so a unit test can exercise
    the rule without an ``AnsibleModule``. Each module's ``main`` converts
    that exception into ``module.fail_json``.

    Parameters
    ----------
    params : Mapping[str, Any]
        Plain module parameters supplying the description and the metadata.
    definition : FrontmatterDefinition
        The CLI's managed front-matter keys and the keys its operator
        ``metadata`` must not replace.

    Returns
    -------
    dict[str, Any]
        The ordered front-matter mapping for the resource.

    Raises
    ------
    ValueError
        If the resource is present and supplies no usable description. The
        rule is the same one :func:`validate_claude_code_frontmatter_params`
        states, so it is delegated there rather than restated; ``main()``
        translates the exception into a failed module result.
    """  # ruff: ignore[docstring-extraneous-exception] - validate_claude_code_frontmatter_params raises it.
    validate_claude_code_frontmatter_params(params)
    managed = {
        key: params.get(parameter)
        for key, parameter in definition.managed_fields.items()
    }
    metadata = params.get("metadata") or {}
    extras = {
        key: value
        for key, value in metadata.items()
        if key not in definition.protected_keys
    }
    return build_managed_frontmatter(managed, extras, list(definition.managed_fields))


def needs_description(params: cabc.Mapping[str, object]) -> bool:
    """Return whether a present-state definition supplies no description.

    Parameters
    ----------
    params : Mapping[str, object]
        Module parameters for a command or skill definition.

    Returns
    -------
    bool
        ``True`` when the state is ``present`` and the description is
        missing, blank, or not a string.

    Notes
    -----
    The state defaults to ``present`` when the parameter is absent, so a
    definition that names neither the state nor a description needs one.
    The description is judged on its stripped value, so text of spaces
    alone carries nothing the front matter would render.  A value that is
    not a string carries no text either, so it needs one as well; reading
    the parameter as ``object`` is what makes that case a result rather
    than an ``AttributeError``.
    """
    if params.get("state", "present") != "present":
        return False
    description = params.get("description")
    if not isinstance(description, str):
        return True
    return not description.strip()


def validate_claude_code_frontmatter_params(
    params: cabc.Mapping[str, typ.Any],
) -> None:
    """Require a useful description for a present Claude Code resource.

    Parameters
    ----------
    params : Mapping[str, Any]
        Plain command or skill parameters.

    Raises
    ------
    ValueError
        If a present resource has no non-blank description.
    """
    if needs_description(params):
        msg = "description is required when state=present"
        raise ValueError(msg)


def build_claude_code_frontmatter(
    params: cabc.Mapping[str, typ.Any],
) -> _agent_config_common.ConfigurationMapping:
    """Build shared Claude Code command or skill front matter.

    Parameters
    ----------
    params : Mapping[str, Any]
        Plain command or skill parameters, including optional metadata.

    Returns
    -------
    ConfigurationMapping
        Managed keys followed by operator metadata.

    Notes
    -----
    Validation runs before building; invalid present parameters are rejected
    with ``ValueError`` by the validator.
    """
    validate_claude_code_frontmatter_params(params)
    managed = {
        "name": params["name"],
        "description": params.get("description"),
        "allowed-tools": params.get("allowed_tools"),
        "disable-model-invocation": params.get("disable_model_invocation"),
    }
    return build_managed_frontmatter(
        managed, params.get("metadata"), _CLAUDE_CODE_MANAGED_KEYS
    )
