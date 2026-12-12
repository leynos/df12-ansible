# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Pure Claude Code subagent domain helpers.

These helpers live outside the
:mod:`...modules.claude_code_subagent` module file so the entry-point
module stays under the repository 400-line cap and so the pure
domain logic (validation, front-matter construction, scope and slug
classification) can be exercised directly from unit tests without an
``AnsibleModule`` instance. Side-effects (logging, ``fail_json``,
file writes) stay in the module file and the orchestrators in
:mod:`...module_utils.subagents`.
"""

from __future__ import annotations

import collections.abc as cabc
import functools
import re
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    frontmatter_common as _frontmatter_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    subagents as _subagent_common,
)

MANAGED_FRONTMATTER_KEYS: tuple[str, ...] = ("name", "description", "model", "tools")

# Claude Code subagent identifiers must match this pattern. Source:
# <https://code.claude.com/docs/en/sub-agents>, which documents the `name`
# field as "Unique identifier using lowercase letters and hyphens." The slug
# is the on-disk file stem and follows the same convention.
_IDENTIFIER_PATTERN = re.compile(r"^[a-z]+(-[a-z]+)*$")
_IDENTIFIER_DESCRIPTION = (
    "lowercase letters and hyphens only (for example 'code-reviewer')"
)
_USER_AGENT_DIR = "~/.claude/agents"
_PROJECT_AGENT_SEGMENTS: tuple[str, str] = (".claude", "agents")

# Claude Code's bindings for the provider-agnostic helpers in
# ``subagents``: the identifier shape applied to ``name`` and ``slug``,
# and the directories that classify a resolved path's scope.
validate_identifiers = functools.partial(
    _subagent_common.validate_identifier_fields,
    pattern=_IDENTIFIER_PATTERN,
    description=_IDENTIFIER_DESCRIPTION,
)
SCOPE_CONFIG = _subagent_common.ScopeConfig(
    user_dir=_USER_AGENT_DIR, project_segments=_PROJECT_AGENT_SEGMENTS
)


def _extract_mcp_server_names(
    extra_frontmatter: object,
) -> tuple[list[str], list[str]]:
    """Extract ordered MCP server names and declaration errors.

    Returns
    -------
    tuple[list[str], list[str]]
        Names in declaration order and validation errors for the declaration.
    """
    if not isinstance(extra_frontmatter, cabc.Mapping):
        return [], []
    if "mcpServers" not in extra_frontmatter:
        return [], []

    servers = extra_frontmatter["mcpServers"]
    if not isinstance(servers, list):
        return [], ["extra_frontmatter.mcpServers must be a list"]

    names: list[str] = []
    errors: list[str] = []
    for index, server in enumerate(servers):
        field = f"extra_frontmatter.mcpServers[{index}]"
        server_names, server_errors = _extract_mcp_server_entry(server, field)
        names.extend(server_names)
        errors.extend(server_errors)

    return names, errors


def _extract_mcp_server_entry(
    server: object, field: str
) -> tuple[list[str], list[str]]:
    """Return names and validation errors for one MCP server entry.

    Returns
    -------
    tuple[list[str], list[str]]
        Server names and validation errors for the entry.
    """
    match server:
        case str() as server_name:
            error = _server_name_error(server_name, field)
            if error is not None:
                return [], [error]
            return [server_name], []
        case cabc.Mapping() as server_mapping:
            if not server_mapping:
                return [], [f"{field} must contain at least one server name"]
            return _extract_mcp_names_from_mapping(server_mapping, field)
        case _:
            return [], [f"{field} must be a string or mapping"]


def _server_name_error(name: str, subject: str) -> str | None:
    """Return a validation error for an empty or padded server name.

    Returns
    -------
    str | None
        The subject-specific error, or ``None`` when the name is valid.
    """
    if not name.strip():
        return f"{subject} must not be empty"
    if name != name.strip():
        return f"{subject} must not have surrounding whitespace"
    return None


def _extract_mcp_names_from_mapping(
    server: cabc.Mapping[object, object], field: str
) -> tuple[list[str], list[str]]:
    """Return ordered server keys and validation errors for an inline mapping.

    Returns
    -------
    tuple[list[str], list[str]]
        Server names and key validation errors.
    """
    names: list[str] = []
    errors: list[str] = []
    for name in server:
        if not isinstance(name, str):
            errors.append(f"{field} keys must be strings")
            continue
        error = _server_name_error(name, f"{field} server names")
        if error is None:
            names.append(name)
        else:
            errors.append(error)
    return names, errors


def validate_subagent_params(params: cabc.Mapping[str, typ.Any]) -> list[str]:
    """Return validation errors for a present-state subagent definition.

    The validator is framework-independent so callers can test domain rules
    without constructing an ``AnsibleModule``.

    Returns
    -------
    list[str]
        Validation messages for the present-state parameters; an empty list indicates
        valid input.
    """
    if params.get("state") != "present":
        return []
    errors: list[str] = []
    if not str(params.get("description") or "").strip():
        errors.append("description is required when state=present")
    errors.extend(validate_identifiers(params))
    errors.extend(_subagent_common.validate_optional_string_fields(params, ("model",)))
    errors.extend(
        _subagent_common.validate_extra_frontmatter_against_managed_keys(
            params.get("extra_frontmatter"), MANAGED_FRONTMATTER_KEYS
        )
    )
    if params.get("tools") is not None:
        _, mcp_server_errors = _extract_mcp_server_names(
            params.get("extra_frontmatter")
        )
        errors.extend(mcp_server_errors)
    return errors


def _with_mcp_grants(
    supplied_tools: cabc.Sequence[str] | None, extra_frontmatter: object
) -> list[str] | None:
    """Append missing MCP server wildcards to supplied Claude tools.

    Returns
    -------
    list[str] or None
        A copied tool list with grants appended, or ``None`` when tools were omitted.
    """
    if supplied_tools is None:
        return None
    tools = list(supplied_tools)
    # validate_subagent_params has already rejected malformed mcpServers.
    server_names, _ = _extract_mcp_server_names(extra_frontmatter)
    for server_name in server_names:
        wildcard = f"mcp__{server_name}__*"
        if wildcard not in tools:
            tools.append(wildcard)
    return tools


def build_frontmatter(
    params: cabc.Mapping[str, typ.Any],
) -> tuple[dict[str, typ.Any], list[str]]:
    """Build Claude Code subagent YAML front matter from module parameters.

    Pure query: returns ``(frontmatter, errors)``. When ``errors`` is
    non-empty the caller (``main``) is responsible for routing the first
    message through ``module.fail_json``; the function itself has no
    side effects so it can be unit-tested without an ``AnsibleModule``.

    Managed keys take precedence over ``extra_frontmatter`` so an operator
    cannot silently replace the canonical ``name``, ``description``,
    ``model``, or ``tools`` values via extras.

    Returns
    -------
    tuple[dict[str, Any], list[str]]
        A tuple containing the ordered front matter mapping and validation messages. An
        empty message list indicates success.
    """
    errors = validate_subagent_params(params)
    if errors:
        return {}, errors
    tools = _with_mcp_grants(params.get("tools"), params.get("extra_frontmatter"))
    managed = {
        "name": params["name"],
        "description": params.get("description"),
        "model": params.get("model"),
        "tools": tools,
    }
    # Validation has accepted None as "absent"; the helper coerces it to
    # an empty mapping. The validator already rejected extras that
    # override managed keys, so a defensive filter here would be redundant.
    return (
        _frontmatter_common.build_managed_frontmatter(
            managed, params.get("extra_frontmatter"), MANAGED_FRONTMATTER_KEYS
        ),
        [],
    )


def resolve_path(params: cabc.Mapping[str, typ.Any]) -> tuple[str | None, str | None]:
    """Resolve the managed Claude Code subagent file path.

    Pure query: returns ``(path, error)``. On success the second tuple
    member is ``None``; on a scope/dir mismatch the first member is
    ``None`` and the second carries the message ``main`` should surface
    via ``module.fail_json``. Keeping the function side-effect-free lets
    callers unit-test the scope/slug path rules without a full
    ``AnsibleModule`` instance.

    Returns
    -------
    tuple[str | None, str | None]
        A tuple containing the resolved path and error message; exactly one value is
        non-None.
    """
    if params.get("path"):
        return params["path"], None
    slug = params.get("slug") or _agent_config_common.slugify(params["name"])
    filename = f"{slug}.md"
    try:
        return _agent_config_common.resolve_scoped_config_path(
            path=None,
            scope=params["scope"],
            project_dir=params.get("project_dir"),
            user_path=str(Path(_USER_AGENT_DIR) / filename),
            project_relative_path=str(Path(*_PROJECT_AGENT_SEGMENTS) / filename),
        ), None
    except ValueError as exc:
        return None, str(exc)
