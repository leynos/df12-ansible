# Migrating to 0.2.0: File rollback helpers

## What changed

The rollback helpers in
`ansible_collections.df12.agent_configs.plugins.module_utils.file_backup` (also
re-exported from the historical `...module_utils.file_rollback` path) no longer
depend on `AnsibleModule` and no longer call `fail_json()` directly. Callers
must inspect the returned tuple and decide whether to fail, log, or continue.

This guide records breaking changes for users who import collection module
utilities directly. Playbooks that use the public Ansible modules do not need
to change for the items below.

### `snapshot_path`

Before:

```python
snapshot = snapshot_path(module, path)
```

After:

```python
snapshot, error = snapshot_path(path)
if snapshot is None:
    module.fail_json(msg=error)
```

On success, `snapshot_path(path)` returns `(FileSnapshot, None)`. On failure,
it returns `(None, error_message)`.

### `restore_snapshot`

Before:

```python
restore_snapshot(module, snapshot)
```

After:

```python
restored, error = restore_snapshot(snapshot)
if not restored:
    module.fail_json(msg=error)
```

On success, `restore_snapshot(snapshot)` returns `(True, None)`. On failure, it
returns `(False, error_message)`.

## Why

The helpers are reusable file primitives, not Ansible module entry points.
Returning diagnostics lets a caller log a failed restore, attempt the remaining
restores, and then fail once with the full context. The Ansible boundary now
lives in `codex_registry.py`, which converts the tuples into `fail_json()`
calls after both snapshots have been restored.
