"""Run one locked transaction over a structured configuration file.

``json_file`` and ``toml_file`` manage one key of one document under the same
``state`` contract, so they run the same sequence: an absent-state run whose
parent directory is missing has nothing to change and reports that without
touching the filesystem, and every other run reads, plans and publishes while
it holds the configuration lock. Only the plan differs between the two
formats, so the sequence lives here and each module supplies its own plan.
"""

from __future__ import annotations

import typing as typ

from . import file_mode
from .config_module_lock import absent_state_skips_transaction, module_file_lock

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule


def publish_locked(
    module: AnsibleModule,
    target: file_mode.ManagedFile,
    path: str,
    plan: cabc.Callable[[], file_mode.PlannedPublication],
) -> None:
    """Skip an absent no-op, or publish the plan while holding the lock.

    Parameters
    ----------
    module : AnsibleModule
        Module boundary for the no-change result, the lock's telemetry, and the
        published result.
    target : file_mode.ManagedFile
        The managed file and the names the calling module reports it under. Its
        path is replaced with ``path`` before publication, so a module declares
        its format once at import time.
    path : str
        Configuration-file path this transaction manages.
    plan : collections.abc.Callable[[], file_mode.PlannedPublication]
        Reads the document and decides the change. It is called only under the
        lock, so the plan never describes a document that another holder has
        replaced since it was read.

    Notes
    -----
    Both outcomes end the module through ``exit_json``, so this function does
    not return. The no-op path deliberately takes no lock: a parent directory
    that does not exist cannot hold a file to change.

    The publication result is built while the lock is held but reported only
    after the ``with`` block exits. ``exit_json`` raises ``SystemExit``, which
    the lock treats as a transaction ending normally, so reporting inside the
    lock would suppress a release or close failure and let a run whose lock
    could not be released claim success.

    Examples
    --------
    Publish a planned JSON change under the configuration lock::

        structured_transaction.publish_locked(module, MANAGED_FILE, path, plan)
    """
    if absent_state_skips_transaction(module, path, state=module.params["state"]):
        module.exit_json(
            changed=False,
            path=path,
            key=module.params["key"],
            value=None,
        )
    with module_file_lock(module, path):
        result = file_mode.publish_and_build_result(
            module, target.with_path(path), plan()
        )
    module.exit_json(**result)
