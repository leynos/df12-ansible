# Migrating to 0.2.0: advisory locking for shared configuration updates

From 0.2.0, site issue 16 serializes the collection's JSON and TOML
read-modify-write transactions with an exclusive advisory lock on a sibling
`<name>.lock` file. Two cooperative processes on the same host now take turns
instead of overwriting each other's changes. Earlier 0.1.x releases performed
the same transactions without a lock.

[ADR 005](adrs/adr-0005-structured-config-modules.md#addendum--2026-11-11)
records the decision. The
[users' guide](users-guide.md#concurrent-configuration-updates) describes the
resulting behaviour.

## What changes

The lock-aware modules are `json_file`, `toml_file`, `factory_droid_model`,
`goose_custom_provider`, `codex_cli_hook`, `deepseek_tui_hook`, and the `*_mcp`
and `codex_cli_subagent` registries. Each transaction now:

1. opens or creates `<config>.lock` beside the configuration file;
2. takes an exclusive `flock` on it and holds it for the whole read, update,
   and atomic replacement write;
3. releases the lock when the transaction ends.

A transaction that finds the lock held waits for the holder to finish. The wait
is unbounded, because a cooperative holder always releases the lock when its
transaction ends.

## Operator actions

No playbook change is required. The following consequences are worth knowing:

- **A lock file appears beside each managed configuration.** It is untracked
  and persists between runs. Leave it in place; do not add it to version
  control or delete it while a task may be running.
- **The module needs write access to the lock file or its parent.** Normal
  operation opens an existing lock for writing, or creates it in the
  configuration's parent directory. Without that access the task fails with
  `file_lock failed for <path>: ...`, even when the configuration itself would
  not change.
- **Check mode creates no lock state.** It opens an existing lock read-only and
  otherwise proceeds unlocked, so a check run leaves the filesystem as it found
  it.
- **An absent-state operation with a missing parent reports no change.** It
  cannot have a file to change, so it returns before reading or writing and
  leaves the filesystem untouched. Transactions that can still publish paired
  files or explicit global hook options create the parent and lock, because
  they may write despite the absent state.

## Limits

Advisory locking coordinates cooperative processes on one host. It does not
protect:

- configuration files shared over NFS or another network filesystem;
- writers that do not take the lock, including manual edits made while a task
  runs;
- parallel Ansible tasks that bypass the lock, such as `async` with
  `poll: 0` writing the same file.

Keep configuration writes for one file on one host sequential, or accept that
an uncooperative writer can still lose an update.

## Rolling back

Reverting the change returns the modules to unlocked writes. Existing `.lock`
files are inert and can be removed once no task is running.
