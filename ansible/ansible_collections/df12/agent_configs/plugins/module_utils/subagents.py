# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Shared scaffolding for subagent management modules.

Both
:mod:`ansible_collections.df12.agent_configs.plugins.modules.claude_code_subagent`
and :mod:`ansible_collections.df12.agent_configs.plugins.modules.codex_cli_subagent`
manage on-disk subagent definitions in either a user or project scope. They
share the same provisioning shape: validate identifiers, resolve a target
path, log the planned operation, then write or remove the resource. This
module factors that shape into reusable, framework-light helpers so each
provider module can stay focused on its own file format, validation rules,
and front-matter or registry semantics.

The helpers fall into two groups:

* Pure validators and resolvers (``validate_optional_string_fields``,
  ``validate_extra_frontmatter_against_managed_keys``,
  ``validate_identifier_fields``, ``resolved_scope``, ``resolved_slug``) that
  are callable without an ``AnsibleModule`` instance and can therefore be
  exercised directly by unit tests.
* Thin orchestrators (``run_identifier_validation``, ``run_path_resolution``,
  ``run_markdown_file_operation``) that interact with the live module to log
  the operation and surface a single first error via ``fail_json``.
"""

from __future__ import annotations

import collections.abc as cabc
import dataclasses
import typing as typ
from pathlib import Path

from . import agent_config_common as _agent_config_common

if typ.TYPE_CHECKING:
    import re

    from ansible.module_utils.basic import AnsibleModule


@dataclasses.dataclass(frozen=True, slots=True)
class SubagentOperationContext:
    """Identity and scope of the subagent operation in progress.

    ``module_name`` is the log scope passed to
    :func:`agent_config_common.log_operation` so structured logs identify
    which provider module emitted the event. The ``path`` field defaults to
    an empty string so callers can build a base context before path
    resolution and replace it with ``dataclasses.replace`` once the
    on-disk location is known.
    """

    module_name: str
    name: str
    state: str
    scope: str
    path: str = ""


def validate_optional_string_fields(
    params: cabc.Mapping[str, typ.Any],
    fields: cabc.Sequence[str],
) -> list[str]:
    """Reject whitespace-only values for managed optional string parameters.

    An operator who supplies ``model: " "`` almost certainly meant to omit
    the value; silently coercing the blank string to a meaningful default
    would mask the typo. The helper preserves the distinction between
    "absent" (``None``) and "explicitly empty" by only flagging string
    values whose ``str.strip`` result is empty.

    Returns
    -------
    list[str]
        Validation messages for supplied optional string fields.
    """
    return [
        f"{field} must not be empty when provided"
        for field in fields
        if isinstance(value := params.get(field), str) and not value.strip()
    ]


def validate_extra_frontmatter_against_managed_keys(
    extra: object,
    managed_keys: cabc.Sequence[str],
) -> list[str]:
    """Reject ``extra_frontmatter`` that overrides managed keys.

    ``None`` is treated as "operator did not supply the key" and accepted,
    distinct from a falsey non-mapping value such as ``[]`` or ``0`` which
    is reported as a type error. Returning the overlap sorted keeps the
    rendered error message stable for snapshot and string-equality tests.

    Returns
    -------
    list[str]
        Validation messages for extra keys that are invalid or override
        managed fields.
    """
    if extra is None:
        return []
    if not isinstance(extra, cabc.Mapping):
        return ["extra_frontmatter must be a mapping"]
    managed_overlap = sorted(key for key in managed_keys if key in extra)
    if managed_overlap:
        joined = ", ".join(managed_overlap)
        return [f"extra_frontmatter must not override managed keys: {joined}"]
    return []


def validate_identifier_fields(
    params: cabc.Mapping[str, typ.Any],
    pattern: re.Pattern[str],
    description: str,
    fields: cabc.Sequence[str] = ("name", "slug"),
) -> list[str]:
    """Reject identifier fields that breach a provider's identifier shape.

    ``pattern`` is the compiled provider-specific regular expression (for
    example Claude Code's lowercase-and-hyphen rule) and ``description`` is
    the human-readable phrase used in the error message. Identifier checks
    apply in both ``present`` and ``absent`` states so an invalid name is
    rejected before any file-system interaction.

    Returns
    -------
    list[str]
        Validation messages for identifiers that do not match the supplied
        pattern.
    """
    errors: list[str] = []
    for field in fields:
        value = params.get(field)
        if value is None:
            continue
        if not isinstance(value, str) or not pattern.fullmatch(value):
            errors.append(f"{field} must use {description}, got {value!r}")
    return errors


def run_identifier_validation(
    module: AnsibleModule,
    ctx: SubagentOperationContext,
    validator: cabc.Callable[[cabc.Mapping[str, typ.Any]], list[str]],
) -> None:
    """Log the operation start and fail the module on identifier errors.

    ``validator`` is a pure function that takes ``module.params`` and
    returns a list of error messages; only the first error is surfaced via
    ``module.fail_json`` so the operator sees a single deterministic
    failure cause.
    """
    _agent_config_common.log_operation(
        module,
        ctx.module_name,
        action="validate_identifiers",
        name=ctx.name,
        state=ctx.state,
        scope=ctx.scope,
    )
    errors = validator(module.params)
    if errors:
        _agent_config_common.log_operation(
            module,
            ctx.module_name,
            action="validate_identifiers_failed",
            name=ctx.name,
            state=ctx.state,
            scope=ctx.scope,
            error=errors[0],
        )
        module.fail_json(msg=errors[0])


def run_path_resolution(
    module: AnsibleModule,
    ctx: SubagentOperationContext,
    resolver: cabc.Callable[
        [cabc.Mapping[str, typ.Any]], tuple[str | None, str | None]
    ],
) -> str:
    """Resolve the managed file path or fail the module on a scope error.

    ``resolver`` is a pure ``(path, error)`` query so unit tests can
    exercise the scope rules without an ``AnsibleModule`` instance. A
    non-``None`` error is logged with the ``resolve_path_failed`` event
    before the failure so the operator's log stream records the cause.

    Returns
    -------
    str
        The resolved configuration path after scope validation.
    """
    path, path_error = resolver(module.params)
    if path_error is not None:
        _agent_config_common.log_operation(
            module,
            ctx.module_name,
            action="resolve_path_failed",
            name=ctx.name,
            state=ctx.state,
            scope=ctx.scope,
            error=path_error,
        )
        return module.fail_json(msg=path_error)
    if path is None:
        return module.fail_json(msg="resolver returned no path")
    _agent_config_common.log_operation(
        module,
        ctx.module_name,
        action="resolved_path",
        name=ctx.name,
        state=ctx.state,
        scope=ctx.scope,
        path=path,
    )
    return path


def run_present_frontmatter_build(
    module: AnsibleModule,
    ctx: SubagentOperationContext,
    builder: cabc.Callable[
        [cabc.Mapping[str, typ.Any]], tuple[dict[str, typ.Any], list[str]]
    ],
) -> dict[str, typ.Any]:
    """Build front matter for ``state=present`` and log either outcome.

    ``builder`` is a pure ``(frontmatter, errors)`` query so unit tests can
    exercise the builder without an ``AnsibleModule``. Validation failures
    are logged with ``validate_definition_failed`` before the module exits
    via ``fail_json``; successful builds emit ``built_frontmatter`` with
    the sorted key list so log readers can spot accidental key drift.

    Returns
    -------
    dict[str, Any]
        The validated front matter mapping for the present state.
    """
    frontmatter, errors = builder(module.params)
    if errors:
        _agent_config_common.log_operation(
            module,
            ctx.module_name,
            action="validate_definition_failed",
            name=ctx.name,
            state=ctx.state,
            path=ctx.path,
            error=errors[0],
        )
        return module.fail_json(msg=errors[0])
    _agent_config_common.log_operation(
        module,
        ctx.module_name,
        action="built_frontmatter",
        name=ctx.name,
        scope=ctx.scope,
        path=ctx.path,
        frontmatter_keys=sorted(frontmatter.keys()),
    )
    return frontmatter


def run_markdown_file_operation(
    module: AnsibleModule,
    ctx: SubagentOperationContext,
    frontmatter: dict[str, typ.Any],
    body: str,
) -> bool:
    """Execute the Markdown file write or remove and log the outcome.

    Wraps :func:`agent_config_common.manage_markdown_file` so the
    structured log entry tags ``present`` writes as ``manage_file`` and
    ``absent`` removals as ``remove_file``. Returns the change flag the
    provider module passes through to ``module.exit_json``.

    Returns
    -------
    bool
        Whether the Markdown file was created, changed, or removed.
    """
    changed = _agent_config_common.manage_markdown_file(
        module=module,
        path=ctx.path,
        frontmatter=frontmatter,
        body=body,
        state=ctx.state,
    )
    _agent_config_common.log_operation(
        module,
        ctx.module_name,
        action="manage_file" if ctx.state == "present" else "remove_file",
        name=ctx.name,
        scope=ctx.scope,
        path=ctx.path,
        changed=changed,
        check_mode=module.check_mode,
    )
    return changed


@dataclasses.dataclass(frozen=True, slots=True)
class ScopeConfig:
    """Provider-specific scope-classification configuration for resolved_scope."""

    user_dir: str
    project_segments: tuple[str, str]


def resolved_scope(
    path: str,
    explicit_path: str | None,
    input_scope: str,
    scope_config: ScopeConfig,
) -> str:
    """Return the scope that best describes the resolved subagent path.

    When the operator did not supply an explicit ``path`` the resolved
    path always comes from ``input_scope`` and is echoed unchanged. With
    an explicit path the helper classifies the resolution: user scope when
    the path sits inside ``scope_config.user_dir`` (typically
    ``~/.claude/agents``); project scope when an absolute path traverses
    ``scope_config.project_segments`` (such as ``(".claude", "agents")``)
    outwith the user home; the operator-supplied ``input_scope``
    otherwise. ``scope_config.project_segments`` is a two-tuple because
    every provider's project marker is the ``.<vendor>/<resource>`` pair.

    Returns
    -------
    str
        The scope inferred from the resolved path or supplied by the caller.
    """
    if not explicit_path:
        return input_scope
    target = Path(path)
    home_dir = Path(scope_config.user_dir).expanduser()
    if (expanded := target.expanduser()) == home_dir or home_dir in expanded.parents:
        return "user"
    if target.is_absolute():
        parts = target.parts
        for index in range(len(parts) - 1):
            if (
                parts[index] == scope_config.project_segments[0]
                and parts[index + 1] == scope_config.project_segments[1]
            ):
                return "project"
    return input_scope


def resolved_slug(
    path: str,
    slug: str | None,
    name: str,
    slugify: cabc.Callable[[str], str],
) -> str:
    """Return the slug that names the managed file on disk.

    The on-disk file stem is the source of truth: if the operator supplies
    an explicit ``path`` whose stem differs from ``slugify(name)`` the
    returned slug matches the actual filename rather than the derived one.
    Falls back to ``slug`` and then to ``slugify(name)`` only when the
    path cannot supply a stem (an empty string).

    Returns
    -------
    str
        The file slug inferred from the explicit path or derived from the
        name.
    """
    stem = Path(path).stem
    if stem:
        return stem
    return slug or slugify(name)
