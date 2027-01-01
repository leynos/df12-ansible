# Migrating to 0.2.0: rust-cleanup scan roots

## What changed

The default of `rust_cleanup_scan_roots` grows from two entries to five:

| Entry           | Before | After |
| --------------- | ------ | ----- |
| `~/.lody/repos` | yes    | yes   |
| `~/Projects`    | yes    | yes   |
| `~/scratch`     | no     | yes   |
| `~/worktrees`   | no     | yes   |
| `~/work`        | no     | yes   |

The five match the roots `rust-cleanup` sweeps when nothing configures them, so
a managed host and an unmanaged one no longer differ without saying so.

**This widens what can be deleted.** After the role runs, the sweep also
removes stale Cargo build output found below `~/scratch`, `~/worktrees` and
`~/work`, under the same retention ages as elsewhere. An entry whose directory
does not exist is reported and skipped.

## Who is affected

- A host with `rust_cleanup_manage_scan_roots: true` that does not set
  `rust_cleanup_scan_roots`: its root list grows on the next run of the role.
- A host that sets `rust_cleanup_scan_roots`: nothing changes.
- A host with management off, which is the default: the role writes no list, so
  this default does not apply. With management off the service reads the XDG
  configuration file. A `scan.roots` list there stays in force, including one
  an earlier managed run wrote. A list written to a custom
  `rust_cleanup_config_path` is no longer read. Where the service finds no
  list, the installed package's built-in defaults apply.

## Keep the earlier scope

Set the list explicitly, with management on:

```yaml
rust_cleanup_manage_scan_roots: true
rust_cleanup_scan_roots:
  - "~/.lody/repos"
  - "~/Projects"
```

A host that leaves management off, has no `scan.roots` list of its own and
wants to keep two roots needs these settings too, or its own list in the
`rust-cleanup` configuration file.

To check the result, read the `Scan roots` lines the service writes to the user
journal after its next run:

```bash
journalctl --user -u rust-cleanup.service -n 50
```
