"""Build result fields shared by slug-addressed configuration resources."""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


def addressed_resource_fields(
    module: AnsibleModule, *, slug: str
) -> dict[str, typ.Any]:
    """Return the scope, slug, and name used to address a managed resource.

    Parameters
    ----------
    module : AnsibleModule
        Module whose ``params`` contain the resource's scope and name.
    slug : str
        Effective slug used to locate the resource.

    Returns
    -------
    dict[str, Any]
        The stable addressing fields included in resource results.
    """
    return {
        "scope": module.params["scope"],
        "slug": slug,
        "name": module.params["name"],
    }


def report_markdown_result(
    module: AnsibleModule, *, path: str, changed: bool, slug: str
) -> None:
    """Exit a single-file Markdown module with its common result fields.

    Parameters
    ----------
    module : AnsibleModule
        Module whose ``exit_json`` returns the result.
    path : str
        Resolved Markdown file that the module managed.
    changed : bool
        Whether the file changed.
    slug : str
        Effective slug used to locate the file.
    """
    module.exit_json(
        changed=changed,
        path=path,
        **addressed_resource_fields(module, slug=slug),
    )
