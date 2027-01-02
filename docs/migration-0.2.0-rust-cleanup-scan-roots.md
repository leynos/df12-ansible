# Migrating to 0.2.0: the rust-cleanup pin widens deletion

**Moving the pin widens DELETION to `~/scratch`, `~/worktrees` and `~/work` on
every host whose `rust-cleanup` configuration holds no `scan.roots` list,
whether or not the role manages that configuration.** To keep only the earlier
two roots, set this before running the role:

```yaml
rust_cleanup_manage_scan_roots: true
rust_cleanup_scan_roots:
  - "~/.lody/repos"
  - "~/Projects"
```

A host that leaves management off can instead keep its own list in
`rust-cleanup/config.toml` under the XDG configuration directory:

```toml
[scan]
roots = ["~/.lody/repos", "~/Projects"]
```

## What changed

The role's pinned `rust-cleanup` package moves from commit
`7f6a52076ac5e9f31eeca40f63b44789e7afa0f6` to commit
`0000000000000000000000000000000000000000`. The default of
`rust_cleanup_scan_roots` grows from two entries to five:

| Entry           | Before | After |
| --------------- | ------ | ----- |
| `~/.lody/repos` | yes    | yes   |
| `~/Projects`    | yes    | yes   |
| `~/scratch`     | no     | yes   |
| `~/worktrees`   | no     | yes   |
| `~/work`        | no     | yes   |

The package's own built-in default grows in the same way, so:

- a host with `rust_cleanup_manage_scan_roots: true` and no
  `rust_cleanup_scan_roots` of its own has its list rewritten to five entries;
- a host with management off and no `scan.roots` list sweeps five roots,
  because the new package does; and
- a host that sets `rust_cleanup_scan_roots`, or keeps its own `scan.roots`
  list, sweeps what it did before. A list left by an earlier managed run stays
  in force. A list written to a custom `rust_cleanup_config_path` is not read
  once management is off.

An entry whose directory does not exist is reported and skipped. After the next
run of the service, check the two `Scan roots` lines:

```bash
journalctl --user -u rust-cleanup.service -n 50
```

The role's variables, units and timer are otherwise unchanged. Its command
lines, and the one configuration key it writes, are accepted by the new package.

## Before upgrading

Preview with the new package, as the user the service runs as. A dry run
deletes nothing:

```bash
uvx --python 3.14 --from \
  git+https://github.com/leynos/rust-cleanup@0000000000000000000000000000000000000000 \
  rust-cleanup --dry-run --verbose
```

Add `--config PATH` on a managed host, and remember that a managed list is only
rewritten when the role runs. Move any output that must be kept out of the scan
roots.

## The sweep can delete what it used to keep

- **Partly cleaned trees in Cargo's per-unit build layout** are now read, and
  can be deleted under the usual retention ages if Git ignores the directory
  and tracks nothing in it. _Do:_ preview, as above.
- **A directory removed while the scan runs** no longer abandons the sweep, so
  it can delete on a run that the old package gave up. _Do:_ nothing.
- **A build caught in the middle of exiting** no longer makes the whole process
  snapshot uncertain, which kept every target for that pass. _Do:_ nothing.
- **A stopped removal** is finished by a later sweep whatever the disk pressure
  or age. Held content sits in `.rust-cleanup-removing-*` directories inside
  the target. _Do:_ nothing; do not create or edit those directories.

## The sweep can now refuse or keep where it used to delete

The reasons and warnings in this table are new. The last column says what to do
if one appears.

| What is kept or refused                                                               | Reported as                                        | What to do                                                |
| ------------------------------------------------------------------------------------- | -------------------------------------------------- | --------------------------------------------------------- |
| A directory with something mounted at or below it                                     | `mount-point`, or `mount-unknown`                  | Unmount it if it should go. Mount nothing during a sweep. |
| A built-in default that leads to the home directory or above it                       | `unsafe-default`                                   | Replace the link, or name the intended roots.             |
| A root, or a parent, that becomes a link or goes away during the sweep; exit status 1 | `redirected`, `parent-linked` or `missing` warning | Restore it, or name the new path.                         |
| A root that cannot be inspected during the sweep; exit status 1                       | `uninspectable` warning                            | Restore access.                                           |
| A per-unit `build` directory holding something Cargo would not put there              | `fallback-unrecognized-unit`                       | Delete it by hand if it is disposable.                    |
| A stopped removal whose marker cannot be read; exit status 1                          | failed discovery                                   | Make the directory readable.                              |
| A tree with supervised-custody links                                                  | `lease-custody-pending`                            | Only after trialling custody: follow the upstream guide.  |

## Exit statuses and output

The statuses are still 0, 1, 2 and 3, where 3 means that disk pressure remains.
A duration too large to convert, and an integer too long to read in the
configuration file, are now configuration errors with status 2.

- Standard error gains two `Scan roots` lines and one warning for each root not
  completely walked. File names that cannot be printed are shown with backslash
  escapes. _Do:_ update anything that parses the journal text.
- Options must be spelled in full; `--dry` is no longer `--dry-run`. _Do:_ check
  any unit drop-in or script of your own. The role passes only `--config`.

## Configuration

The role writes only `scan.roots`. Your own settings are still read.

- Durations may now use `d` for days.
- A `[cleanup.artefacts]` table and `--artefacts`, `--no-artefacts` and
  `--artefact-stale-after` are accepted. **Artefact removal is on by default
  (`enabled = true`, `stale_after = "2d"`) but has no effect in this release.**
  A later release will act on it unless it is turned off. _Do:_ nothing now; to
  opt out in advance, set `enabled = false` after upgrading.

**Before returning to the old pin,** remove any `[cleanup.artefacts]` table and
any `d` duration: the old package exits with status 2 on either, and then
sweeps nothing.

## Build-tree leases

Supervised lease custody is off by default. It is used only with
`rust-cleanup-lease --lease-handoff v1`, which the role does not pass, and is
experimental upstream. _Do:_ nothing; leave it off.

For hosts with `rust_cleanup_lease_cargo: true`:

- A build with `--config` is now leased on its named output directories instead
  of being refused and run without a lease. _Do:_ nothing.
- A short option before the subcommand that the launcher does not know is now
  refused by the launcher, which runs it unleased and records it in
  `unleased-cargo.log`. _Do:_ watch that log after the upgrade.
- Commands that compile nothing, such as `cargo --version`, now start outside a
  workspace with no lease and no refusal. _Do:_ nothing.

## Metrics

Only hosts that set `RUST_CLEANUP_STATSD_ENDPOINT` are affected. No name is
removed. The new events are `root_selection`, `evidence_read`, `git_query` and
`sidecar_publication`. New counters cover root coverage (`requested_roots`,
`scanned_roots`, `failed_roots`, `root_missing`, `root_uninspectable` and
others), scan failures (`vanished`, `failed_denied`, `failed_io` and others),
stopped removals (`holdings`), process inspection and supervised custody. _Do:_
replace your `statsd_exporter` mapping with [the upstream mapping][mapping] at
the pinned commit.

## Dependencies and files

- The package now depends on Cyclopts, which brings `attrs`,
  `docstring-parser`, `rich`, `rich-rst`, `markdown-it-py`, `mdurl` and
  `pygments`. The install fetches them from the host's package index. _Do:_
  make sure the host can reach it. Python 3.14 is still the requirement.
- The state, lock and lease files stay where they were. The new files are the
  holding directories above.

The [upstream users' guide][guide] at the pinned commit describes each
behaviour.

[guide]: https://github.com/leynos/rust-cleanup/blob/0000000000000000000000000000000000000000/docs/users-guide.md
[mapping]: https://github.com/leynos/rust-cleanup/blob/0000000000000000000000000000000000000000/examples/statsd_exporter/mapping.yml
