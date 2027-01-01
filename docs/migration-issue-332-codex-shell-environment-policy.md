# Migrating Codex compile-admission settings to the tool-shell policy

## What changes

Codex does not pass its top-level `[env]` table to the tool shells it starts.
The `build_limits_user` role now provides `RUSTC_WRAPPER`, `RUSTDOC`,
`BUILD_LIMITS_RUSTUP` and `BUILD_LIMITS_HEARTBEAT_SECS` through
`shell_environment_policy.set`. Codex applies those values to tool shells
independently of the systemd user environment.

The role leaves Lody's sibling override,
`shell_environment_policy.ignore_default_excludes`, intact. The field trace
that motivated this change is recorded in site issue 328.

## Who is affected

Operators whose Codex configuration is managed by `build_limits_user` receive
the new table on the next enabled provisioning run. Existing top-level `env.*`
entries are retired as part of that run; no separate hand edit is needed.

## Apply the migration

Run the site with build limits enabled. The handover restores each retired
setting to its recorded prior value, or removes it when it was previously
absent. It writes no earlier value back under Codex's top-level `env`, which
Codex ignores: the managed value is removed and the record entry dropped. An
empty `[env]` table can be left behind, and Codex warns about it until the next
`sccache_user` run removes the table. If restoration edits are pending, the
role keeps their prior values in the handover record and makes a finishing pass
to confirm the edits before dropping those entries.

If an operator changed a managed setting after takeover, the role leaves that
value unchanged, reports a warning and drops its ownership record for that
setting.

The users' guide describes how to check the Codex tool-shell values in a fresh
session under [Concurrent build limits](users-guide.md#concurrent-build-limits).
