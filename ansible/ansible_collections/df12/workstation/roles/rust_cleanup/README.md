# rust_cleanup role

The `rust_cleanup` role installs the `rust-cleanup` package as a user-scoped
`uv` tool and enables a user systemd timer. The package is developed in
[leynos/rust-cleanup](https://github.com/leynos/rust-cleanup); the role
installs it from that repository at one pinned commit. Its default
`rust_cleanup_timer_interval` is `5min`. Each activation invokes the cleaner
once with no positional root, so the sweep resolves the roots from its
configuration file or, when none exists, from its built-in defaults
(`~/.lody/repos` and `~/Projects`). A single process then groups every
discovered target by backing filesystem and reclaims cache in oldest-first
order. The timer sets both `OnActiveSec={{ rust_cleanup_timer_interval }}` and
`OnUnitActiveSec={{ rust_cleanup_timer_interval }}`, using the same
configurable interval for its first deadline after activation and for later
runs. It no longer uses `OnBootSec` or `Persistent=true`: persistent catch-up
applies only to `OnCalendar` timers. A user-manager restart removes the
service's monotonic activation base, so the old timer could remain elapsed
without a future deadline. Provisioning reloads the user manager when either
unit changes, restarts an already-running timer to rearm its deadline, and
starts a stopped timer. Unchanged provisioning preserves the existing schedule,
and check mode makes no changes.

The service retains `Nice=10` and `IOSchedulingClass=idle` to avoid competing
with active development work. The command protects active Linux Rust builds,
uses an XDG runtime lock to prevent manual overlap, and records hysteretic
filesystem pressure state at
`${XDG_STATE_HOME:-$HOME/.local/state}/rust-cleanup/state.json`.

At the pinned commit, some partially cleaned build output is also deleted. See
the
[partial-output migration note](../../../../../../docs/migration-0.2.0-rust-cleanup-partial-output.md).

## Stale scratch sweep and uv cache prune

Two further user timers are opt-in. While a switch is off the role removes what
it installed for it, and leaves units it did not write alone. The sweep is
refused for root, and the prune needs uv 0.9.4 or newer.

| Variable                                | Default            | Meaning                                 |
| --------------------------------------- | ------------------ | --------------------------------------- |
| `rust_cleanup_scratch_sweep_enabled`    | `false`            | Install the sweep and its timer.        |
| `rust_cleanup_scratch_sweep_globs`      | `[]`               | `path` and `days` of each scratch glob. |
| `rust_cleanup_scratch_sweep_schedule`   | `*-*-* 00/6:20:00` | `OnCalendar` expression of the sweep.   |
| `rust_cleanup_scratch_sweep_remove_git` | `false`            | Remove idle trees holding a repository. |
| `rust_cleanup_scratch_sweep_dry_run`    | `false`            | The timer only reports.                 |
| `rust_cleanup_uv_cache_prune_enabled`   | `false`            | Install the `uv cache prune` timer.     |
| `rust_cleanup_uv_cache_prune_schedule`  | `*-*-* 04:00:00`   | `OnCalendar` expression of the prune.   |

```yaml
rust_cleanup_scratch_sweep_enabled: true
rust_cleanup_scratch_sweep_globs:
  - path: ~/.cache/*-coverage-target
    days: 7
```

See
[Sweeping scratch directories](../../../../../../docs/users-guide.md#sweeping-scratch-directories)
for what is kept, the dry run and recovery.

## Running Cargo under the build-tree lease

With `rust_cleanup_lease_cargo: true` the role replaces rustup's `cargo` proxy
(`rust_cleanup_cargo_shim_path`, `~/.cargo/bin/cargo`) with a shell shim that
runs building commands under `rust-cleanup-lease`, so the cleaner cannot delete
the tree of a running or queued build. It is off by default. See the users'
guide for the behaviour, the journal of unleased runs, and the rehearsal
checks; this section records the mechanics. Hosts that already lease should
read the
[Cargo lease migration note](../../../../../../docs/migration-0.2.0-rust-cleanup-cargo-lease.md).

- The role checks, before changing anything, that the launcher
  (`rust_cleanup_lease_launcher`) and rustup (`rust_cleanup_rustup`) exist and
  that the current entry is rustup's proxy (a symlink or hard link resolving to
  the file `rust_cleanup_rustup` names, compared by device and inode) or
  carries the shim's marker line. Anything else found there is left alone; a
  file put at the entry between that check and the write is replaced. In check
  mode on a host whose pinned install is still pending, the launcher
  requirement is skipped, because the install only reports there.
- It links `rust_cleanup_cargo_proxy_dir/cargo` to rustup, then renames the
  rendered shim over the entry. Switching the variable off renames a link to
  `rust_cleanup_rustup` back over a marked shim (relative `rustup` when it sits
  beside the entry, absolute otherwise) and removes the private directory.
- The shim checks `rust-cleanup-lease --help`, then execs
  `rust-cleanup-lease --unleased-on-refusal <journal> --` and the proxy. The
  launcher journals its own refusals and runs Cargo unleased; the shim journals
  a launcher that is missing, does not start, or lacks the option, and runs
  Cargo itself. In a few cases the launcher exits 2 instead; see
  [When a build exits 2 under the lease](../../../../../../docs/users-guide.md#when-a-build-exits-2-under-the-lease).
- Rustup puts its proxy back whenever it updates itself, which with its
  automatic self-update on also happens after any toolchain install or update,
  newer rustup or not. While leasing is on the role sets
  `rustup set auto-self-update disable`, records the earlier mode, and puts it
  back when leasing is switched off. A mode somebody sets while leasing is on
  is set to `disable` again by the next run, and is then the one put back.
- `rust_cleanup_rustup_home` must equal the `RUSTUP_HOME` that builds use
  (rustup's default is `~/.rustup`); otherwise their toolchain installs read
  other settings and still remove the shim. That includes a single build or
  toolchain install with a temporary `RUSTUP_HOME`: it has its own mode,
  `enable` unless set, and can replace the entry until the next sweep that runs
  repairs it. `--no-self-update` on that command avoids it.
- `rust-cleanup.service` runs a repair before each sweep: where the entry is the
  configured rustup's proxy, by device and inode, it stages the shim and
  renames it over the entry. `rustup self update` is therefore undone by the
  next sweep that runs, not at once. Switching leasing off removes the repair
  first, and leaves the empty `repair.lock`: a repair may have it open, and a
  later switch-off must wait on that same file. The repair leaves alone an
  entry that is not the proxy when it checks, though one put there between the
  check and the rename is replaced. It never leaves `cargo` missing itself;
  rustup removes the entry for a moment while it relinks.
- A repair that cannot get its lock within 60 seconds logs a warning,
  `cargo lease shim not restored`, and fails; the sweep still runs. One that
  finds the shim copy gone, as while leasing is switched off, says
  `nothing restored` for information only.
- The service then warns in the user journal if the entry still lacks the shim's
  marker line:

  ```text
  rust-cleanup: WARNING: cargo lease shim replaced at <path>: builds run without a lease; rerun provisioning
  ```

## Variables

`rust_cleanup_home` and `rust_cleanup_entrypoint` locate the managed user's
installation. `rust_cleanup_timer_interval` sets the timer cadence.

The role refuses, before it changes anything, a path for the cleaner's service
unit that holds a control character other than tab or a Unicode noncharacter.

The package source is a pin:

| Variable                          | Default                                  | Meaning                                       |
| --------------------------------- | ---------------------------------------- | --------------------------------------------- |
| `rust_cleanup_package_repository` | `https://github.com/leynos/rust-cleanup` | Git repository the package is installed from. |
| `rust_cleanup_package_rev`        | the full commit in `defaults/main.yml`   | The one commit that is installed.             |

The role asserts that `rust_cleanup_package_rev` is a full 40-digit lower-case
commit before it changes the host: a branch, a tag or an abbreviated SHA would
move under the host. It reads uv's receipt for the `rust-cleanup` tool to
decide whether to install, so a second run and a check-mode run change nothing.
A host that still has the earlier copied-source install is upgraded on its
first run, and the copied tree under `~/.local/src/rust-cleanup` is then
removed. The install runs before the service and timer tasks, so a failed
install leaves the previous entry point in place. To adopt a newer release,
change `rust_cleanup_package_rev` and run the role. The package needs Python
3.14, which uv obtains for the tool environment, and the host needs `git`. A
host that leases also needs its own `python3` to be 3.11 or newer, to read
rustup's settings; the role stops before laying the shim where it is older.

Root management is opt-in:

| Variable                         | Default                           | Meaning                                         |
| -------------------------------- | --------------------------------- | ----------------------------------------------- |
| `rust_cleanup_manage_scan_roots` | `false`                           | Write a `scan.roots` list the service reads.    |
| `rust_cleanup_scan_roots`        | `["~/.lody/repos", "~/Projects"]` | Root expressions written when management is on. |
| `rust_cleanup_config_path`       | XDG config path                   | File the role writes and the service reads.     |
| `rust_cleanup_config_mode`       | `0644`                            | Mode of the managed file.                       |

When `rust_cleanup_manage_scan_roots` is true the role writes only
`scan.roots`, leaving any `[cleanup.*]` retention tables in the same file
untouched, and the service passes `--config` so the sweep reads that file.
Turning management off writes and deletes nothing, so a file the operator owns
stays exactly as it is. The service still resolves the XDG configuration, so
the built-in defaults apply only when that file holds no effective `scan.roots`
list; a list written by an earlier managed run keeps overriding them.

Cargo routing is opt-in:

| Variable                       | Default                                      | Meaning                                              |
| ------------------------------ | -------------------------------------------- | ---------------------------------------------------- |
| `rust_cleanup_lease_cargo`     | `false`                                      | Replace rustup's `cargo` proxy with the lease shim.  |
| `rust_cleanup_lease_launcher`  | `~/.local/bin/rust-cleanup-lease`            | The launcher the pinned package installs.            |
| `rust_cleanup_rustup`          | `~/.cargo/bin/rustup`                        | The rustup binary the private proxy link targets.    |
| `rust_cleanup_cargo_shim_path` | `~/.cargo/bin/cargo`                         | The entry the shim takes over.                       |
| `rust_cleanup_rustup_home`     | `~/.rustup`                                  | Rustup's home, whose self-update mode the role sets. |
| `rust_cleanup_cargo_proxy_dir` | `~/.local/libexec/rust-cleanup/rustup-proxy` | Directory holding the private link named `cargo`.    |

Operators can customize the retention thresholds in
`${XDG_CONFIG_HOME:-$HOME/.config}/rust-cleanup/config.toml`; see the
[rust-cleanup users' guide](https://github.com/leynos/rust-cleanup/blob/main/docs/users-guide.md)
for the schema and precedence. A configured root list replaces the built-in
defaults rather than extending them, so repeat any default that should stay
covered. An unresolved pressure or critical condition exits with status 3 and
is intentionally visible in the user service journal. Treat that as an
emergency capacity warning; it does not replace a separate, hard-bounded
filesystem for disposable build output.
