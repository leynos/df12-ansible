# Migrating to 0.2.0: Pressure-aware Rust cleanup

## What changed

The `rust_cleanup` role installs and enables a user-scoped `rust-cleanup.timer`
and `rust-cleanup.service`. The service now performs one recursive sweep of
`%h/.lody/repos` in a single process, instead of splitting the sweep across
separate invocations, and the default timer cadence changes from 15 minutes to
5 minutes: the default `rust_cleanup_timer_interval` is `5min`, and the unit
schedules `OnActiveSec={{ rust_cleanup_timer_interval }}` and
`OnUnitActiveSec={{ rust_cleanup_timer_interval }}`. The service runs
`rust-cleanup %h/.lody/repos` when that directory exists and keeps its low
priority (`Nice=10`, `IOSchedulingClass=idle`).

The timer no longer uses `OnBootSec` or `Persistent=true`: persistent catch-up
applies only to `OnCalendar` timers. A user-manager restart removes the
service's monotonic activation base, so the previous timer could remain elapsed
without a future deadline.

Provisioning reloads the user manager when either unit changes, restarts a
running timer to rearm its deadline, and starts a stopped timer. Unchanged
provisioning preserves the existing schedule, and check mode makes no changes.

Each sweep is now pressure aware. It discovers every marked target below the
root, groups those targets by backing filesystem, and selects a retention mode
separately for each filesystem from its used capacity:

- Normal mode removes marked targets inactive for more than two hours.
- Pressure mode starts at 80% used, retains targets for ten minutes, and
  remains active until usage falls below 75%.
- Critical mode starts at 95%, uses a two-minute cutoff, and remains active
  until usage falls below 90%.

Within a filesystem the sweep deletes oldest-first, breaking ties on the
canonical target path, and re-reads utilization after each deletion. Pressure
and critical sweeps stop as soon as their recovery watermark is reached, so a
filesystem that recovers early keeps its newer eligible caches. The selected
mode is hysteretic and is persisted per canonical mount point and device
identity in `${XDG_STATE_HOME:-$HOME/.local/state}/rust-cleanup/state.json`. A
malformed state file only emits a warning and is ignored, so the next sweep
derives a mode again.

The pressure-aware policy is configurable from the command line and from a TOML
file:

- `--normal-stale-after`, `--pressure-stale-after`, and
  `--critical-stale-after` set the mode inactivity cutoffs.
- `--pressure-enter-percent`, `--pressure-exit-percent`,
  `--critical-enter-percent`, and `--critical-exit-percent` set the entry and
  recovery watermarks.
- `--config PATH` selects a TOML file, while `--dry-run` (`-n`) and
  `--verbose` (`-v`) control reporting.
- The TOML file uses `[cleanup.normal]`, `[cleanup.pressure]`, and
  `[cleanup.critical]` sections with `stale_after`, `enter_percent`, and
  `exit_percent` keys.

Command-line options override TOML values, and TOML values override the
built-in defaults.

The sweep also serializes overlap with a non-blocking advisory lock at
`$XDG_RUNTIME_DIR/rust-cleanup.lock`, falling back to the private state
directory when `XDG_RUNTIME_DIR` is unset.

## Who is affected

- Hosts that apply the `rust_cleanup` role: the default timer cadence changes
  from 15 minutes to 5 minutes, while the sweep root and service name are
  unchanged, so the visible difference is the per-filesystem mode and the new
  state file.
- Hosts provisioned before this release: no persisted mode state exists until
  the first successful non-dry-run sweep writes
  `${XDG_STATE_HOME:-$HOME/.local/state}/rust-cleanup/state.json`. That absence
  is expected and needs no manual migration; the first pressure-aware sweep
  derives each filesystem's mode from current utilization, and hysteresis
  applies from the following sweep onward.
- Hosts that invoke `rust-cleanup` by hand: the command applies the same
  policy, shares the same persisted state, and takes the same advisory lock as
  the timer.
- Hosts without `%h/.lody/repos`: the service exits without doing work.

## Conservative behaviour

A sweep never deletes what it cannot inspect safely:

- If the Linux process table cannot be read, or any process cannot be
  inspected, the active-build detector reports uncertainty and protects every
  target for that sweep.
- If a target's backing filesystem cannot be identified, the target is
  preserved rather than deleted.
- If a filesystem's usage cannot be measured before planning, every candidate
  on that filesystem is preserved, no deletion is attempted, and the selected
  mode is not persisted; the next sweep derives it again.
- If a post-deletion usage re-read fails, reclamation stops immediately, the
  recovery watermark counts as unreached, and the sweep reports unresolved
  pressure (status 3).

The sweep also protects targets whose newest modification time cannot be read,
targets owned by live Cargo, Rust compiler, linker, Kani, or Verus work, and
targets modified after discovery: the newest modification time is revalidated
immediately before each deletion.

## Operator actions

### Default configuration

No action is required. The role reinstalls the packaged tool only when its
source or metadata changes (or when the installed entrypoint is missing or a
legacy symlink), so a host keeps its previously installed cleaner until the next
`make site` run.

### Configuration file

Retention thresholds live in
`${XDG_CONFIG_HOME:-$HOME/.config}/rust-cleanup/config.toml`. An
`XDG_CONFIG_HOME` override is honoured only when it is a non-empty absolute
path; an empty or relative value falls back to `$HOME/.config`. A missing file
uses the built-in defaults, TOML values override the defaults, and explicit
command-line options override both. Malformed or unsafe thresholds — including
a recovery percentage that is not below its entry percentage — stop the command
before any deletion and exit with status 2. The
[rust-cleanup users' guide](https://github.com/leynos/rust-cleanup/blob/main/docs/users-guide.md)
documents the TOML schema and the full precedence rules.

### Dry run

Run the same sweep by hand before changing retention thresholds:

```bash
rust-cleanup --dry-run --verbose ~/.lody/repos
```

`--dry-run` (or `-n`) reports the selected mode, the exact oldest-first
deletion order, and the count of planned candidates without deleting targets or
writing state; it prints every planned candidate whether or not `--verbose` is
set. `--verbose` (or `-v`) prints each protected target and forces the summary
line, which reports successful deletions only as an aggregate count.

## Programmatic API

The 0.2.0 release removed two names that 0.1.x callers could import from
`rust_cleanup.cleanup`: `is_stale` and `handle_stale_target`. The sweep now
selects a per-filesystem retention mode and derives each mode's inactivity
cutoff, so no fixed staleness window or stale-target handler remains.
`rust_cleanup.cleanup` is now a compatibility facade that preserves the
historical import path, re-exporting only the names listed in `cleanup.py` (in
the `rust-cleanup` package). The facade no longer re-exports `CUTOFF_SECONDS`:
import it from `rust_cleanup` or `rust_cleanup.config`, where it remains
`DEFAULT_CONFIG.normal.stale_after`. The per-mode cutoff is selected by
`rust_cleanup.pressure.mode_cutoff`.

## Exit statuses

- `0` — the sweep completed, or another invocation held the advisory lock and
  no work was done. Lock contention prints
  `rust-cleanup: another invocation already holds the lock`.
- `1` — the root path is missing or is not a directory, or the sweep failed.
- `2` — the configuration is malformed or unsafe; the command stops before any
  deletion.
- `3` — pressure or critical mode remains above its recovery watermark because
  no safe cache could be reclaimed. This is the journal-visible emergency
  signal: treat it as a capacity warning rather than a substitute for placing
  disposable build output on a separate, hard-bounded filesystem.

## Verifying the timer

```bash
systemctl --user status rust-cleanup.timer
systemctl --user show rust-cleanup.timer -p NextElapseUSecMonotonic
journalctl --user -u rust-cleanup.service
rust-cleanup --dry-run --verbose ~/.lody/repos
```

A healthy timer reports a finite `NextElapseUSecMonotonic` value.

## Further reading

- [Users' guide](users-guide.md), section "Rust cache cleanup".
- [rust-cleanup users' guide](https://github.com/leynos/rust-cleanup/blob/main/docs/users-guide.md),
  the TOML schema and precedence rules.
- [Developers' guide](developers-guide.md), section "Rust cleanup
  architecture".
- [CodeGraph daemon migration](migration-0.2.0-codegraph-resident-daemon.md),
  the sibling 0.2.0 migration note.
