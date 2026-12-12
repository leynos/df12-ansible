"""Resolve explicit and scoped paths for configuration resources.

Alongside the common path resolvers, :class:`ScopedConfigLocations` records a
fixed-name resource's user, project, and optional local addresses together
with its failure-reporting context. Config hooks and MCP definitions use that
declaration instead of repeating per-resource path wrappers.
"""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path


def expand_path(path: str) -> str:
    """Return an absolute path with a leading user home marker expanded.

    Returns
    -------
    str
        The absolute, lexically normalized path with its leading home marker expanded.
    """
    requested = Path(path)
    try:
        expanded = requested.expanduser()
    except RuntimeError:
        # os.path.expanduser historically keeps unknown account markers literal.
        expanded = requested
    absolute = expanded.absolute()
    parts = [absolute.anchor]
    for part in absolute.parts[1:]:
        if part == "..":
            if len(parts) > 1:
                parts.pop()
        else:
            parts.append(part)
    return str(Path(*parts))


if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule


class ResolveScopedConfigPathOptions(typ.TypedDict):
    """Related options for resolve scoped config path.

    Attributes
    ----------
    project_relative_path : str
        Relative project-scope path; required by the resolver.
    local_relative_path : str or None
        Relative local-scope path; optional and required only when local scope is
        selected.
    """

    project_relative_path: str
    local_relative_path: typ.NotRequired[str | None]


class ScopedConfigSelectionOptions(ResolveScopedConfigPathOptions):
    """Combine the resource selection with its existing mutation options.

    Attributes
    ----------
    user_path : str
        Selected resource content or identity, alongside the inherited options.
    """

    user_path: str


def resolve_scoped_config_path(
    path: str | None,
    scope: str,
    project_dir: str | None,
    **options: typ.Unpack[ScopedConfigSelectionOptions],
) -> str:
    """Resolve user, project, or local configuration paths.

    Parameters
    ----------
    path : str or None
        Explicit path; it takes precedence over scope-derived paths.
    scope : str
        Selects user, project, or local resolution.
    project_dir : str or None
        Project root required for project and local scopes.
    user_path : str
        Path used for user scope.
    project_relative_path : str
        Required options value appended to the project root for project scope.
    local_relative_path : str or None
        Optional options value appended to the project root for local scope; local
        scope is unsupported when omitted.

    Returns
    -------
    str
        The expanded path selected by the explicit path or requested scope.

    Raises
    ------
    ValueError
        If a non-user scope lacks project_dir, local scope lacks local_relative_path,
        or the scope is unsupported.
    """
    user_path = options["user_path"]
    if path:
        return expand_path(path)
    if scope == "user":
        return expand_path(user_path)
    if not project_dir:
        message = "project_dir is required when scope is not 'user'"
        raise ValueError(message)
    project_dir = expand_path(project_dir)
    if scope == "project":
        return str(Path(project_dir) / options["project_relative_path"])
    if scope == "local":
        if options.get("local_relative_path") is None:
            message = "This resource type does not support local scope"
            raise ValueError(message)
        return str(Path(project_dir) / (options.get("local_relative_path") or ""))
    msg = f"Unsupported scope: {scope}"
    raise ValueError(msg)


@dataclasses.dataclass(frozen=True, slots=True)
class ScopedConfigLocations:
    """Everything one non-slug resource declares about where it lives.

    A configuration file addressed by a fixed name rather than by a slug --
    ``~/.config/goose/config.yaml``, ``~/.deepseek/mcp.json`` -- still needs the
    user path and the project-relative path to be resolved at the caller's
    scope, and when resolution fails the operator has to be told which resource
    and which parameters produced the error. Ten modules declare those four
    facts and nothing else, so they travel together as one value rather than as
    a wrapper function per module whose body restates them.

    Attributes
    ----------
    user_path : str
        Absolute path used for ``user`` scope.
    project_relative_path : str
        Path appended to the project root for ``project`` scope.
    subject : str
        Resource being addressed, such as ``goose config path``; echoed in the
        failure message.
    addressed_by : Sequence[str]
        Parameter names echoed in the failure message, in order.
    local_relative_path : str or None
        Path appended to the project root for ``local`` scope, for the
        resources that have a third scope. ``None`` -- the default, and what
        every resource without a local file declares -- leaves local scope
        unsupported, so asking for it is reported as such rather than
        silently writing somewhere else.
    """

    user_path: str
    project_relative_path: str
    subject: str
    addressed_by: cabc.Sequence[str] = ()
    local_relative_path: str | None = None


def resolve_scoped_config_or_fail(
    module: AnsibleModule,
    *,
    locations: ScopedConfigLocations,
) -> str:
    """Resolve a fixed-name scoped path, failing the module with its address.

    Parameters
    ----------
    module : AnsibleModule
        Module whose ``params`` supply the addressing and that reports failure.
    locations : ScopedConfigLocations
        The resource's paths and the wording its failure is reported with.

    Returns
    -------
    str
        The explicit or scope-derived resource path.
    """
    return resolve_or_fail(
        module,
        lambda: resolve_scoped_config_path(
            path=module.params.get("path"),
            scope=str(module.params["scope"]),
            project_dir=module.params.get("project_dir"),
            user_path=locations.user_path,
            project_relative_path=locations.project_relative_path,
            local_relative_path=locations.local_relative_path,
        ),
        subject=locations.subject,
        addressed_by=locations.addressed_by,
    )


def resolve_relative_config_file(subagent_path: str, config_path: str) -> str:
    """Resolve a subagent file path relative to its Codex config directory.

    Returns an absolute path when the subagent file is outside the config
    directory. Raises no exception for paths on different drives or roots.

    Parameters
    ----------
    subagent_path : str
        Path to the subagent definition.
    config_path : str
        Codex configuration file whose parent is the relative-path base.

    Returns
    -------
    str
        A path relative to the config file directory when possible, otherwise the
        expanded absolute subagent path.
    """
    subagent = Path(expand_path(subagent_path))
    config_dir = Path(expand_path(config_path)).parent
    try:
        return str(subagent.relative_to(config_dir))
    except ValueError:
        return str(subagent)


@dataclasses.dataclass(frozen=True, slots=True)
class SlugScopedLocations:
    """The base directories one slug-addressed resource lives under.

    A skill, command or subagent file is addressed by its ``name`` (or an
    explicit ``slug``) under a per-CLI directory, resolved at the caller's
    scope. Only the two base directories and the file suffix differ between
    CLIs, so they travel together as one value rather than as three positional
    strings whose order each call site has to remember.

    Attributes
    ----------
    user_base : str
        Base directory for ``user`` scope, such as ``~/.claude/skills``.
    project_base : str
        Base directory for ``project`` scope, relative to the project root.
    slug_suffix : str
        Fixed suffix appended to the slug, such as ``".md"`` for a command
        file. Empty for a resource addressed by its directory.
    """

    user_base: str
    project_base: str
    slug_suffix: str = ""


def resolve_or_fail(
    module: AnsibleModule,
    resolver: cabc.Callable[[], str],
    *,
    subject: str,
    addressed_by: cabc.Sequence[str],
) -> str:
    """Resolve a path, failing the module with the resource and scope it named.

    The resolvers raise rather than ending the module themselves, so the scope
    rule stays a pure query a unit test can exercise without a module. Every
    module that calls one then repeats the same report: the resolver's own
    message says which rule was broken, and the module adds the addressing
    details, because a play can manage several resources and the failure has to
    identify which one. Twelve modules wrote that report out, so a fix to its
    shape had to be made twelve times.

    ``subject`` is the caller's noun phrase and ``addressed_by`` the parameter
    names that locate the resource, so the wording stays each module's own
    rather than collapsing into one generic message.

    Parameters
    ----------
    module : AnsibleModule
        Module providing the failure boundary.
    resolver : Callable[[], str]
        The resolution to attempt, raising ``ValueError`` when it fails.
    subject : str
        Resource being addressed, such as ``goose plugin directory``.
    addressed_by : Sequence[str]
        Parameter names to report, in order, such as ``("event", "name",
        "scope")``.

    Returns
    -------
    str
        Whatever ``resolver`` returned.
    """
    try:
        return resolver()
    except (TypeError, ValueError) as exc:
        addressed = " ".join(
            f"{param}={module.params.get(param)!r}" for param in addressed_by
        )
        return module.fail_json(msg=f"failed to resolve {subject} {addressed}: {exc}")


def resolve_slug_scoped_path(
    params: cabc.Mapping[str, typ.Any],
    *,
    locations: SlugScopedLocations,
    slugify: cabc.Callable[[str], str],
) -> str:
    """Resolve a slug-addressed resource path from module parameters.

    Every skill, command and subagent module opens with the same rule: an
    explicit ``path`` wins; otherwise the file is the resource's base
    directory joined with the slug derived from ``name``, resolved at the
    requested scope. That rule was written out in six modules and in two
    module utilities, so the slug derivation and the explicit-path
    short-circuit were maintained by hand and drifted in their wording.

    Parameters
    ----------
    params : Mapping[str, Any]
        Module parameters supplying ``path``, ``slug``, ``name``, ``scope``
        and ``project_dir``.
    locations : SlugScopedLocations
        The CLI's two base directories and any fixed suffix.
    slugify : Callable[[str], str]
        The collection's slug derivation, injected so this module does not
        depend on the markdown renderer that happens to own it.

    Returns
    -------
    str
        The explicit or scope-derived resource path.

    Raises
    ------
    ValueError
        If a non-user scope lacks ``project_dir`` or names an unsupported
        scope; the caller reports it through ``fail_json``.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by resolve_scoped_config_path.
    explicit = params.get("path")
    if explicit:
        return str(explicit)
    slug = params.get("slug") or slugify(str(params["name"]))
    name = f"{slug}{locations.slug_suffix}"
    return resolve_scoped_config_path(
        path=None,
        scope=str(params.get("scope", "user")),
        project_dir=params.get("project_dir"),
        user_path=str(Path(locations.user_base) / name),
        project_relative_path=str(Path(locations.project_base) / name),
    )


def resolve_slug_scoped_or_fail(
    module: AnsibleModule,
    *,
    locations: SlugScopedLocations,
    slugify: cabc.Callable[[str], str],
) -> str:
    """Resolve a slug-addressed path from module parameters, failing the module.

    The resolver raises rather than ending the module itself, so the scope rule
    stays a pure query a unit test can exercise without a module. The failure is
    reported here, at the Ansible boundary, and the resolver's own message
    already names the rule that was broken, so it is reported verbatim.

    Parameters
    ----------
    module : AnsibleModule
        Module whose ``params`` supply the addressing and that reports failure.
    locations : SlugScopedLocations
        The CLI's two base directories and any fixed suffix.
    slugify : Callable[[str], str]
        The collection's slug derivation.

    Returns
    -------
    str
        The explicit or scope-derived resource path.
    """
    try:
        return resolve_slug_scoped_path(
            module.params, locations=locations, slugify=slugify
        )
    except ValueError as exc:
        return module.fail_json(msg=str(exc))
