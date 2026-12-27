# ADR 0029: Replace rustup's Cargo proxy to hold the build-tree lease

## Status

Accepted on 2026-12-18.

## Context

`rust-cleanup` deletes stale Cargo build trees. A build that is writing into a
tree the cleaner is deleting fails or corrupts the tree, so every Cargo
invocation that can write a managed target directory has to take a shared lease
before Cargo starts, through the `rust-cleanup-lease` launcher. Something has
to put the launcher in front of Cargo for interactive shells, editors, agents
and provisioning alike.

The candidates were to shadow `cargo` on `PATH` with a wrapper, to hook Cargo's
compiler-wrapper interface, or to replace the `cargo` entry in rustup's bin
directory, which is itself only a link to rustup's proxy binary.

## Decision

With `rust_cleanup_lease_cargo` true, the `rust_cleanup` role replaces rustup's
`cargo` entry with a shell shim, by rename, and links rustup's proxy at a
private path the shim calls. It recognizes the proxy by device and inode of the
configured rustup, never by name, and refuses an entry it did not make. Turning
the variable off restores a link to the configured rustup, only over its own
shim. The shim leases any command that can build, runs `--print-units` first,
and falls back to an unleased, journalled run when the launcher refuses or is
missing. The option defaults to off.

`PATH` shadowing and Cargo's compiler-wrapper interface are both rejected.

## Why not shadow it on `PATH`

A wrapper earlier on `PATH` only intercepts callers that look `cargo` up. The
sessions this has to cover put `~/.cargo/bin` first, or call
`~/.cargo/bin/cargo` by absolute path, and the order differs between shells,
editors, systemd units and agent tools. A shadow would sit behind some of them
and in front of others, so the lease would be held unpredictably.

[RFC concurrent build limits](../rfc-concurrent-build-limits.md) rejects a
`PATH` shim for compile admission, and the reasons there are real: absolute
executables, toolchain paths and subprocess integrations bypass it, and the
`PATH` precedence of the `paths` role and the agent settings differ. This
decision is different in two respects:

- The RFC needed to bound every compiler process, including those Cargo starts
  itself, so it had to hook Cargo's documented compiler wrapper interface. The
  lease only has to be taken once, before Cargo starts, by whoever starts a
  build, and Cargo's own children inherit it.
- Replacing the entry at the path rustup installs removes the precedence
  problem for the callers that matter, because there is no second `cargo` to
  come first or last. A shadow can be bypassed by reordering `PATH`; the
  replacement can only be bypassed by naming a toolchain binary.

## Why not Cargo's compiler-wrapper interface

Cargo runs `RUSTC_WRAPPER` once for each compiler invocation, after it has
started. That is too late and too narrow for this lease:

- Cargo reads and writes the target directory before the first compiler runs
  and between compiler runs, so a lease held per invocation leaves gaps in
  which the cleaner could take the tree.
- Running build scripts and test binaries writes there without passing through
  the wrapper, and `rustdoc` is configured separately.
- The wrapper setting holds one program, and compile admission, where enabled,
  already uses it.

## How bypass is handled

A caller that reaches Cargo through rustup's entry cannot avoid the shim by
reordering `PATH`. What remains is a caller that runs a different executable,
or a command the shim cannot lease. The cases the shim sees are never silent:
each build it runs unleased prints a warning and adds one journal line,
including the deliberate `DF12_CARGO_LEASE_BYPASS=1`. A caller that runs
another Cargo, such as a toolchain's own, is not seen at all and is not
journalled. For those builds the lease gives no protection, and only the
cleaner's own process checks apply.

## Known gaps

- A caller that runs a toolchain's own `cargo` (`rustup which cargo`, or the
  `CARGO` variable Cargo sets for its subcommands) skips the shim, and nothing
  records it.
- `cargo binstall` builds nothing when it finds a prebuilt binary. Its
  source-build fallback runs `cargo install` as `$CARGO`, the toolchain's own
  Cargo. Checked against cargo-binstall 1.22.0 with `strace -f -e execve`: the
  inner command was the toolchain's `cargo` with
  `install <crate> --version <v> --force --root <dir>`, and a `cargo` earlier on
  `PATH` was never called. Because `install` honours `build.target-dir` and
  `CARGO_TARGET_DIR`, that build can write a managed tree. The shim therefore
  leases `binstall` itself, so the inner build runs under the lease;
  `binstall --help`, `--version` and `--dry-run` build nothing and stay direct.
- The launcher refuses command shapes whose output directory it cannot resolve.
  The shim runs those unleased with one journal line and a warning. The
  requirement is that the build is not silently unprotected, not that every
  shape is protected.

## Consequences

- The role fails, before changing anything, when the pinned `rust-cleanup`
  package does not provide an executable launcher. In check mode, while the
  pinned install is still pending, that one case passes.
- The pinned package must keep the two launcher calls the shim makes
  (`--print-units -- <proxy> <words>` and `-- <proxy> <words>`) and the
  status-2 refusal contract; see the developers' guide, "The Cargo lease".
- An operator who has put their own program at the Cargo entry keeps it: the
  role refuses to replace it instead of overwriting it.
- Routing is covered by property tests that use an oracle fixed by how each
  command line is generated, and the replace and restore transitions by a
  four-state model, so the routing rule and the entry transitions can be
  audited without reading the shell.

## Addendum: 2026-12-22 (the launcher handles its refusals)

The shim first resolved with `--print-units` and ran Cargo unleased when that
refused. A refusal that appears only when the lease is taken, such as an
unusable registry, passed that check and then stopped the build. Nothing
outside the launcher can close that gap once it execs Cargo, so the launcher's
`--unleased-on-refusal` now does. This addendum supersedes wording above, which
is left as accepted.

- Under "Decision", "runs `--print-units` first, and falls back to an unleased,
  journalled run when the launcher refuses or is missing". Now a refusal is run
  unleased and journalled by the launcher, and a launcher that cannot be used
  is bypassed and journalled by the shim. `--print-units` is replaced by
  `--help`, which still catches a launcher that cannot start or is too old.
- Under "Known gaps", "The shim runs those unleased with one journal line and a
  warning". The launcher now does that for the command shapes it cannot resolve.
- Under "Consequences", the two launcher calls are now `--help`, naming
  `--unleased-on-refusal`, and
  `--unleased-on-refusal <journal> -- <proxy> <words>`; status 2 is no longer
  turned into an unleased run by the shim.

The launcher never runs Cargo while a cleaner holds a tree it can name. Where
it cannot tell whether one does, it exits 2 without starting Cargo, and the
shim passes that status on. A failed `flock` that is not contention is one such
case, `ENOSYS` and `EOPNOTSUPP` included, so the lease registry must be on a
filesystem that supports `flock`; where it does not, every leased command is
refused. The users' guide sets out those cases and what to do:
[When a build exits 2 under the lease](../users-guide.md#when-a-build-exits-2-under-the-lease).

The scheduled sweep also checks the shim's marker line and warns in the user
journal when `rustup self update`, or anything else, has replaced it. It does
not repair the entry: replacing `cargo` stays a provisioning decision.

## Addendum: 2026-12-23 (the lease depends on the compile-admission pin)

On a host that also uses compile admission, the lease now depends on a
`buildlimits` package that includes leynos/buildlimits#131. That fix closes the
lease descriptors in everything the compiler adapters start. Without it, an
adapter that starts an sccache server can hand it the lease, and the server
then keeps the tree from ever being cleaned.

The admission role's default pin satisfies the dependency from
`0c5490aaccd5507548def0f8d5f2af1ca21f8435`. The `rust_cleanup` role does not
check it, because it can run on hosts without compile admission; a site that
overrides the pin has to keep the fix. The decision above is unchanged.

## Addendum: 2026-12-26 (the shim is kept in place)

The previous addendum treated `rustup self update` as the way the shim is lost,
and left the repair to provisioning. That understated the problem. With
rustup's automatic self-update on, its default, `rustup toolchain install` and
`rustup update` look for a newer rustup and recreate the proxies even when
there is none (rustup 1.29, `src/cli/self_update.rs`). On a host that used the
role, a toolchain installed by an ordinary build target removed the shim little
more than an hour after provisioning, and it stayed away for more than a day:
the warning was written before every sweep, and nobody read it. A lease that
any build can switch off, and that only a person reading the journal can switch
back on, does not protect the trees it was chosen to protect.

This supersedes "It does not repair the entry: replacing `cargo` stays a
provisioning decision." The decision to replace `cargo` is still
provisioning's, taken by `rust_cleanup_lease_cargo`; keeping that decision in
force is now the role's job between runs as well.

- While the variable is true, the role sets rustup's `auto-self-update` to
  `disable` with rustup's own command, and restores the earlier mode when the
  variable is false. Rustup is then updated only when somebody asks for it.
- The cleaner's service puts the shim back before a sweep when the entry is the
  configured rustup's proxy, by device and inode, by a staged file and a
  rename. It leaves alone any entry that is not the proxy when it checks, and
  logs one line when it acts, or one naming why it could not. If it cannot, the
  warning stands and the sweep goes on.
- Turning the variable off removes the repair, under the repair's lock, before
  it restores the proxy, so the repair cannot undo the operator.

Between a `rustup self update` and the next sweep that runs, builds are still
unleased. A path unit watching the entry would narrow that window at the cost
of another unit to reason about; it was not needed for the ordinary cause,
which the first measure removes for commands that use the configured rustup
home. A command with another `RUSTUP_HOME` reads that home's mode, `enable`
unless set, and can still replace the entry until the next sweep that runs.

One gap is accepted. The repair asks whether the entry is still rustup's proxy
as its last act before the rename, but a file that another writer puts there
between the two is replaced. The repair's lock orders repairs and switching off
only: rustup and an operator take no lock, and no rename can be made
conditional on what it replaces from a shell script.

The role's own run has the same gap, and had it before this addendum: it
inspects the entry, and only some tasks later lays the shim over it, or renames
rustup's link back. A file put at the entry in between is replaced. So "refuses
an entry it did not make", above, holds for the entry as inspected. The repair
itself never leaves `cargo` missing, but rustup removes the entry for a moment
while it relinks.
