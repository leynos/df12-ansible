"""Write the Codex ``[agents.<slug>]`` registry entry beside the subagent file.

Codex CLI's subagent provisioning writes two files that have to agree: the
per-subagent TOML document under ``~/.codex/agents`` and the matching entry in
the Codex ``config.toml`` registry. A registry write that fails after the file
write leaves the two out of step, so the file is snapshotted first and restored
when the registry call fails.

That coordination is what lives here: the failure-to-exception proxy, the
pre-write snapshots, the rollback, and the numbered sequence that pairs them.
The definition builders it validates against live in
:mod:`codex_subagent_definition`; the run that the module entry point drives
lives in :mod:`codex_ops`, which imports these names and re-offers them. The
dependency runs one way -- the engine reads the definition module, and neither
imports the run half.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    file_backup as _file_rollback,
)

from .config_named_toml import manage_named_toml_entry_locked

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule

    from .config_lock import LockReport


MODULE_NAME = "codex_cli_subagent"


class RegistryWriteError(Exception):
    """Raised by registry writes so coordinated rollback can run first."""

    def __init__(self, message: str) -> None:
        """Store the failure message reported by a registry fail_json call."""
        self.message = message
        super().__init__(message)


class RegistryModuleProxy:
    """Proxy an Ansible module while turning fail_json into a registry error."""

    def __init__(self, module: AnsibleModule) -> None:
        """Wrap the real module used for registry updates."""
        self._module = module

    @property
    def check_mode(self) -> bool:
        """Delegate the wrapped module's check-mode flag.

        Returns
        -------
        bool
            Whether changes must be planned without mutation.
        """
        return self._module.check_mode

    def __getattr__(self, name: str) -> object:
        """Delegate ordinary AnsibleModule attributes to the wrapped module.

        Returns
        -------
        object
            The requested attribute from the wrapped Ansible module.
        """
        return getattr(self._module, name)

    @staticmethod
    def fail_json(*args: object, **kwargs: object) -> typ.NoReturn:
        """Raise a registry write error instead of exiting immediately.

        Raises
        ------
        RegistryWriteError
            If the documented validation or operation cannot be completed.
        """
        message = kwargs.get("msg")
        if message is None and args:
            message = args[0]
        if message is None:
            message = kwargs
        raise RegistryWriteError(str(message))


@dataclasses.dataclass(frozen=True, slots=True)
class SubagentContext:
    """Resolved identity and file-system location of the managed subagent."""

    path: str
    config_path: str
    slug: str


@dataclasses.dataclass(frozen=True, slots=True)
class _RegistryRollbackState:
    """Captured rollback state for coordinated Codex subagent updates."""

    changed_file: bool
    path_snapshot: _file_rollback.FileSnapshot
    config_snapshot: _file_rollback.FileSnapshot


@dataclasses.dataclass(frozen=True, slots=True)
class _RegistryRun:
    """The addresses and snapshots one coordinated registry update works from.

    The identity, the two paths, the pre-write snapshots and the lock the
    caller holds on ``config.toml`` are what the file write and the registry
    write agree on, so they travel together through the helpers that perform
    either half. ``lock`` is the caller-held capability the TOML update needs
    to avoid re-acquiring the same advisory lock and blocking.
    ``rollback_state`` is mutable in effect -- it is populated by the file
    write -- so it is carried rather than flattened, and the two must not be
    transposed.
    """

    ctx: SubagentContext
    lock: LockReport
    rollback_state: _RegistryRollbackState


def error_message(exc: Exception) -> str:
    """Return a compact message from a registry failure exception.

    Returns
    -------
    str
        The registry failure message, normalized to a string.
    """
    message = getattr(exc, "message", None)
    return str(message if message is not None else exc)


def _log_snapshot_rollback(
    module: AnsibleModule, ctx: SubagentContext, exc: Exception
) -> None:
    """Record that a registry failure triggered snapshot rollback."""
    _agent_config_common.log_operation(
        module,
        MODULE_NAME,
        action="rollback",
        path=ctx.path,
        config_path=ctx.config_path,
        slug=ctx.slug,
        error=error_message(exc),
    )


def _rollback_after_registry_failure(
    module: AnsibleModule, run: _RegistryRun, exc: Exception
) -> None:
    """Restore both snapshots when a coordinated update fails after a write.

    Both restores are attempted before the module fails, so a failure in
    the first does not leave the second surface partially updated. The
    restore primitives return diagnostics instead of calling ``fail_json``;
    this function is the Ansible boundary that turns them into a failure.
    """
    if run.rollback_state.changed_file and not module.check_mode:
        _log_snapshot_rollback(module, run.ctx, exc)
        restore_errors = tuple(
            error
            for error in (
                _restore_snapshot_error(
                    module, run.ctx, exc, run.rollback_state.path_snapshot
                ),
                _restore_snapshot_error(
                    module, run.ctx, exc, run.rollback_state.config_snapshot
                ),
            )
            if error is not None
        )
        if restore_errors:
            rollback_context = (
                f"Failed to roll back Codex subagent {run.ctx.slug} after registry "
                f"error: {error_message(exc)}"
            )
            module.fail_json(msg="\n".join((rollback_context, *restore_errors)))


def _snapshot_path_or_fail(
    module: AnsibleModule, path: str
) -> _file_rollback.FileSnapshot:
    """Capture a rollback snapshot or fail at the Ansible boundary.

    Returns
    -------
    _file_rollback.FileSnapshot
        The captured snapshot. The function never returns when the
        snapshot cannot be taken; it fails the module instead.
    """
    snapshot, error = _file_rollback.snapshot_path(path)
    if snapshot is not None:
        return snapshot
    message = error or f"Failed to snapshot {path}"
    _agent_config_common.log_operation(
        module,
        MODULE_NAME,
        action="snapshot_failed",
        path=path,
        error=message,
    )
    return module.fail_json(msg=message)


def _restore_snapshot_error(
    module: AnsibleModule,
    ctx: SubagentContext,
    exc: Exception,
    snapshot: _file_rollback.FileSnapshot,
) -> str | None:
    """Restore a rollback snapshot and return any error message.

    Returns
    -------
    str | None
        ``None`` when the snapshot was restored, otherwise the restore
        diagnostic to report alongside the original registry error.
    """
    restored, error = _file_rollback.restore_snapshot(snapshot)
    if not restored:
        message = error or f"Failed to roll back {snapshot.path}"
        _agent_config_common.log_operation(
            module,
            MODULE_NAME,
            action="restore_failed",
            path=str(snapshot.path),
            config_path=ctx.config_path,
            slug=ctx.slug,
            error=message,
            registry_error=error_message(exc),
        )
        return message
    return None


def register_agent_entry(
    module: AnsibleModule,
    registry_module: RegistryModuleProxy,
    run: _RegistryRun,
    *,
    entry: dict[str, typ.Any] | None,
) -> tuple[bool, dict[str, typ.Any]]:
    """Write the ``[agents.<slug>]`` entry, rolling the file back on failure.

    The file is written before the registry, so a registry failure leaves the
    two out of step. The caller holds the registry lock across the paired
    changes; this function writes through
    ``manage_named_toml_entry_locked``, the entry point for a caller that
    already holds that lock, so the update does not acquire it a second time.
    The pre-write snapshots are restored here rather than by the caller,
    because only this function sees the failure that needs them.

    ``module`` and ``registry_module`` name the same Ansible module twice: the
    proxy wraps it only to convert ``fail_json`` into a
    :class:`RegistryWriteError` the rollback can catch. Both are needed here,
    so the pair is accepted as given rather than re-wrapped per call.

    Returns
    -------
    tuple[bool, dict[str, Any]]
        Whether the registry entry changed, and the resulting registry
        document.
    """
    state = "present" if entry is not None else "absent"
    verb = "register" if entry is not None else "unregister"
    try:
        changed_registry, data = manage_named_toml_entry_locked(
            module=registry_module,
            path=run.ctx.config_path,
            root_key="agents",
            name=run.ctx.slug,
            desired=entry,
            state=state,
        )
    except RegistryWriteError as exc:
        _rollback_after_registry_failure(module, run, exc)
        module.fail_json(
            msg=f"Failed to {verb} Codex subagent {run.ctx.slug}: {error_message(exc)}"
        )
    except Exception as exc:
        _rollback_after_registry_failure(module, run, exc)
        raise
    return changed_registry, data


def mutate_file_and_capture_rollback(
    module: AnsibleModule,
    ctx: SubagentContext,
    mutate: cabc.Callable[[], bool],
) -> _RegistryRollbackState:
    """Snapshot both files, then apply the file change the registry pairs with.

    The snapshots must predate the mutation: they are what rollback restores
    when the registry write fails, so capturing them afterwards would restore
    the already-mutated content and lose the operator's file.

    Returns
    -------
    _RegistryRollbackState
        Whether the file changed, paired with the two pre-write snapshots.
    """
    path_snapshot = _snapshot_path_or_fail(module, ctx.path)
    config_snapshot = _snapshot_path_or_fail(module, ctx.config_path)
    changed_file = mutate()
    return _RegistryRollbackState(
        changed_file=changed_file,
        path_snapshot=path_snapshot,
        config_snapshot=config_snapshot,
    )
