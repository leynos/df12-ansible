"""Provide the Ansible argument and result boundary for repository adapters.

Only per-agent skill-repository modules use this boundary. Cache, discovery,
ownership, and publication remain in their dedicated module utilities.
"""

from __future__ import annotations

import collections.abc as cabc
import typing as typ
from urllib.parse import unquote, urlsplit, urlunsplit

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_paths,
    skill_pack_publish,
    skill_repo_sources,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


def argument_spec(owner: str) -> dict[str, dict[str, object]]:
    """Build the common repository-module options for one default owner.

    Parameters
    ----------
    owner : str
        Agent identifier used when the caller omits an ownership override.

    Returns
    -------
    dict[str, dict[str, object]]
        Ansible argument specification, including raw URL/mapping selections.
    """
    return {
        "repositories": {
            "type": "list",
            "elements": "raw",
            "required": True,
            "no_log": True,
        },
        "state": {
            "type": "str",
            "choices": ["present", "absent"],
            "default": "present",
        },
        "scope": {
            "type": "str",
            "choices": ["user", "project"],
            "default": "user",
        },
        "project_dir": {"type": "path"},
        "path": {"type": "path"},
        "cache_dir": {"type": "path"},
        "cache_max_age": {"type": "int", "default": 0},
        "owner": {"type": "str", "default": owner},
        "coordinated_owners": {"type": "list", "elements": "str", "default": []},
        "conflict": {
            "type": "str",
            "choices": ["fail", "adopt"],
            "default": "fail",
        },
    }


def _protect_credentials(module: AnsibleModule) -> None:
    """Retain credential masking while allowing public ref/name result values."""
    protected: set[str] = set()
    for selection in module.params["repositories"]:
        url = selection.get("url") if isinstance(selection, cabc.Mapping) else selection
        if not isinstance(url, str) or "@" not in url:
            continue
        protected.add(url)
        protected.add(url.strip())
        try:
            parsed = urlsplit(url.strip())
            protected.add(urlunsplit(parsed))
            password = parsed.password
        except ValueError:
            continue
        if password:
            protected.update((password, unquote(password)))
    # The constructor masks the entire raw option, including validation errors.
    # Only this boundary declares a no_log option, so successful execution can
    # narrow its value set without masking public versions and include names.
    module.no_log_values = protected


def execute(module: AnsibleModule, *, user_root: str, project_root: str) -> None:
    """Resolve an agent root and converge its repository selections.

    Parameters
    ----------
    module : AnsibleModule
        Module constructed with this boundary's common argument specification.
    user_root : str
        Native user skills directory, expanded for the managed account.
    project_root : str
        Native project skills directory relative to ``project_dir``.

    Notes
    -----
    Explicit paths take precedence. Validation/filesystem errors use Ansible's
    failure result; successful results include the repository engine's plan.
    """
    try:
        # Preserve constructor-wide masking until the raw envelope is valid.
        skill_repo_sources.normalize_repositories(module.params["repositories"])
        _protect_credentials(module)
        root = config_paths.resolve_scoped_config_path(
            path=module.params["path"],
            scope=module.params["scope"],
            project_dir=module.params["project_dir"],
            user_path=user_root,
            project_relative_path=project_root,
        )
        result = skill_pack_publish.manage_skill_repository_packs(
            module,
            root,
            module.params["owner"],
            repositories=module.params["repositories"],
            state=module.params["state"],
            cache_dir=module.params["cache_dir"],
            cache_max_age=module.params["cache_max_age"],
            conflict=module.params["conflict"],
            coordinated_owners=module.params["coordinated_owners"],
        )
    except (ValueError, OSError) as exc:
        message = str(exc)
        recovery_prefixes = (
            "Skill pack rollback recovery incomplete:",
            "Skill pack transaction cleanup incomplete:",
        )
        for note in getattr(exc, "__notes__", ()):
            if note.startswith(recovery_prefixes):
                message = f"{message}\n{note}"
        module.fail_json(msg=message)
        return
    module.exit_json(
        **result,
        scope=module.params["scope"],
        state=module.params["state"],
        owner=module.params["owner"],
    )
