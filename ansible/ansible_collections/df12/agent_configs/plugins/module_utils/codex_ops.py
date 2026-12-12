# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Run one Codex CLI subagent provision end to end.

``codex_cli_subagent`` writes two coordinated files -- a per-subagent TOML
document under ``~/.codex/agents`` and the matching ``[agents.<slug>]`` entry
in the Codex ``config.toml`` registry. The provisioning shape is codex-specific
(registry coordination, two-file rollback, blank-string validation) and does
not generalise to the Claude Code counterpart in
:mod:`...module_utils.subagents`.

This module holds the run: resolve the two addresses, build the documents, and
drive the coordinated write. The definitions it builds live in
:mod:`codex_subagent_definition`, and the write-and-rollback engine it drives
lives in :mod:`codex_registry`. Both are re-offered here, so a module and the
unit suite still take the whole codex surface from the one module they have
always imported.

The two-file update holds an exclusive advisory lock on the sibling
``config.toml.lock`` file for the whole registry transaction, so cooperative
processes on the same host take turns instead of losing each other's entries.
The lock survives the atomic replacement write, but it does not protect files
shared over NFS, or writers that ignore it.
"""

from __future__ import annotations

import dataclasses
import typing as typ
from pathlib import Path

from . import agent_config_common as _agent_config_common
from .codex_registry import (
    MODULE_NAME as MODULE_NAME,
)
from .codex_registry import (
    RegistryModuleProxy as RegistryModuleProxy,
)
from .codex_registry import (
    RegistryWriteError as RegistryWriteError,
)
from .codex_registry import (
    SubagentContext as SubagentContext,
)
from .codex_registry import (
    _log_snapshot_rollback as _log_snapshot_rollback,
)
from .codex_registry import (
    _RegistryRollbackState as _RegistryRollbackState,
)
from .codex_registry import (
    _RegistryRun,
    mutate_file_and_capture_rollback,
    register_agent_entry,
)
from .codex_registry import (
    _rollback_after_registry_failure as _rollback_after_registry_failure,
)
from .codex_registry import (
    error_message as error_message,
)
from .codex_subagent_definition import (
    UnsupportedMcpServerError as UnsupportedMcpServerError,
)
from .codex_subagent_definition import (
    _expand_env_home_paths as _expand_env_home_paths,
)
from .codex_subagent_definition import (
    _expand_env_value as _expand_env_value,
)
from .codex_subagent_definition import (
    _mcp_server_config as _mcp_server_config,
)
from .codex_subagent_definition import (
    build_mcp_server_config as build_mcp_server_config,
)
from .codex_subagent_definition import (
    build_subagent_definition as build_subagent_definition,
)
from .codex_subagent_definition import (
    validate_subagent_definition_params as validate_subagent_definition_params,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule


def build_validated_subagent_definition(params: cabc.Mapping[str, object]) -> dict:
    """Validate parameters and return the subagent TOML document.

    Parameters
    ----------
    params : collections.abc.Mapping[str, object]
        Module parameters describing the subagent.

    Returns
    -------
    dict
        Effective subagent TOML document.

    Raises
    ------
    ValueError
        If required present-state fields are missing or an MCP server
        selection is not registered by this module.
    """
    validation_errors = validate_subagent_definition_params(params)
    if validation_errors:
        raise ValueError(validation_errors[0])
    return build_subagent_definition(params)


def build_registry_definition(
    params: cabc.Mapping[str, object], config_file: str
) -> dict:
    """Build the Codex ``[agents.<slug>]`` registry entry from plain values.

    Returns
    -------
    dict
        The Codex registry entry for the selected subagent.
    """
    desired = {
        "description": params.get("description"),
        "config_file": config_file,
        "nickname_candidates": params.get("nickname_candidates"),
    }
    return _agent_config_common.clean_dict(desired)


# Where Codex subagent definitions live, as a declaration of its own so the
# resolver call below states only what it is resolving.
SUBAGENT_LOCATIONS = _agent_config_common.SlugScopedLocations(
    user_base="~/.codex/agents",
    project_base=".codex/agents",
    slug_suffix=".toml",
)


def resolve_subagent_path(params: cabc.Mapping[str, object]) -> str:
    """Resolve the subagent TOML path from explicit or scoped plain values.

    Returns
    -------
    str
        Resolved path to the subagent TOML file.

    Invalid scopes and missing project directories propagate as ``ValueError``
    for ``main()`` to translate into an Ansible failure.
    """
    return _agent_config_common.resolve_slug_scoped_path(
        {"scope": "user", **params},
        locations=SUBAGENT_LOCATIONS,
        slugify=_agent_config_common.slugify,
    )


def resolve_config_path(params: cabc.Mapping[str, object]) -> str:
    """Resolve the Codex ``config.toml`` path from plain values.

    Returns
    -------
    str
        Resolved path to the Codex configuration file.
    """
    return _agent_config_common.resolve_scoped_config_path(
        path=typ.cast("str | None", params.get("config_path")),
        scope=typ.cast("str", params.get("scope", "user")),
        project_dir=typ.cast("str | None", params.get("project_dir")),
        user_path="~/.codex/config.toml",
        project_relative_path=str(Path(".codex") / "config.toml"),
    )


class _SubagentReport(typ.TypedDict):
    """Carry the two payloads a finished coordination reports to different sinks."""

    action: str
    changed_registry: bool
    logged: dict[str, object]
    returned: dict[str, object]


def _report_subagent_result(
    module: AnsibleModule,
    run: _RegistryRun,
    **report: typ.Unpack[_SubagentReport],
) -> None:
    """Log the coordinated update and exit with the result payload.

    The log and the module result are given separate payloads because they are
    read by different audiences. ``log_operation`` records the inputs that
    produced the run -- the model, reasoning effort and sandbox mode -- for an
    operator reading the journal. ``exit_json`` is the module's published RETURN
    contract, which documents ``subagent`` and ``registry`` and none of those
    inputs. One shared bag would put undocumented keys in the result and copy a
    whole subagent document, developer instructions included, into every log
    line.

    ``registry`` is reported only for a present run: the RETURN contract
    documents it as returned ``when state == 'present'``, so an absent run
    reports ``None`` rather than an empty table it never wrote.
    """
    ctx = run.ctx
    changed = run.rollback_state.changed_file or report["changed_registry"]
    _agent_config_common.log_operation(
        module,
        MODULE_NAME,
        action=report["action"],
        path=ctx.path,
        config_path=ctx.config_path,
        name=module.params["name"],
        slug=ctx.slug,
        changed=changed,
        **report["logged"],
    )
    module.exit_json(
        changed=changed,
        path=ctx.path,
        config_path=ctx.config_path,
        scope=module.params["scope"],
        slug=ctx.slug,
        name=module.params["name"],
        **report["returned"],
    )


def _registered_agent(
    data: cabc.Mapping[str, typ.Any],
    slug: str,
    written: cabc.Mapping[str, typ.Any],
) -> dict[str, typ.Any]:
    """Return the ``[agents.<slug>]`` table the registry now holds.

    The reported entry should be what the file actually stores, but a run that
    delegated the write reports only when the table changed. Falling back to
    the definition this run wrote keeps the result total, which is what the
    previous inlined lookup did before the values stopped being ``Any``.

    Returns
    -------
    dict[str, Any]
        The stored registry table, or the definition this run wrote.
    """
    agents = data.get("agents")
    if isinstance(agents, dict):
        stored = agents.get(slug)
        if isinstance(stored, dict):
            return stored
    return dict(written)


def handle_absent(
    module: AnsibleModule,
    registry_module: RegistryModuleProxy,
    ctx: SubagentContext,
) -> None:
    """Remove the subagent file and its registry entry."""
    with _agent_config_common.module_file_lock(module, ctx.config_path) as lock:
        run = _RegistryRun(
            ctx=ctx,
            lock=lock,
            rollback_state=mutate_file_and_capture_rollback(
                module,
                ctx,
                lambda: _agent_config_common.remove_path(
                    module, ctx.path, recursive=False
                ),
            ),
        )
        try:
            changed_registry, _data = register_agent_entry(
                module, registry_module, run, entry=None
            )
        except TypeError as exc:
            module.fail_json(
                msg=(
                    f"Failed to unregister Codex subagent {ctx.slug}: "
                    f"{error_message(exc)}"
                )
            )
    _report_subagent_result(
        module,
        run,
        action="unregister",
        changed_registry=changed_registry,
        logged={},
        returned={"registry": None},
    )


@dataclasses.dataclass(frozen=True, slots=True)
class SubagentDocuments:
    """Prevalidated subagent and registry documents for a present update."""

    subagent: dict
    registry: dict


def handle_present(
    module: AnsibleModule,
    registry_module: RegistryModuleProxy,
    ctx: SubagentContext,
    documents: SubagentDocuments,
) -> None:
    """Write prevalidated documents and coordinate the registry update."""
    subagent = documents.subagent
    registry = documents.registry
    with _agent_config_common.module_file_lock(module, ctx.config_path) as lock:
        run = _RegistryRun(
            ctx=ctx,
            lock=lock,
            rollback_state=mutate_file_and_capture_rollback(
                module,
                ctx,
                lambda: _agent_config_common.write_toml_if_changed(
                    module, ctx.path, subagent
                ),
            ),
        )
        try:
            changed_registry, data = register_agent_entry(
                module, registry_module, run, entry=registry
            )
        except TypeError as exc:
            module.fail_json(
                msg=(
                    f"Failed to register Codex subagent {ctx.slug}: "
                    f"{error_message(exc)}"
                )
            )
    _report_subagent_result(
        module,
        run,
        action="configure",
        changed_registry=changed_registry,
        logged={
            "model": module.params.get("model"),
            "model_reasoning_effort": module.params.get("model_reasoning_effort"),
            "sandbox_mode": module.params.get("sandbox_mode"),
        },
        returned={
            "subagent": subagent,
            "registry": _registered_agent(data, ctx.slug, registry),
        },
    )
