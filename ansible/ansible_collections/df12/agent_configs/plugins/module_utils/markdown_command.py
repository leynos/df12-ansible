"""Apply and report a single front-matter Markdown file resource.

Two modules in this collection manage one Markdown file addressed by a slug:
``claude_code_command`` writes a Claude Code slash command, and
``factory_droid_droid`` writes a Factory Droid custom droid. Each resolves its
own path -- Factory Droid adds a slug-filename check and defers resolution to a
later helper -- but from there both run the same three steps: build the front
matter, hand the file to ``manage_markdown_file``, and report the result. That
sequence was written out in both modules, so a change to the resource manager's
call or to the reported payload had to be made twice.

The argument specification stays in each module, because Ansible publishes a
module's ``argument_spec`` as part of its interface, and so does the path
resolution, because the two genuinely differ.
"""

from __future__ import annotations

import typing as typ

from .config_markdown import manage_markdown_file, slugify
from .resource_results import report_markdown_result

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule

# The schema both slug-addressed Markdown CLIs declare, in order. It is one
# value rather than a per-module literal because Ansible publishes a module's
# ``argument_spec`` as part of its interface, so the rendered order is a
# contract the unit suite pins; a CLI that restated it could drift from its
# peer. Each CLI spreads its own front-matter parameters in after ``body``.
MARKDOWN_COMMAND_ARGUMENTS: dict[str, typ.Any] = {
    "name": {"type": "str", "required": True},
    "slug": {"type": "str"},
    "state": {
        "type": "str",
        "choices": ["present", "absent"],
        "default": "present",
    },
    "scope": {"type": "str", "choices": ["user", "project"], "default": "user"},
    "project_dir": {"type": "path"},
    "path": {"type": "path"},
    "description": {"type": "str"},
    "body": {"type": "str", "default": ""},
}


def prepare_markdown_resource[Params](
    params: Params,
    *,
    resolve_path: cabc.Callable[[Params], str],
    build_frontmatter: cabc.Callable[[Params], cabc.Mapping[str, typ.Any]],
) -> tuple[str, cabc.Mapping[str, typ.Any]]:
    """Resolve and describe a Markdown resource without module side effects.

    Parameters
    ----------
    params : Params
        Plain parameters accepted by both supplied builders.
    resolve_path : Callable[[_Params], str]
        Provider-specific pure path resolver.
    build_frontmatter : Callable[[_Params], Mapping[str, Any]]
        Provider-specific pure front-matter builder.

    Returns
    -------
    tuple[str, Mapping[str, Any]]
        The resolved file path and its front-matter mapping.

    Notes
    -----
    Exceptions raised by either provider-specific helper propagate unchanged.
    """
    return resolve_path(params), build_frontmatter(params)


def apply_markdown_resource(
    module: AnsibleModule,
    path: str,
    frontmatter: cabc.Mapping[str, typ.Any],
) -> None:
    """Write one Markdown resource and exit with the standard result payload.

    The call is made with the module's own ``body`` and ``state`` parameters
    rather than as arguments, because every skill CLI addresses those by the
    same names; only the front matter is module-specific.

    Parameters
    ----------
    module : AnsibleModule
        The module instance; ``params`` supplies ``body`` and ``state``, and
        ``exit_json`` returns the result.
    path : str
        The resolved Markdown file to manage.
    frontmatter : Mapping[str, Any]
        The front-matter mapping for the file.
    """
    changed = manage_markdown_file(
        module=module,
        path=path,
        frontmatter=dict(frontmatter),
        body=module.params["body"],
        state=module.params["state"],
    )
    report_markdown_result(
        module,
        path=path,
        changed=changed,
        slug=module.params.get("slug") or slugify(module.params["name"]),
    )
