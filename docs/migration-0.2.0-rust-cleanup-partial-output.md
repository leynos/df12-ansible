# Migrating to 0.2.0: rust-cleanup partial-output recovery

## What changed

The `rust_cleanup` role's pinned `rust-cleanup` package moves from commit
`7879c7d` to commit `7f6a52076ac5e9f31eeca40f63b44789e7afa0f6`. The role's
variables, timer and config file are unchanged. Two things differ for an
operator:

- the sweep can now delete some partially cleaned Cargo output that it used to
  keep; and
- on hosts that run Cargo under the build-tree lease, the Cargo shim and the
  cleaner service change with the launcher.

## Ordinary build trees are cleaned as before

A directory that still carries Cargo's `CACHEDIR.TAG` file or Cargo's layout is
accepted and deleted under the same rules as before. It is not searched for
other content, so a packaged `Cargo.toml`, a symbolic link, a nested repository
or a very large number of files inside it does not keep it.

Deletion removes a symbolic link without following it, but it does descend into
a filesystem mounted inside the directory, as the earlier version did. Do not
mount anything inside a build output directory.

## Partially cleaned output is now deleted

The earlier version kept a directory that had lost Cargo's `CACHEDIR.TAG` file
and its profile directories. The newer version deletes it, under the same
retention ages as any other build tree, when all of the following hold:

- it is named `target`, or holds `.rustc_info.json`;
- an enclosing Git repository ignores it and tracks nothing inside it;
- none of the conditions in the table below applies; and
- its contents prove two kinds of Cargo output: fingerprint records, compiler
  output or incremental caches. A provenance record (below) can stand in for
  one of the two.

This is on by default and has no switch. A directory that Git does not ignore
is never accepted this way. To run these checks the sweep now runs read-only
`git` queries in the enclosing repository, with `core.fsmonitor` disabled.

The sweep keeps such a partially cleaned directory when it finds any of these
anywhere inside it. These checks do not apply to ordinary build trees.

| `--verbose` reason       | What was found                                                   |
| ------------------------ | ---------------------------------------------------------------- |
| `fallback-source-marker` | A `Cargo.toml` or `Cargo.lock`.                                  |
| `fallback-repository`    | A `.git`, `.hg`, `.svn` or `.bzr` entry.                         |
| `fallback-symlink`       | A symbolic link.                                                 |
| `fallback-cross-device`  | An entry on another device, such as a mount.                     |
| `fallback-unreadable`    | An entry that cannot be inspected, or more than 250,000 entries. |

To see which directories a host keeps, and why, run:

```bash
rust-cleanup --dry-run --verbose
```

Lines that begin `Not a target` name each kept directory and its reason.

## Retention ages

The ages did not change: two hours in normal mode, ten minutes from 80% used,
and two minutes from 95% used. To change them, set them in
`${XDG_CONFIG_HOME:-$HOME/.config}/rust-cleanup/config.toml`; the role does not
write these tables:

```toml
[cleanup.normal]
stale_after = "24h"

[cleanup.pressure]
stale_after = "1h"

[cleanup.critical]
stale_after = "10m"
```

## Hosts that run Cargo under the lease

This section applies when `rust_cleanup_lease_cargo` is `true`. The launcher
now replaces itself with Cargo, so signals and the exit status are Cargo's own.
The shim relies on its new `--unleased-on-refusal` option to run a build that
the launcher refuses. A build can still stop with status 2 in the cases under
[When a build exits 2 under the lease](users-guide.md#when-a-build-exits-2-under-the-lease),
which also says what to do. Check before enabling leasing that the state
directory (`$XDG_STATE_HOME`, by default `~/.local/state`) is on a filesystem
that supports `flock`: without it, every command that takes the lease is
refused. Provisioning rewrites the shim, and the cleaner service starts to warn
when the shim has been replaced. The users' guide section
[Run Cargo under the build-tree lease](users-guide.md#run-cargo-under-the-build-tree-lease)
describes the behaviour, the warning and the journal.

## New options, settings and state

- `rust-cleanup --trust-output PATH` records a directory verified as Cargo
  output and exits without sweeping. It exits 0 when every path was recorded, 1
  when one could not be, and 2 when combined with scan paths, `--dry-run` or
  retention options.
- A real sweep also writes one such provenance record for each tree it accepts,
  under `${XDG_STATE_HOME:-$HOME/.local/state}/rust-cleanup/provenance`. A dry
  run writes nothing. Records need an ext2, ext3 or ext4 filesystem. On others,
  including XFS, none are written and `--trust-output` fails.
- `rust-cleanup-lease --refusal-fd FD` writes `refusal=<class>` to a descriptor
  when the launcher refuses, so a wrapper can tell a refusal from a command
  that also exited 2. The role's shim does not use it.
- `RUST_CLEANUP_STATSD_ENDPOINT` publishes the sweep's telemetry as StatsD over
  UDP. It is unset by default, and nothing is sent over the network unless it
  is set. The role neither sets it nor installs a collector. To set it for the
  timer, run `systemctl --user edit rust-cleanup.service` and add:

  ```ini
  [Service]
  Environment=RUST_CLEANUP_STATSD_ENDPOINT=127.0.0.1:9125
  ```

  The tool's
  [users' guide](https://github.com/leynos/rust-cleanup/blob/main/docs/users-guide.md)
  describes the series and an example collector.
- The Python function `find_target_dirs` is removed. Call
  `rust_cleanup.discovery.scan_target_dirs` instead.

The sweep's own exit statuses are unchanged.

## Upgrading

Run provisioning as usual. The role installs the new commit over the old one,
and the next timer run uses it. The upgrade also rewrites the cleaner unit and
rearms the timer once, with leasing on or off.

## Downgrading

Set `rust_cleanup_package_rev` to `7879c7dd8530dbf774989de9e8ee6bd2950d29b1`
and run provisioning. The pressure state file, lease registry and receipts are
unchanged, and the earlier version ignores the provenance directory, which can
be deleted. The earlier launcher has no `--unleased-on-refusal`, so with
leasing on the shim runs every build without a lease and journals it as
`launcher-failed`.
