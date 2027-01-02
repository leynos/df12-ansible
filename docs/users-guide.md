# Users' Guide

This repository provisions development hosts with the tools and agent
configuration used by the owner account. The main entrypoint is the Ansible
site playbook:

```bash
make site
```

Use `make check` when a dry run is needed before changing a host.

`make site` and `make check` come from `site.mk`, the private half of the
Makefile. A tree without that file, such as the public export, still provides
every gate (`make lint`, `make test`, `make ansible-lint` and the rest) and
points `make ansible-lint` at the example playbook in `examples/`. Copy
`examples/site.yml`, `examples/inventory.ini.example` and
`examples/group_vars/all.yml` to start a site of your own.

In evidence and examples, "the reference host" means the 24-CPU build host on
which the behaviour was first observed. Nothing in the roles depends on it.

Both commands first install the pinned `ansible/requirements.yml` collections
through the existing `molecule-dependencies` preflight. The site playbook
searches the in-tree collections first, then `~/.ansible/collections` and
`/usr/share/ansible/collections`, so it can resolve `ansible.posix.sysctl` on a
fresh controller. The preflight explicitly installs into
`~/.ansible/collections`, even when the controller's Ansible configuration
selects another collection directory.

For existing controllers and hosts, follow the
[inotify provisioning migration guide](migration-inotify-provisioning.md).

## Scope and assumptions

This repository provisions one owner account per managed host. The site
playbook, its roles, and the credential files they create assume that
`owner_user` is the only user whose home directory the playbook manages.

- Credential files, including `~/.coderabbit/auth.json`, are created under the
  owner user's home directory and are readable only by that user.
- Running the playbook for more than one user on the same host is not
  supported. Roles that write shared paths, such as `~/.local/bin`, can race or
  overwrite each other's files.
- Concurrent playbook runs against the same host and user are not supported
  unless a role documents its own locking. Run provisioning serially per host
  and user.

## Role inputs and site variables

Each `df12.workstation` role reads only variables that carry its own name as a
prefix, such as `cursor_cli_user` or `node_packages_install_puppeteer`, and
declares them in its `meta/argument_specs.yml`.
`ansible/group_vars/all/main.yml` maps the owner account (`owner_user`,
`owner_home`), the `dev_env_*` feature flags and the vaulted credentials onto
those names, so setting a site variable keeps working as before. The
developers' guide lists each mapping under "Role Inputs Set by the Site".

Three site variables changed name when the roles were decoupled. Rename any
override you keep in your own inventory:

- `dev_env_authorized_ssh_keys` is now `user_authorized_keys`.
- The play variable `systemd_user` is now `user_linger_user`, set in
  `group_vars` from `owner_user`.
- `coderabbit_cli_api_key` is now the only variable the `coderabbit_cli` role
  reads for authentication. The site still fills it from the host's entry in
  `coderabbit_api_keys`, so the vaulted mapping does not change.

## Rust cache cleanup

The `rust_cleanup` role installs the public `rust-cleanup` tool and runs one
user-scoped sweep every five minutes from a systemd user timer. This section
covers the role. The tool itself is documented in the
[rust-cleanup users' guide][rust-cleanup-guide]: command-line usage, scan
roots, build-output discovery, normal, pressure, and critical retention, the
state file, the advisory lock, exit statuses, and the Python API.

The role installs the tool from its own repository at one pinned commit, so
nothing is copied from this repository to the host:

| Variable                          | Default                                  | Meaning                                       |
| --------------------------------- | ---------------------------------------- | --------------------------------------------- |
| `rust_cleanup_package_repository` | `https://github.com/leynos/rust-cleanup` | Git repository the package is installed from. |
| `rust_cleanup_package_rev`        | the commit in `defaults/main.yml`        | The one commit that is installed.             |

`rust_cleanup_package_rev` must be a full 40-digit lower-case commit. The role
refuses a branch, a tag or an abbreviated commit before it changes the host,
because those would move under it. The tool needs Python 3.14, which `uv`
fetches for the tool's own environment, and installing from Git needs `git` on
the host. The role reads `uv`'s receipt for the installed tool to decide
whether to install, so a run with nothing to change changes nothing, and check
mode reports the install without making it. To adopt a newer release, set
`rust_cleanup_package_rev` to its commit, run the site, and confirm the install
reports a change once and then none. The install runs before the service and
timer are touched, so a failed install leaves the previous command and units in
place.

The service passes no positional root, so each sweep resolves its own roots
from the tool's configuration file or built-in defaults. It keeps the state
file and invocation lock that the tool guide describes, so a manual
`rust-cleanup` run shares policy history with the timer and cannot race it. Run
the same sweep by hand with `rust-cleanup --dry-run --verbose`; the tool guide
explains the report.

At the pinned commit, a sweep can also delete partially cleaned Cargo output in
a directory that Git ignores. The
[partial-output migration note](migration-0.2.0-rust-cleanup-partial-output.md)
gives the conditions, how to change the retention ages, and the new settings
and state files. Deleting a build tree descends into a filesystem mounted
inside it, so mount nothing inside a build output directory.

The timer's first deadline and recurring interval both use
`rust_cleanup_timer_interval`, which defaults to `5min`: the unit sets
`OnActiveSec` and `OnUnitActiveSec` to that value. Persistent catch-up applies
only to `OnCalendar` timers. A user-manager restart removes the service's
monotonic activation base, so the old timer could remain elapsed without a
future deadline.

### Run Cargo under the build-tree lease

A build that waits behind compile admission leaves its target directory idle,
and the cleaner's inactivity cutoff cannot tell that tree from an abandoned
one. The pinned package therefore ships `rust-cleanup-lease`, which holds a
shared lease on a build's output trees for as long as the build runs; the
cleaner takes the matching exclusive lease before it deletes and skips a leased
tree. Set `rust_cleanup_lease_cargo: true` to run every managed Cargo build
under it. It is off by default: the tool guide asks for one rehearsed workload
before coverage widens. On a host that also uses compile admission, provision a
`buildlimits` pin that includes leynos/buildlimits#131 first, as the role's
default does: an older adapter can hand the lease to an sccache server, which
then keeps the tree from ever being cleaned.

| Variable                       | Default                                      | Meaning                                                     |
| ------------------------------ | -------------------------------------------- | ----------------------------------------------------------- |
| `rust_cleanup_lease_cargo`     | `false`                                      | Replace rustup's `cargo` proxy with the lease shim.         |
| `rust_cleanup_lease_launcher`  | `~/.local/bin/rust-cleanup-lease`            | The launcher the pinned package installs.                   |
| `rust_cleanup_rustup`          | `~/.cargo/bin/rustup`                        | The rustup binary the private proxy link points at.         |
| `rust_cleanup_cargo_shim_path` | `~/.cargo/bin/cargo`                         | The entry the shim takes over.                              |
| `rust_cleanup_rustup_home`     | `~/.rustup`                                  | Where rustup keeps the settings the role changes.           |
| `rust_cleanup_cargo_proxy_dir` | `~/.local/libexec/rust-cleanup/rustup-proxy` | Directory holding the private link named `cargo` to rustup. |

The shim is `~/.cargo/bin/cargo` itself, so `PATH` order cannot bypass it:
agent sessions often put `~/.cargo/bin` ahead of `~/.local/bin`. It runs
rustup's proxy through a private symlink named `cargo` that points at rustup;
rustup picks the proxy from that name, so toolchain selection
(`cargo +nightly`) and the other proxies behave as before. The role writes the
shim by renaming it into place, so a `cargo` that is a hard link of rustup is
replaced by name and rustup itself is never rewritten. It checks, before
changing anything, that the launcher and rustup exist and that the current
`cargo` is rustup's proxy or its own shim. The proxy is a symlink or hard link
that resolves to the very file `rust_cleanup_rustup` names (same device and
inode); a link to some other program, even one called `rustup`, is not. The
role refuses any other file it finds there and stops with a message saying so.
It inspects the entry first and writes later, so a file that somebody else puts
at the entry in between is replaced. Setting the variable back to `false`
restores rustup's proxy, again only over the shim it wrote, as a link to
`rust_cleanup_rustup`: the relative link `rustup` when rustup sits beside the
entry, an absolute link otherwise.

Rustup owns the `cargo` entry and puts its own proxy back over the shim when it
updates itself. That is not only `rustup self update`: with rustup's automatic
self-update on, which is its default, every `rustup toolchain install` and
`rustup update` looks for a newer rustup and then recreates the proxies even
when there is none. A build script or a `make` target that installs a toolchain
is enough, and builds then run without a lease. (Rustup skips this when `CI` is
set or with `--no-self-update`.)

So while `rust_cleanup_lease_cargo` is true the role:

- sets rustup's `auto-self-update` to `disable` with rustup's own command,
  `rustup set auto-self-update disable`, before it installs the shim. It first
  records the earlier mode in
  `~/.local/libexec/rust-cleanup/auto-self-update.before`. Under that rustup
  home, installing a toolchain no longer updates rustup as a side effect;
  `rustup self update` updates it on demand;
- has `rust-cleanup.service` put the shim back before each sweep, when, and only
  when, the `cargo` entry is the configured rustup's proxy (the same file, by
  device and inode). The new shim is staged beside the entry and renamed over
  it, so the repair itself never leaves `cargo` missing. An entry that is not
  the proxy when the repair checks it is left alone, but one put there between
  that check and the rename is replaced. Rustup, for its part, removes the
  entry for a moment while it relinks.

After `rustup self update`, or anything else that restores the proxy, builds
are unleased until the next sweep that runs. The timer asks for one every
`rust_cleanup_timer_interval`, but a sweep still running, a stopped timer or a
user manager that is not running puts it off. To close that window sooner,
rerun provisioning, or have a sweep run the repair. A start request made while
a sweep is already running joins that run, which is past its repair step, so
wait for it to end first:

```bash
while [ "$(systemctl --user is-active rust-cleanup.service)" = activating ]; do
  sleep 30
done
systemctl --user start rust-cleanup.service
grep -xF '# rust-cleanup-lease cargo shim: managed by Ansible, do not edit' \
  ~/.cargo/bin/cargo
```

`~/.cargo/bin/cargo` is the default entry. If `rust_cleanup_cargo_shim_path`
names another one, check that path instead.

The start command returns when that sweep has finished. `grep` prints the
marker line when the shim is back, and prints nothing and fails when the entry
is anything else. Make that check: the service ignores a failed repair, so a
successful start proves nothing.

The service logs one line at warning priority when it has put the shim back:

```text
rust-cleanup: restored the cargo lease shim at <path>: rustup had put its proxy back
```

A repair that cannot do its work names the cause:

```text
rust-cleanup: cargo lease shim not restored at <path>: the repair could not get its lock <lock>
rust-cleanup: nothing restored at <path>: the shim copy <copy> is gone, as when leasing is switched off
```

The first is a warning: something else held the lock for 60 seconds, and the
next sweep tries again. The second is information only. It is normal while
leasing is being switched off; if the copy was lost some other way, the
service's next check warns that builds run without a lease.

`rust_cleanup_rustup_home` must equal the `RUSTUP_HOME` that builds use
(rustup's default is `~/.rustup`). The role sets the mode in that directory, so
a build that uses another reads other settings, and its toolchain installs
still remove the shim. The same holds for a single build or toolchain install
with a temporary `RUSTUP_HOME`: that home has its own mode, `enable` unless
set, so the command can replace the entry. The next sweep that runs repairs it,
and `--no-self-update` on that command avoids it.

The role reads the mode as TOML with the host's `python3`, which needs Python
3.11 or newer. A settings file it cannot parse stops the role, naming the file,
before the shim is laid. A mode somebody sets while leasing is on lasts until
the next run of the role, which sets `disable` again and records the newer mode
as the one to restore. For example: `check-only` is set, the role runs
(`disable`), and switching leasing off later restores `check-only`.

Setting the variable to `false` removes the repair before it restores rustup's
proxy, so a sweep cannot put the shim back afterwards. It also restores the
earlier `auto-self-update` mode (`enable` where rustup had none stored). A mode
other than `disable` that somebody set in the meantime is kept.

Hosts that already lease should read the
[Cargo lease migration note](migration-0.2.0-rust-cleanup-cargo-lease.md)
before upgrading.

Left unset, nothing changes: the variable is `false`, so an upgrade neither
touches `cargo` nor writes the shim. A host that does not use rustup, or whose
`cargo` is some other program, is left alone and the role stops with the
message above if the variable is turned on there. In check mode on a host that
has never had the pinned package, the launcher does not exist yet, so the dry
run does not require it; a real run and a dry run on a host with the package
installed both do.

How a command is run:

- Commands that cannot write a managed tree (`--version`, `metadata`,
  `install --list`, `uninstall`, `binstall --help`, `new`, `tree`, `fmt` and
  similar) go straight to rustup's proxy, so editors and provisioning never pay
  for the launcher. `cargo install` otherwise compiles into a target directory
  (`--target-dir`, `build.target-dir` or `CARGO_TARGET_DIR`), so it is leased
  like a build; run outside a project with no target directory, it falls back
  to an unleased, journalled run. `cargo binstall` is leased for the same
  reason: when no prebuilt binary exists it runs `cargo install` from source as
  the toolchain's own Cargo, which does not pass through the shim, so only a
  lease taken on `binstall` itself covers that build.
- Every other command, including third-party subcommands such as `nextest`,
  takes the shared lease before Cargo starts, so before any compiler wrapper
  queues for admission, and holds it through compilation and supervised tests.
  Waiting for a cleaner that holds the tree is the launcher's own behaviour,
  not a refusal. The launcher then becomes Cargo, so a signal sent to `cargo`
  reaches Cargo and the exit status is Cargo's own.
- The launcher refuses command shapes whose output directory it cannot
  resolve (`--config`, a Cargo `[alias]`, an unsupported wrapper, or no
  manifest and no target directory), and refuses when its lease registry is
  unusable, the output settings change while it waits, or it cannot pass the
  lease on. The shim asks it to run Cargo anyway (`--unleased-on-refusal`), so
  such a build runs, except in the cases under
  [When a build exits 2 under the lease](#when-a-build-exits-2-under-the-lease).
  The launcher still waits for a cleaner that holds a tree it can name, and
  Cargo inherits the locks the launcher took on those trees. The cleaner's
  existing process and Cargo-lock checks still apply, and an unleased run is
  never silent: the launcher prints its reason and
  `starting the workload without a lease (<class>)` on standard error and
  appends one `refused` line to
  `$XDG_STATE_HOME/rust-cleanup/unleased-cargo.log` (default
  `~/.local/state/rust-cleanup/unleased-cargo.log`).
- A launcher that is missing, does not start, or is too old to know
  `--unleased-on-refusal` is handled by the shim itself, and so is a missing
  proxy. It prints
  `cargo: running without a build-tree lease (<kind>): <reason>` and records
  the kind `launcher-missing`, `launcher-failed` or `proxy-missing`. A launcher
  that starts and then crashes for another reason stops the build with its own
  error.
- `DF12_CARGO_LEASE_BYPASS=1` skips the lease on purpose, with the same warning
  and journal line.

The journal holds one line per unleased run
(`<time> kind=<kind> pid=<pid> detail=<reason>`, with `class=<class>` before
`detail=` on a `refused` line). It holds no command line or environment; a
reason can name a path or a Cargo alias. The shim rotates it once at 64 KiB.
The kinds are `refused`, `launcher-failed`, `launcher-missing`, `proxy-missing`
and `bypass`. The classes are the launcher's: `unresolved`,
`registry-unavailable`, `environment-changed` and `descriptor-handoff`. Count
the runs that fell back to no lease, and then every unleased run, from the
journal's directory; compare either count with the number of leased builds in
the cleaner's receipts when rehearsing:

```bash
cd "${XDG_STATE_HOME:-$HOME/.local/state}/rust-cleanup"
cat unleased-cargo.log* | grep -c '^[^ ]* kind=refused '
cat unleased-cargo.log* | wc -l
```

If the journal cannot be written (an unwritable state directory, for example),
the shim still runs Cargo and prints
`cargo: could not record this run in <journal path>` on standard error, so a
run that is missing from the count is visible.

Limits to know about:

- A build that names Cargo by another path (`rustup run`, a toolchain's own
  `cargo` binary) bypasses the shim, as does a child that Cargo started through
  `$CARGO`; the latter is already inside a leased build.
- `rustup self update` re-creates rustup's proxies and removes the shim, and so
  do toolchain installs if `auto-self-update` is turned back on or if they run
  with another `RUSTUP_HOME`. The next sweep that runs restores it, as above,
  and check mode reports the drift as a change until then.
- Stopping `cargo` does not stop the processes it started, such as a build
  script. They keep the lease until they end.
- The lease descriptors are inherited by everything the build starts. A process
  that outlives the build while still holding them, such as a compiler cache
  server started by the build itself, would pin the lease. Rehearse with the
  cache server that production uses before enabling the variable on a host.

While `rust_cleanup_lease_cargo` is true, `rust-cleanup.service` also checks,
after any repair and before each sweep, that the Cargo entry carries the shim's
marker line. When it does not, because the entry is not rustup's proxy or the
repair failed, the service logs this line at warning priority and sweeps as
usual:

```text
rust-cleanup: WARNING: cargo lease shim replaced at <path>: builds run without a lease; rerun provisioning
```

Here `<path>` is the value of `rust_cleanup_cargo_shim_path`. Find the warning
with `journalctl -p warning -g 'lease shim replaced'`. Do not filter by unit,
because a line from a process that has already exited may not be attributed to
its unit, and leave out `--user`, which finds nothing when the journal is kept
only in memory; an account that may not read that journal needs `sudo`.

When either unit changes, provisioning reloads the user manager and restarts a
running timer to rearm it; it starts the timer if it is stopped. Provisioning
with unchanged units preserves the existing schedule, and check mode makes no
changes. To verify the next deadline, run
`systemctl --user show rust-cleanup.timer -p NextElapseUSecMonotonic`; a
healthy timer reports a finite value.

The role refuses, before it changes anything, an entry point, configuration
path or Cargo shim path that the cleaner's service unit cannot carry: one that
holds a control character other than tab, or a Unicode noncharacter.

The role manages the scan-root list only when asked to. Its
`rust_cleanup_manage_scan_roots` default is `false`, which leaves an
operator-owned file exactly as it is. Setting it to `true` writes `scan.roots`
from `rust_cleanup_scan_roots` into `rust_cleanup_config_path`, leaving any
`[cleanup.*]` retention tables in the same file untouched, and has the service
pass `--config`. The shipped root list is `["~/.lody/repos", "~/Projects"]`.
The scan-root rules and retention settings in the same file belong to the tool.
Managing the list needs the `tomlkit` package for the host's Python
(`python3-tomlkit`, from EPEL on Rocky Linux); the role does not install it.

Operators upgrading an existing host should read the
[Rust cleanup migration notes](migration-0.2.0-rust-cleanup-pressure-aware.md).
A host that still has the earlier copy of the package, staged under
`~/.local/src/rust-cleanup`, is upgraded on the first run after the change: the
role installs the pinned tool, replaces the command, and removes the copied
tree. The role no longer has a `rust_cleanup_source_dir` variable; delete any
override of it from your inventory.

[rust-cleanup-guide]: https://github.com/leynos/rust-cleanup/blob/main/docs/users-guide.md

#### When a build exits 2 under the lease

A missing lease does not stop a build, with one exception. The launcher runs
Cargo unleased only when it can tell that no cleaner holds the trees it is able
to name. When it cannot tell, it does not start Cargo: it exits 2 with a line
on standard error that begins `rust-cleanup-lease: refusing to start:` and
gives the reason. Cargo itself can also exit 2, so go by that line. A refused
build is not journalled, because nothing ran. The cases are:

- the launcher has run out of file descriptors or lock records, meets an I/O
  error, or meets another error it cannot explain while finding or locking the
  trees;
- `flock` fails for any reason but another holder, including `ENOSYS` and
  `EOPNOTSUPP`, which a seccomp filter can report while a cleaner outside it
  holds the lock;
- it holds locks that it cannot pass on to Cargo;
- the output settings keep changing while it locks the trees.

The lease registry is under `$XDG_STATE_HOME/rust-cleanup` and must be on a
filesystem that supports `flock`. Where it does not, every command that takes
the lease is refused, on every run, until the registry is moved.

Read the line and fix the cause it names: close processes or raise the
descriptor limit (`ulimit -n`), check the disk and the
`$XDG_STATE_HOME/rust-cleanup` directory, or stop whatever keeps rewriting the
Cargo configuration. Then run the build again.

A build run with `DF12_CARGO_LEASE_BYPASS=1` gets through before the cause is
fixed. It takes no lock and does not wait for the cleaner, so the cleaner may
delete the tree while Cargo writes it, which is the failure the lease exists to
prevent. Stop the timer for as long as the build runs, wait for any sweep that
has already started, and start the timer again only if it was running:

```sh
timer=$(systemctl --user is-active rust-cleanup.timer)
systemctl --user stop rust-cleanup.timer
while systemctl --user is-active rust-cleanup.service | grep -qxE 'activating|deactivating'; do
    sleep 5
done
DF12_CARGO_LEASE_BYPASS=1 cargo build
if [ "$timer" = active ]; then systemctl --user start rust-cleanup.timer; fi
```

A sweep in progress reports `activating`, not `active`. A sweep started by hand
is not covered by these commands. Do not set the variable in a shell profile or
a service unit.

A directory that only `--config` or a Cargo alias redirects cannot be named, so
the launcher neither locks it nor waits for a cleaner that holds it.

## Playbook Output

The site playbook uses Ansible's default stdout callback with YAML result
formatting. This keeps `make site` and `make check` output readable on current
ansible-core releases without depending on the removed `community.general.yaml`
callback.

The site playbook also relies on the checked-in `ansible/site.cfg` enabling
native Jinja types. That file repeats the public `ansible/ansible.cfg` and adds
the inventory and the vault password file, because Ansible has no include
directive; the public file serves a checkout with no site. On ansible-core
2.18, the last release where the setting changes templating, a site role
wrapper otherwise converts templated integer settings such as
`build_limits_nofile_limit` into strings, and collection role validation
rejects them before anything is installed. Keep `jinja2_native = True` in both
files, and run the site with `ANSIBLE_CONFIG` pointing at `ansible/site.cfg`:
both `make site` and `make check` already do. Later ansible-core releases
always use native template types and ignore the setting.

## Agent Configuration

The `agent_tools` and `sccache_user` roles configure user-scoped agent files
under the owner user's home directory.

### Shared path modes

The goose, DeepSeek-TUI and `agent_tools` roles create skills directories with
mode `0700`, and `agent_tools` and `sccache_user` both install
`~/.local/bin/notdeadyet` with mode `0700`. Each writer of a path uses the same
mode, so whichever roles run, and in whichever order, a repeated run changes
neither. Earlier releases left the `agent_tools` skills directories and the
`sccache_user` copy of `notdeadyet` at `0755`; the next run tightens them once.
Only the owner reads or runs either. See the
[migration note](migration-0.2.0-shared-path-modes.md).

Each role copies `notdeadyet` from its own setting for the
`agent-helper-scripts` checkout, so a site that moves the `agent_tools`
checkout sets both `agent_tools_repos.agent_helper` and
`sccache_user_agent_helper_checkout` to the new directory. Otherwise the two
roles replace each other's copy on every run.

### Concurrent configuration updates

Lock-aware JSON and TOML configuration modules use a sibling `.lock` file to
coordinate cooperative writers on the same host, including across atomic file
replacement. The lock does not protect NFS-backed files across hosts or writers
that ignore it. Independent playbooks and non-cooperative processes need their
own coordination where the lock does not apply.

Outside check mode, a present-state operation creates the parent directory and
a persistent sibling `.lock` file even when the managed configuration is
already in the requested state. An absent-state operation whose parent
directory is missing reports no change and leaves the filesystem untouched.
Transactions that can still publish paired files or explicit global hook
options create the parent and lock because they may write despite the absent
state. When the parent exists, absent-state operations still take the lock
because the configuration may contain data to remove. In a project directory
the lock file can appear as an untracked file. Normal runs need permission to
create the lock file or write to the existing one; a permission failure is
reported even for a configuration no-op. A failure to release the lock is
reported as a task failure rather than as a successful change. The changed
result reports configuration changes, not creation of the lock file. Check mode
does not create a directory or lock file.

Lock transactions also emit bounded `file_lock` log events: a start event, a
`wait-started` marker when an acquisition begins blocking, a span recording the
outcome and durations, and a finish event that increments one `lock_<outcome>`
counter. The events share a correlation id and omit the path and error text;
failures appear in the separate `file_lock_failed` log.

The
[0.2.0 advisory-locking migration notes](migration-0.2.0-config-advisory-locking.md)
list the operator-visible consequences and the limits of the lock.

The `agent_tools` role clones `agent-helper-scripts` during deployment. Helper
commands such as `get-pr`, `get-project`, `markdownlint`, `mdformat-all` and
`notdeadyet` are installed from that checkout into `~/.local/bin`.
Repository-sourced skills are installed by the collection's per-agent Ansible
modules, which cache upstream repositories and publish complete skill packs.
This includes the `agent-browser` skill from its upstream repository.

The role passes repository URL lists to each eligible agent in the
`agent_tools_agents` catalogue. By default, that catalogue covers Codex
(`~/.agents/skills`), Claude Code (`~/.claude/skills`), Cursor
(`~/.cursor/skills`), Factory Droid (`~/.factory/skills`), and goose
(`~/.agents/skills`). Its `enabled` and optional `copy_allowed` guards control
publication. A catalogue entry can override `skill_repositories`; otherwise it
uses `agent_tools_skill_repositories` (empty in the role, assigned by the site
in `ansible/group_vars/all/agent_tools.yml`). Codex and goose share
`~/.agents/skills`, and the role coordinates their ownership only when both are
eligible, their destination paths match after `normpath`, and their effective
repository lists are identical. The role does not normalize URLs for this
consent check; the repository modules own URL normalization and real-path
destination locking.

Codex previously installed skills to `~/.codex/skills`; hosts provisioned
before that move retain a stale copy there. The role does not clean it up.
After confirming the packs are present under `~/.agents/skills`, review
`~/.codex/skills` and remove only stale packs; preserve operator-owned skills.
Only the skills subdirectory moved: `~/.codex` remains in use for `AGENTS.md`,
`config.toml`, the `agents/` subagent directory, MCP server configuration, and
hooks.

DeepSeek-TUI receives only the `agent-browser` repository pack through
`agent_tools`, under `~/.deepseek/skills`. Its other curated skills remain the
responsibility of the DeepSeek-TUI collection role or individual-skill API.

### Retired and untracked skills

The repository modules remove a pack that leaves its repository only when their
ownership manifest tracks it. A pack installed before that manifest existed
stays behind. List such packs in `agent_tools_retired_skills` to have them
removed from each eligible agent's skills directory and from
`~/.deepseek/skills`. The repository modules run first and prune the packs
their manifest owns; the retirement step then removes only listed packs that no
manifest owns:

```yaml
agent_tools_retired_skills:
  - name: old-skill
    trees:
      - 0123456789abcdef0123456789abcdef01234567
agent_tools_report_untracked_skills: true
```

Each value in `trees` is the Git tree ID of the pack as it was published, which
`git rev-parse <commit>:skills/old-skill` prints in the source repository, or
`<commit>:skill/old-skill` where the repository uses the singular directory.
List one for every version that may be installed. A directory is removed only
when its tree ID is listed and no manifest tracks it. As in Git, the only file
permission that counts as a change is whether the owner may execute the file.
An edited copy, a handwritten skill of the same name, a directory with extra
content, a pack that cannot be read in full, one holding a read-only directory
and a symlink are left in place and named in the play output. Each pack is
checked again after it is moved aside, and put back if it changed.

`agent_tools_report_untracked_skills` also lists every skill that no manifest
tracks: each directory that holds a `SKILL.md`, or in which that file cannot be
checked. Names that start with a dot are not listed. It removes nothing,
because some skills are installed by hand. Both variables are off by default.

When upgrading an existing host, follow the
[0.2.0 agent and Python tools migration notes](migration-0.2.0-agent-tools-skills.md)
for the repository-module skill migration, legacy checkout and Codex directory
review, repository-list overrides, PyPI tool migration, manual-page links, and
user-systemd environment.

- `agent_tools_clone_remote_repos` controls whether the role clones
  `agent-helper-scripts` for helper executables and the subagent manifest.
  Repository skill modules fetch their own sources into the managed user's
  cache, independently of this flag.
- `agent_tools_run_runtime_config` is the shared gate for runtime configuration.
  It gates MCP servers for Codex, Claude Code, and Cursor, plus hooks,
  subagents for Codex and Claude Code, and the
  [subagent scripts](#subagent-scripts). It also gates the Codex goals feature
  toggle, `context_pack` download/install/report and its runtime support
  directories (installation also requires `agent_tools_install_context_pack`),
  Playwright wrapper mount directories, and goose extension, quality-gate
  plugin, and subagent recipe configuration. goose model-provider secrets and
  configuration additionally require `agent_tools_goose_models_enabled`.
  Factory Droid subagents, hooks, MCP servers, and custom models require the
  Droid request, the shared runtime gate, and
  `agent_tools_configure_factory_droid_runtime`. Factory Droid directory and
  instruction provisioning, plus some installation tasks, use the request and
  configure flags without the shared runtime gate. This variable therefore does
  not disable every Factory Droid task.
- `agent_tools_install_context_pack` defaults to `true` and gates the
  networked download and installation of the pinned `context_pack` installer.
- `agent_tools_configure_codex_features` defaults to `true` and gates the
  Codex feature-toggle tasks.
- `agent_tools_codex_project_doc_max_bytes` sets how many bytes of a project's
  `AGENTS.md` files Codex reads before it cuts them off
  (`project_doc_max_bytes`). It defaults to `0`, which leaves the setting
  alone; Codex's own limit is 32768. Set a larger number, such as `65536`, when
  Codex reports that it loaded only part of a project's instructions. See the
  [migration note](migration-0.2.0-codex-project-doc-budget.md).
- `agent_tools_configure_factory_droid_runtime` is an additional Factory Droid
  setup gate alongside the site-level request flags. Subagents, hooks, MCP
  servers, and DeepSeek custom models also require
  `agent_tools_run_runtime_config`; directory and instruction provisioning,
  plus some installation tasks, do not require that shared runtime gate.

`agent_tools_git_root` and `agent_tools_repos` now describe only the
`agent-helper-scripts` checkout. `agent_tools_public_repositories` likewise
contains only that helper repository, and `agent_tools_clone_remote_repos`
gates only its clone. Old skill clones under `~/git` remain on disk but are no
longer updated. `agent_tools_repos` overrides now apply only to `agent_helper`;
use an agent catalogue's `skill_repositories` override to change repository
sources.

### Repository skill modules

The collection also provides one repository installer for each supported agent:
`codex_cli_skill_repos`, `claude_code_skill_repos`, `cursor_cli_skill_repos`,
`goose_skill_repos`, `factory_droid_skill_repos` and
`deepseek_tui_skill_repos`. These modules accept Git repositories and install
complete skill packs, including supporting files. The `agent_tools` role calls
the matching module once for each eligible agent. The role owns host policy and
source selection; the collection owns repository caching, discovery and pack
publication.

Git must be installed on the managed host.

By default, Codex CLI and goose use `~/.agents/skills`; Claude Code uses
`~/.claude/skills`, Cursor CLI uses `~/.cursor/skills`, Factory Droid uses
`~/.factory/skills`, and DeepSeek-TUI uses `~/.deepseek/skills`. Project scope
uses `.agents/skills` for Codex CLI, goose and DeepSeek-TUI, and the matching
`.claude/skills`, `.cursor/skills` or `.factory/skills` directory for the other
agents. An explicit `path` overrides the scope-derived directory.

The required `repositories` option accepts URL strings or mappings with `url`,
optional `version` (default `HEAD`), `include` (selected pack names) and
`refresh` (`always` or `missing`). For example, this installs just the browser
pack from a pinned release:

```yaml
- name: Install the agent-browser skill for Codex
  df12.agent_configs.codex_cli_skill_repos:
    repositories:
      - url: https://github.com/vercel-labs/agent-browser.git
        version: v0.34.0
        include: [agent-browser]
        refresh: missing
```

The module caches bare repositories under
`~/.cache/agent-skills-git/<repo-slug>` for the managed user. It sanitizes the
repository basename and appends twelve SHA-256 characters derived from the
normalized URL, so repositories with the same basename have separate caches.
Normalization removes URL user information, a trailing slash and `.git`, and
lowercases the scheme and host. Git credentials used for transport are not
written into the cache origin or returned values. Equivalent repository entries
retain the first entry's transport URL, including its credentials; later
aliases do not replace it. Different version, include or refresh selections for
one normalized URL are rejected. The selected cache directory and its lock
directory must be real directories owned by the effective managed user with
mode exactly `0700`. Existing directories that fail these checks are rejected,
including in check mode; the module does not change their ownership or mode.
Only directories it creates receive mode `0700`, so choose a dedicated private
cache directory for an override. This policy applies to Git caches and mutex
roots, not native skills destinations.

For HTTP(S) repositories, username and password information is removed from Git
command arguments. A URL with a password supplies Basic authentication through
URL-scoped Git configuration in the child process; a username-only URL
continues to use the configured Git credential helper. Existing URL-matched
non-Authorization HTTP headers are retained when Basic authentication replaces
an Authorization header. HTTP transfers stop if throughput stays below 1,000
bytes per second for 60 seconds. SSH accepts only literal OpenSSH argument
lists, including quoted paths and ProxyCommand options, and rejects shell
operators, expansions and wrapper commands. It adds non-interactive batch mode
and a 30-second connection timeout; this bounds connection establishment, not
the complete transfer. Passwords in SSH URL user information are unsupported.
Transport credentials remain accessible to other processes running as the
managed user, so this protects against accidental persistence and argument
exposure, not same-user access.

Exactly one root-level `skills/` or `skill/` directory must exist, and it must
contain at least one immediate skill directory with `SKILL.md`. Both roots,
neither root, empty layouts, unknown `include` names, duplicate skill names,
escaping symlinks and Git submodules (gitlinks) fail. Other immediate children
are ignored and reported. Repository packs preserve nested and binary files and
executable modes. Regular Git files are installed with their recorded `0644` or
`0755` mode; permission drift on a managed file is corrected at the next
convergence. The module does not change the mode of an existing skills-root
directory.

Native skill-root symlinks must resolve strictly inside the root's parent. For
a destination outside that boundary, call the standalone module with an explicit
`path`, or set the agent catalogue's `skills_dir` to the real directory. The
catalogue's `skill_repositories` option changes repository sources; it does not
override the destination.

Each destination stores an `.agent-skills-git.json` ownership manifest. It
records source refs and commits, pack files and modes, and the set of module
owners. `conflict: fail` is the default and rejects an unmanaged pack that
collides with a selected pack. `conflict: adopt` allows that pack to be
recorded as managed; its contents are replaced if they differ from the source.
Replacement removes stale files from managed packs, following issue #212, and
unrelated skill directories remain untouched. A pack is removed only when its
last owner releases it. Codex and goose share `~/.agents/skills`, so both can
own an identical pack.

A failed publication keeps its original error. If rollback or cleanup also
fails, the module adds bounded operation categories, counts and recovery
locations without including nested credential-bearing error text. Inspect
retained backups before removing transaction directories. A reported cleanup
target may have been partly removed; its presence does not prove that every
backup remains available.

For co-owned packs that move to a new ref, `coordinated_owners` explicitly
declares which other owners use the same repository selection. List only owners
whose desired repository lists have been checked to match. Different content
from an undeclared co-owner remains a conflict, including when `conflict` is
set to `adopt`.

`cache_max_age` is a number of seconds controlling reuse for `refresh: always`
and defaults to zero, so the module checks a moving ref on every run.
`refresh: missing` fetches only when the requested ref is absent; an already
cached full commit ID does not need a fetch. In check mode, neither cache nor
destination is written. When a remote ref is not cached, the module reports its
advertised commit and marks pack discovery as pending because it cannot read
the remote tree without writing objects.

The existing `*_skill` modules continue to manage one skill from supplied
content, and their APIs remain unchanged. A repository convergence restores
edits to a repository-managed pack and reinstalls it after an individual
absent-state operation. Choose distinct names when using both APIs.

For role-managed repositories, `agent_tools_skill_cache_max_age` defaults to
300 seconds and `agent_tools_skill_conflict` defaults to `adopt`, allowing
existing copied packs to enter the manifest. The module API defaults remain
zero seconds and `fail`, respectively. The role pins the `agent-browser` pack
to the `v`-prefixed tag derived from `dev_env_agent_browser_version`, selects
only that pack, and uses `refresh: missing` so it stays paired with the
installed runtime. DeepSeek-TUI's role-managed manifest contains that pack only.

The role no longer updates old skill checkouts under `~/git`; they remain on
disk for operators to remove when convenient. `agent-helper-scripts` remains
the active helper checkout for helper executables and the subagent manifest. The
`agent_tools_repos` override now applies only to `agent_helper`; use the
catalogue's `skill_repositories` entry to override an agent's skill sources.

See the [developers' guide](developers-guide.md#repository-skill-module-api)
for the option contract and test locations, and
[ADR 014](adrs/adr-0014-repository-skill-packs.md) for the collection boundary
and ownership decisions.

### Skill layout observation module

The read-only `skill_layout_info` module reports whether an expected skill
layout exists, using one remote module execution instead of one `stat` call per
path. It accepts `groups`, a list of mappings with a stable `id`, a `root` and
a non-empty list of `skills`, and returns one correlated record per skill:

```yaml
- name: Observe the installed skill layout
  df12.agent_configs.skill_layout_info:
    groups:
      - id: codex
        root: ~/.agents/skills
        skills: [agent-browser]
  register: skill_layout
```

Each target carries the requested group and skill name, the expanded root, and
`directory` and `marker` observations. An observation reports `state`
(`present`, `absent`, `blocked`, `error` or `unobserved`), `type`, `islnk`,
`link_target` and, on failure, an `errno` and `message`. `unobserved` marks a
marker that was deliberately skipped because its skill path was not a real
directory. The result also carries a per-state `summary` and `complete`, which
is false only when an observation failed; absence, a blocked path and a
deliberate skip are observations rather than errors.

The module uses `lstat`, so it never follows a skill-directory or `SKILL.md`
symlink and never reads file contents. A symlinked root is reported as a
symlink but is traversed to observe the skills beneath it. Roots expand a
leading `~` but keep any `..` segments, duplicate group ids and duplicate skill
names are rejected, and each skill name must be a single path component. The
module always reports `changed: false`, including in check mode. Use it when a
play must confirm an existing layout; use the `*_skill_repos` modules above, or
the content-based `*_skill` modules, to create or change one.

See the [developers' guide](developers-guide.md#agent-tools-role-defaults) for
the reuse boundary and test locations, and the
[migration note](migration-issue-372-skill-layout-info.md) for what changes and
whether any action is required.

### Agent GitHub authentication

The shared installed-agent instructions require `/usr/bin/gh` for GitHub API
operations and `/usr/bin/git` for remote Git operations, bypassing Lody's
GitHub client and credential routing. The default GitHub identity is the
owner's account; agents must use another identity when explicitly requested.

The `pr-babysitting` skill treats manual PR comments and inline replies as one
case of an explicitly requested alternate identity. It posts them through
`scripts/post-manual-comment.sh` with an account from the
`~/.local/share/github-tokens` pool; pushes, `gh pr ready` and merges remain on
the owner's account.

The Lody daemon is managed by the systemd user service `lody-daemon.service`.
The shared instructions require explicit user permission before agents modify
its configuration, manage its service, or signal its processes.

Before pushing, agents must use `/usr/bin/ssh -T git@github.com` to confirm
that SSH authenticates as the requested GitHub user. GitHub's greeting names
the authenticated account; the command exits with status 1 because GitHub does
not provide shell access. Pushes use SSH even when `origin` uses HTTPS, by
supplying a command-scoped remote and pinning the same SSH client:

```shell
GIT_SSH_COMMAND=/usr/bin/ssh /usr/bin/git push git@github.com:OWNER/REPO.git HEAD:refs/heads/BRANCH
```

An explicit-URL push leaves the local `origin` remote-tracking branch stale,
even when the URL matches `origin`. Using `git push -u` instead records the raw
URL as the branch's remote. Upstream comparisons and stop hooks can then report
already-pushed commits as unpushed. The shared installed-agent instructions
address this by requiring a tracking-ref refresh and remote-head confirmation
after each explicit-URL push:

```shell
GIT_SSH_COMMAND=/usr/bin/ssh /usr/bin/git fetch git@github.com:OWNER/REPO.git \
  "+refs/heads/BRANCH:refs/remotes/origin/BRANCH"
GIT_SSH_COMMAND=/usr/bin/ssh /usr/bin/git ls-remote git@github.com:OWNER/REPO.git \
  refs/heads/BRANCH
```

Replace `OWNER`, `REPO`, and `BRANCH` with the pushed repository and branch.
The destination refspec updates `refs/remotes/origin/BRANCH`; its leading `+`
also permits refreshes after rebases or amended pushes. A plain
`git fetch URL BRANCH` updates only `FETCH_HEAD`. Agents must compare the head
printed by `ls-remote` with `git rev-parse HEAD` before reporting the push.

The fetch does not configure an upstream for the pushed branch. If it has no
upstream, or `git push -u` recorded a raw URL as its remote, agents must set
the named upstream after fetching:

```shell
/usr/bin/git branch --set-upstream-to=origin/BRANCH
```

Run this on the pushed local branch; `BRANCH` names the remote branch and may
differ from the local name.

This makes `@{upstream}` resolve through `origin` for upstream-based checks.

Each command runs with a clean environment: remove all `GIT_CONFIG_*` variables,
`GH_TOKEN`, `GITHUB_TOKEN`, `BASH_ENV`, `GIT_SSH`, and `GIT_SSH_COMMAND`, and
exclude PATH entries under `~/.lody`. Then set `GIT_SSH_COMMAND=/usr/bin/ssh`;
this overrides inherited SSH programs and repository or global
`core.sshCommand` settings. Apply the same environment to Git-backed dependency
fetches, including `uv`. Keep global configuration unchanged and avoid printing
credential values. Check the API identity with
`/usr/bin/gh api user --jq .login` in that environment; it should return the
requested user. The shared instructions' Python example captures that login,
strips surrounding whitespace, and compares it with `expected_login`, which is
the owner's account unless another identity was explicitly requested. It retains
`check=True` so a failed `gh` command still raises an error, and rejects a
successful command whose login does not match. Report failures without printing
credential values. The internal workflow contract is documented in the
[developers' guide](developers-guide.md#agent-github-client-and-authentication-contract).

If Lody reports `Cannot verify GitHub identity preferences with Lody`, agents
switch directly to the standard client. If standard `gh` fails, agents report
the exact error once and continue independent work. They must not invent
credentials, use HTTPS or OAuth for pushes, or refresh OAuth scopes to push.

### Configured agent clients

The playbook configures six interactive agent clients:

- **Codex CLI** uses `~/.codex/config.toml` for the `context_pack`, CodeGraph,
  DeepWiki and Firecrawl MCP servers, and `~/.codex/agents/` for the managed
  subagents. It receives shared skills and the post-turn quality stop hook.
- **Claude Code** uses `~/.claude.json` for the same four MCP servers and
  `~/.claude/agents/` for the managed subagents. It receives shared skills and
  the post-turn quality stop hook.
- **Cursor CLI** uses `~/.cursor/mcp.json` for the same four MCP servers and
  `~/.cursor/skills/` for shared skills. Cursor does not currently receive a
  stop hook because its CLI does not support one.
- **Factory Droid** uses `~/.factory/mcp.json` for the `context_pack`,
  CodeGraph and DeepWiki MCP servers. When Droid runtime configuration is
  enabled, it also receives shared skills, the post-turn quality stop hook,
  managed droids and DeepSeek custom models.
- **DeepSeek-TUI** uses `~/.deepseek/mcp.json` for the CodeGraph and DeepWiki
  MCP servers. Its reusable collection role receives the canonical
  `codewhale_mcp_servers` inventory through the legacy
  `deepseek_tui_mcp_servers` alias. It also manages its provider and feature
  configuration in `~/.deepseek/config.toml` and installs its skills under
  `~/.deepseek/skills/`.
- **goose** uses `~/.config/goose/config.yaml` for the `context_pack`,
  CodeGraph, DeepWiki and Firecrawl MCP extensions. It also receives shared
  skills, the post-turn quality-gate plugin, subagent recipes, secrets and
  language-model provider definitions through its native configuration files.

The shared installed-agent instructions require `firecrawl-mcp` for web search,
research, documentation lookup, and other remote browsing. For web applications
under development, they require `agent-browser` for rendered interaction and
functional validation alongside `css-view` for computed-style inspection.

The catalogue of supported agents lives in `agent_tools_agents`, a list of
entries that pair an agent name with the target `skills_dir` and an `enabled`
Jinja guard. The role invokes the matching `*_skill_repos` module once per
eligible entry, passing its effective repository list and native destination.
Codex and goose share `~/.agents/skills`; its `.agent-skills-git.json` manifest
records their owner sets. The role supplies `coordinated_owners` only for
eligible entries with the same destination and effective repository list. The
default entries cover Codex, Claude Code, goose, Cursor (gated by the Cursor
skills directory existing outside check mode), and Factory Droid (gated by both
`dev_env_install_droid`, which the site passes to the role as
`agent_tools_install_droid`, and
`agent_tools_configure_factory_droid_runtime`). Setting
`dev_env_enable_droid_server` (passed as `agent_tools_enable_droid_server`)
also enables the Factory Droid catalogue entry because the remote-access daemon
depends on the same CLI, skills, MCPs, hooks, and model configuration as local
Droid use.

Each catalogue entry may also carry an optional `copy_allowed` boolean guard
(default `true`). Use it to suppress repository-module publication
independently of the `enabled` flag. The module task runs only when both guards
are true. The `cursor` entry uses the precomputed
`agent_tools_cursor_copy_allowed` value to skip the module call in Ansible
check mode when its skills directory does not yet exist. DeepSeek-TUI retains
its separate module task and restricted
`agent_tools_deepseek_skill_repositories` list, which the site sets to the
pinned `agent-browser` pack.

The collection boundary in `docs/adrs/adr-0002-collection-boundary.md` does not
change the current playbook commands or generated files. It records which parts
of this configuration may later become reusable collection roles and which
parts remain site-local orchestration for the owner's environment.

Codex configuration is written to `~/.codex/config.toml`. The file can hold MCP
server definitions and the environment policy that Codex passes to tool shells,
so the roles keep it owner-only (`0600`) inside a `0700` `~/.codex`, and
tighten a file or directory that an earlier release left more open; see the
[migration note](migration-0.2.0-codex-config-private.md). Cursor Model Context
Protocol (MCP) configuration is written to `~/.cursor/mcp.json`, and Cursor
skills are installed under `~/.cursor/skills`. These paths use structured
Ansible modules so existing configuration survives repeated runs.

### Subagent scripts

The subagent manifest may declare scripts that its agents run, in an optional
`agent_tools_subagent_scripts` list beside `agent_tools_subagents`:

```yaml
agent_tools_subagent_scripts:
  - name: example-common
    kind: library
  - name: example-watch
  - name: example-old-name
    state: absent
```

- `name` is required, unique and matches `^[a-z][a-z0-9-]*$`.
- `kind` is `executable` (the default) or `library`.
- `state` is `present` (the default) or `absent`.

The role takes each present script from `agents/scripts/<name>` in the same
checkout as the manifest (`agent_tools_repos.agent_helper`) and copies it to
the owner's `~/.local/bin/<name>`, mode `0755` for an executable and `0644` for
a library. Libraries sit beside the executables that load them. Scripts are
installed before any agent is rendered, and `absent` names are removed after
all agents are rendered. Other files in `~/.local/bin` are left alone.

The checks run after the role has created `agent_tools_git_root` and updated
its repository checkouts, because the manifest is in one of them, and before it
changes any other file. The role stops there when:

- the list is malformed, including a key with no value;
- a script, present or absent, has the name of an executable that the role
  installs in `~/.local/bin` or runs from there, such as `get-pr`, `claude` or
  `codegraph-mcp`, or the file name in `agent_tools_codegraph_launcher_path` or
  `agent_tools_playwright_wrapper_path`, whatever directory they name;
- a present script has no source file, or its source resolves through links to
  anything but a regular file inside the checkout;
- a directory occupies a script's path; or
- a present script's path is a link to a directory.

A link at an `absent` name is removed and its target is left alone. A manifest
without the key, or with an empty list, declares no scripts.

`agent_tools_run_runtime_config` governs the scripts as it does the manifest.
In check mode the role writes nothing; while `~/.local/bin` does not exist, it
skips the script and helper copies and says so. A dry run made before the role
has cloned the checkout reports that the subagent manifest is not read. See the
[migration note](migration-0.2.0-agent-subagent-scripts.md).

### Codex Subagents

A Codex CLI subagent is a named agent entry in `~/.codex/agents/<slug>.toml`
with a matching registry entry in `~/.codex/config.toml`. Use a subagent when a
task should run with a specific model, reasoning effort and sandbox policy
instead of the default Codex configuration.

The `agent_tools` role currently provisions these Codex subagents:

- **Wyvern** uses model `gpt-5.3-codex-spark` with `medium` reasoning effort
  and `read-only` sandbox mode. Use Wyvern for fast reconnaissance, read-heavy
  exploration, file triage and concise summaries when speed matters more than
  deep reasoning or code edits.
- **Scribe** uses model `gpt-5.3-codex-spark` with `medium` reasoning effort
  and `workspace-write` sandbox mode. Use Scribe for targeted changes to
  READMEs, ADRs, design docs, comments and other prose-heavy project materials.
- **Alchemist** uses model `gpt-5.3-codex-spark` with `medium` reasoning effort
  and `workspace-write` sandbox mode, and exposes the `context_pack` MCP server
  as the canonical channel for planning agents to pass structured context to
  the subagent. Use Alchemist to falsify one concrete hypothesis from a
  hypothesis-debugging plan, after a planning agent has supplied a specific
  falsifiable hypothesis, prediction and test plan. The `workspace-write`
  sandbox lets it add a focused test or scratch instrumentation; its
  instructions forbid commits and require stashing any leftover working-tree
  changes.
- **Scrutineer** uses model `gpt-5.3-codex-spark` with `medium` reasoning
  effort and `workspace-write` sandbox mode, and exposes the `context_pack` MCP
  server as the same handoff channel for gate evidence and structured
  artefacts. The role manifest records those selections as
  `mcp_servers: [context_pack]`, and the Codex module renders them into the
  map-shaped `mcp_servers` TOML table with concrete stdio transport details
  that Codex expects in custom agent files. Use Scrutineer to run the
  repository's deterministic commit gates, capture their output under `/tmp`,
  and return a structured gate report. The `workspace-write` sandbox is needed
  only so the gates can write their build caches; the subagent never edits
  tracked files.

Codex subagent `mcp_servers` selections only accept explicitly supported server
names. The current supported subagent selection is `context_pack`, which
renders to the concrete `mcp-context-pack` stdio transport; unsupported names
fail before a malformed custom agent file is written.

Invoke Scribe with `--agent scribe`, or the equivalent Codex invocation, when
the task is purely documentation editing and the full reasoning power of the
default model is not required. Scribe can write files but cannot execute
arbitrary shell commands.

The role leaves `features.multi_agent_v2.hide_spawn_agent_metadata` and
`features.multi_agent_v2.tool_namespace` unmanaged in `~/.codex/config.toml`,
preserving the Codex defaults or a user's explicit preferences across playbook
refreshes.

The subagent module writes the subagent file and its `config.toml` registry
entry as one coordinated operation. It snapshots both files before either
write, and if the registry write fails after the subagent file has changed, it
restores both snapshots so neither surface is left partially updated. A restore
failure is reported with the original registry error and the affected subagent
slug, so the operator can see both what failed and what could not be recovered.
Direct importers of the rollback helpers must inspect their returned tuples;
see the
[file rollback helper migration guide](migration-0.2.0-file-rollback-helpers.md).

The post-turn quality stop hook is installed by the `uv_tools` role as a
uv-managed command from
`https://github.com/leynos/post-turn-quality-stop-hook`, pinned to the commit
of its `v0.1.0` release (see [the hook pin](#post-turn-quality-hook-pin)). The
`agent_tools` role registers that command as `post-turn-quality-stop-hook` for
Claude Code, Codex CLI and Factory Droid Stop hooks. It does not copy a hook
script out of `agent-helper-scripts`.

DeepSeek-TUI configuration is provided by the reusable
`df12.agent_configs.deepseek_tui` collection role. The role installs
`deepseek-tui` through Bun without a version constraint, links `deepseek` and
`deepseek-tui` into the owner user's `~/.local/bin`, and writes:

- `~/.deepseek/config.toml`, including DeepSeek provider defaults and feature
  flags for MCP and subagents.
- `~/.deepseek/mcp.json`, using DeepSeek-TUI's native `servers` object.
- `~/.deepseek/skills/<slug>/SKILL.md` and optional support files.

The role also installs the Python packages needed by the TOML-backed Ansible
modules on the managed host. Override `deepseek_tui_mcp_servers`,
`deepseek_tui_hooks`, `deepseek_tui_skills` and `deepseek_tui_config_values` to
add local policy without editing the collection role.

goose configuration is provided by the reusable `df12.agent_configs.goose`
collection role. goose is Block's open-source on-machine AI agent; the role
installs the goose CLI into the owner user's `~/.local/bin` and writes:

- `~/.config/goose/config.yaml`, registering Model Context Protocol servers as
  goose extensions under the native `extensions` mapping.
- `~/.config/goose/.goosehints`, an Ansible-managed system-prompt block.
- `~/.agents/plugins/<slug>/`, an Open-Plugins plugin (`plugin.json` plus
  `hooks/hooks.json`) that maps lifecycle events such as `SessionEnd` to
  commands. The `agent_tools` role registers the post-turn quality gate here.
- `~/.config/goose/recipes/<slug>.yaml`, one recipe per sub-agent rendered from
  the shared neutral subagent manifest.
- `~/.agents/skills/<slug>/SKILL.md` and optional support files.

The `agent_tools` role wires the shared `context_pack`, CodeGraph, DeepWiki and
Firecrawl MCP servers into goose, installs the post-turn quality-gate plugin on
`SessionEnd`, and renders a goose recipe for every subagent whose manifest
entry enables the `goose` provider. Override `goose_extensions`,
`goose_plugins`, `goose_recipes`, `goose_skills`, and `goose_hints_content` to
add local policy without editing the collection role.

The role installs the managed-host Python support packages needed by the
YAML-backed goose modules through the system package manager. Set
`goose_manage_python_dependencies: false` only when those packages are already
managed elsewhere, and override `goose_python_system_packages` to adjust the
RPM package list; the default list installs `python3-pyyaml`. By default, the
package task escalates with `goose_python_dependencies_become: true` and
`goose_python_dependencies_become_user: root`; override those only for test
containers or hosts where the package manager already runs with the needed
privileges. The role does not expose pip package or pip extra-argument
variables for goose dependency management.

### Registering goose language-model providers

The role can also register language-model providers declaratively. Each
provider is written to its own custom-provider JSON document under
`~/.config/goose/custom_providers/<name>.json`, and its API key is upserted
into the flat `~/.config/goose/secrets.yaml` store that goose reads on headless
hosts. Models are registered but not defaulted; select one with
`GOOSE_PROVIDER` and `GOOSE_MODEL` (or pick interactively).

The site-local `agent_tools` role drives this from the
`agent_tools_goose_model_providers` catalogue, gated by
`agent_tools_goose_models_enabled`. The shipped catalogue registers DeepSeek
(Anthropic-compatible, `deepseek-v4-pro`, `deepseek-v4-pro[1m]`, and
`deepseek-v4-flash`) and OpenRouter (OpenAI-compatible, `minimax/minimax-m3` and
`nvidia/nemotron-3-ultra-550b-a55b`). The `deepseek-v4-pro[1m]` slug selects
the 1M-token window, recorded as `context_limit: 1000000`.

To add a provider or model, append an entry to
`agent_tools_goose_model_providers`:

```yaml
agent_tools_goose_model_providers:
  - provider: deepseek
    engine: anthropic           # anthropic | openai | ollama
    display_name: DeepSeek
    api_key_env: DEEPSEEK_API_KEY
    base_url: https://api.deepseek.com/anthropic
    models:
      - name: deepseek-v4-pro
        context_limit: 131072
```

API keys are never stored in `config.yaml` or committed in plaintext. Each
provider's token is read at run time from an encrypted per-host file that the
site keeps, keyed by harness (`goose`) + host + provider. The site passes the
mapping to the `agent_tools` role as its `agent_tools_goose_provider_keys`
argument; where the file lives is a site decision.

Providers are provisioned independently. A provider whose token entry is absent
is skipped: its secret and custom-provider document are not written, and any
existing ones are left in place. Supplying only the OpenRouter token therefore
deploys OpenRouter and leaves the DeepSeek entry untouched.

To rotate a token, re-encrypt the per-host file in place with
`ansible-vault edit`, update the relevant provider's value, save, and re-run
the play; `goose_secret` rewrites only the changed key in `secrets.yaml`. Use
`ansible-vault view` with the same password file to inspect the current values.

The `cursor_cli` role installs Cursor CLI through the official Linux and WSL
installer:

```bash
curl https://cursor.com/install --retry 3 --connect-timeout 10 -fsS | bash
```

The installer creates the `cursor-agent` binary under `~/.local/bin`. The role
runs before `agent_tools` so Cursor exists before MCPs and skills are
configured. Cursor CLI does not currently support stop hooks, so this
repository does not install Cursor stop-hook configuration.

The `coderabbit_cli` role delegates installation to the
`df12.agent_configs.coderabbit_cli` module. The module resolves `home_dir` and
`install_dir` on the managed host, downloads and validates the platform release
archive, and publishes the `coderabbit` binary and `cr` alias. It accepts an
exact `version` or resolves the current release, supports check mode, and
reports the resolved paths in its result. An existing executable is treated as
already installed.

The role's typed defaults are:

- `coderabbit_cli_user` (`string`): the account the role installs for and runs
  as. The site sets it to `owner_user`; the role's own default is the account
  the play runs as.
- `coderabbit_cli_home_dir` (`string`): `~{{ coderabbit_cli_user }}`.
- `coderabbit_cli_install_dir` (`string`):
  `{{ coderabbit_cli_home_dir }}/.local/bin`.
- `coderabbit_cli_download_url` (`string`):
  `https://cli.coderabbit.ai/releases`.
- `coderabbit_cli_version` (`string`): empty, which selects the current
  release.
- `coderabbit_cli_channel` (`string`): empty, which infers the release channel
  from the release URL.
- `coderabbit_cli_download_retries` (`integer`): `3` attempts.
- `coderabbit_cli_download_timeout` (`float`): `300.0` seconds per request.
- `coderabbit_cli_api_key` (`string`, secret): empty in the role, so it skips
  authentication. The site assigns it the host-specific value from
  `coderabbit_api_keys` in `ansible/group_vars/all/main.yml`, which stays empty
  when no authentication is configured.

When upgrading from the former copied-installer implementation, read the
[CodeRabbit CLI migration notes](migration-0.2.0-coderabbit-cli-module.md)
before changing role variables or repairing an existing installation.

The module accepts `~`, `~/...`, `~user`, and `~user/...` path shorthand. Set
the role variables above in inventory or `group_vars` when a host needs a
different release source, version, install directory, retry limit, or timeout.

It then authenticates CodeRabbit CLI with:

```bash
coderabbit auth login --api-key <vaulted-key>
```

The role reads only `coderabbit_cli_api_key`; the site fills it from a per-host
encrypted source of truth, and the role suppresses task output while the secret
is in use.

The role runs the login command under `umask 077`, so `auth.json` is created
with owner-only permissions from its first write. A later `file` task enforces
mode `0600` as a defensive backstop; it is not the primary guarantee. Because a
default POSIX ACL on an ancestor directory overrides the umask, the role first
clears inherited default ACL entries on `~/.coderabbit` and then proves the
result by creating a probe file under the same umask. If the probe still gains
group or other access, the role stops with a message naming `setfacl`, rather
than creating a readable credential; install the `acl` package to provide that
command. Existing hosts with a permissive default ACL must follow the
[1.2.7 migration guide](migration-1.2.7-coderabbit-cli-auth-acl.md). This
relies on the single-user-per-host assumption described in
[Scope and assumptions](#scope-and-assumptions): the credential is private to
the owner account, and the role does not attempt to isolate multiple users
sharing a home directory.

To rotate a host's CodeRabbit API key:

1. Write the replacement token to the local token file the site keeps for that
   host.
2. Update the host's CodeRabbit API key in the site's encrypted per-host source
   of truth, and re-encrypt that file.
3. Remove `{{ coderabbit_cli_install.home_dir }}/.coderabbit/auth.json` on the
   affected host if CodeRabbit CLI has already been authenticated with the old
   key. Use the resolved absolute `home_dir` from the registered
   `coderabbit_cli_install` result.
4. Run `make site`, or run a narrower play for the affected host.
5. Verify that `coderabbit review --agent` runs from a git repository as the
   owner user.

The role reports a bounded failure when the module cannot install the expected
`coderabbit` executable or the role's alias invariant fails. Common remediation
steps are:

- Ensure the managed host has `git`, `python3`, and `python3-httpx`.
- Confirm network access to the configured CodeRabbit release URL.
- If installation finds a directory at the expected executable or alias path,
  remove the offending directory before retrying:

  ```sh
  rm -rf "{{ coderabbit_cli_install.binary_path }}"
  rm -rf "{{ coderabbit_cli_install.alias_path }}"
  ```

  Use the resolved absolute `binary_path` and `alias_path` values from
  `coderabbit_cli_install`; they remain correct when `coderabbit_cli_home_dir`
  or `coderabbit_cli_install_dir` is overridden.

  The module refuses to overwrite a directory at either path because silently
  replacing a directory with a file would risk data loss. Remove only the named
  directories; do not remove the install directory itself.
- Remove the existing `coderabbit` executable only when a forced reinstall is
  required. The module otherwise reports an existing executable as unchanged.

The module stages downloads privately and publishes complete executable and
alias entries. The role then validates that the alias resolves to the
executable, so a failed publication does not report a successful installation.

### CodeRabbit CLI failure modes

The role reports a bounded failure when installation or authentication cannot
complete. Each failure names the affected host and the relevant path. The
authentication rescue deliberately omits command output, so the vaulted API key
cannot reach Ansible output through the failure diagnostic. The key is still
passed to the CLI as an argument, so a host that records process arguments can
capture it in an audit log; restrict access to those records as described in
the stale-credential recovery guidance below.

#### Missing installer source

Symptom: the play fails at `Install and validate CodeRabbit CLI` with a
download, extraction, or missing-archive error. The rescue message names the
host, `install_dir`, and the module's error.

Recovery:

1. Confirm that `coderabbit_cli_download_url` points at a reachable release
   source and that the managed host can reach it.
2. Confirm that the requested `coderabbit_cli_version` exists in that source.
   Leave the version empty to resolve the current release.
3. If inventory still sets the removed `coderabbit_cli_installer_src`
   variable, delete it. The role no longer copies an installer script; see the
   [migration notes](migration-0.2.0-coderabbit-cli-module.md).
4. Re-run `make site` for the affected host.

#### Invalid API key

Symptom: the play fails at `Run CodeRabbit CLI auth login` with a non-zero
return code. The rescue message reports `home=`, `auth_file=`, and `rc=` but
never the command's stdout or stderr.

Recovery:

1. Confirm that `coderabbit_api_keys.<host>` in
   `ansible/host_vars/<hostname>/vault.yml` holds the current key.
2. Regenerate the key in the CodeRabbit dashboard if it has expired or been
   revoked.
3. Re-encrypt the vault file with `~/.ansible_vault_pass` and re-run the
   playbook.

#### Stale auth.json

Symptom: the role converges, but `coderabbit review --agent` fails with an
authentication or 401 error. The role skips `auth login` when `auth.json`
already exists, so a rotated key is not applied automatically.

The commands below use two shell variables. Set them from the role's resolved
values before running anything: `MANAGED_HOME` is
`coderabbit_cli_install.home_dir` and `CODERABBIT_BIN` is
`coderabbit_cli_install.binary_path`. The binary path can differ from the
executable resolved through `PATH` when the role overrides the install
directory; it does not necessarily differ, because the overridden directory may
already be on `PATH`. The home directory differs from the owner's shell home
only when `coderabbit_cli_home_dir` is overridden; an install directory
override does not change it.

```sh
MANAGED_HOME=/home/owner          # replace with coderabbit_cli_install.home_dir
CODERABBIT_BIN="$MANAGED_HOME/.local/bin/coderabbit"  # replace with binary_path
```

Recovery:

1. Confirm which credential is active, as the managed owner:

   ```sh
   HOME="$MANAGED_HOME" "$CODERABBIT_BIN" auth status
   ```

2. Remove the stale credential file on the affected host, as the managed owner:

   ```sh
   rm -f "$MANAGED_HOME/.coderabbit/auth.json"
   ```

3. Re-run the playbook so the role authenticates with the current key. This is
   the preferred route: the key comes from the vault, so it is not copied into
   shell history or a manual command. The role passes it to the CLI as an
   argument; `no_log: true` keeps it out of Ansible output, but a user who can
   inspect the managed process table or process-audit log may see it while the
   task runs. Restrict access to those interfaces.
4. Re-authenticating by hand is only needed when the playbook cannot run. Clear
   the old credential, then use the same API-key flow as the role, reading the
   key without echoing it:

   ```sh
   read -rsp 'CodeRabbit API key: ' CODERABBIT_API_KEY; echo
   HOME="$MANAGED_HOME" "$CODERABBIT_BIN" auth logout
   HOME="$MANAGED_HOME" "$CODERABBIT_BIN" auth login --api-key "$CODERABBIT_API_KEY"
   unset CODERABBIT_API_KEY
   ```

   Without `--api-key`, `coderabbit auth login` starts the browser-based login
   flow; use that when interactive browser access is available.

### Claude Code Subagents

A Claude Code subagent is a Markdown file under `~/.claude/agents/<slug>.md`
whose YAML front matter declares the agent `name`, `description`, optional
`model`, and optional `tools` list, with the system prompt rendered as the
Markdown body. The file format is documented at
<https://code.claude.com/docs/en/sub-agents>.

The `agent_tools` role provisions the same `wyvern`, `scribe`, `alchemist` and
`scrutineer` identifiers on Claude Code as on Codex CLI, driven from the single
neutral manifest at `agents/subagents.yml` in the public
[agent-helper-scripts](https://github.com/leynos/agent-helper-scripts)
repository, loaded from its local checkout at provisioning time:

- **Wyvern** uses model `sonnet` with tools `Read`, `Grep`, and `Glob`.
  The tool set mirrors Wyvern's Codex `read-only` sandbox so the reconnaissance
  posture is a capability, not a request.
- **Scribe** uses model `sonnet` with tools `Read`, `Edit`, `Write`,
  `Grep`, and `Glob`, matching the Codex `workspace-write` sandbox so Scribe
  can perform documentation edits.
- **Alchemist** uses model `sonnet` with tools `Bash`, `Read`, `Grep`,
  `Glob`, `Edit`, and `Write`. The `Edit` and `Write` grants let it add a
  focused test or scratch instrumentation while falsifying a hypothesis; its
  instructions forbid commits and require stashing any leftover working-tree
  changes.
- **Scrutineer** uses model `sonnet` with tools `Bash`, `Read`, `Grep`,
  and `Glob`. `Edit` and `Write` are deliberately omitted to remove the most
  direct path to authoring fixes, but `Bash` can still write to the tracked
  tree, so the read-only-on-tracked-tree posture is ultimately policy-enforced:
  the subagent's instructions require it never to edit tracked files. Omitting
  `Edit` and `Write` raises the friction without making tracked-tree writes
  impossible. `Bash` covers `make` invocation and `tee`-based log capture under
  `/tmp`. Full repository gates are reserved exclusively for Scrutineer, while
  Alchemist may run only the supplied minimal hypothesis experiment. Planning
  agents are told to delegate full gate runs (and requested CodeRabbit reviews)
  to Scrutineer and to read its cited `/tmp` logs rather than re-running gates.
  Its gate selection scopes a docs-only diff — every changed path ending in
  `.md` — to `make markdownlint` and `make nixie`, with an explicit planner
  instruction able to force the full set.

Invoke any subagent with `claude --agent wyvern`, `claude --agent scribe`,
`claude --agent alchemist` or `claude --agent scrutineer`, or via the equivalent
`/agents` selection inside an interactive session. Adding a new subagent means
editing `agents/subagents.yml` in the agent-helper-scripts repository: each
entry's `description` and `instructions` apply to every enabled provider, and
the `providers.codex` and `providers.claude` blocks carry the per-provider
overrides.

When Factory Droid runtime configuration is enabled, the role also renders each
neutral manifest entry to `~/.factory/droids/<slug>.md`. Factory Droid
therefore receives the same named roles and shared instructions as Codex and
Claude; its droids use the neutral fields rather than either provider-specific
block.

The managed `<slug>` is derived from the manifest name unless an explicit slug
is supplied. Name-derived slugs are lower-case; runs of characters outside
letters, numbers, dots, underscores, and hyphens become a hyphen, repeated
hyphens collapse, and leading or trailing `-`, `.`, or `_` characters are
removed. An empty result becomes `resource`. Explicit slugs must start with a
letter or number, use only those same characters, and must not end with a dot.
For example, `../escape`, `/tmp/escape`, `nested/name`, `-scribe`, `_scribe`,
and `scribe.` are rejected.

For user scope, the generated file stays under `~/.factory/droids`; for project
scope, it stays under `<project_dir>/.factory/droids`. The module resolves both
the directory and candidate file before writing and rejects any slug whose
resolved parent is outside the scoped droids directory.

Claude stop-hook configuration is an exception: `~/.claude/settings.json` is
written by an `agent_tools` shell task that uses `jq` to write the `hooks.Stop`
entry. Environment and `PATH` values in the same file are managed through the
structured `json_file` module in the `sccache_user` role.

#### MCP server tools

The per-agent tool lists above name built-in tools only; a manifest entry that
declares `mcpServers` also receives the derived `mcp__<server>__*` grants
described here.

Claude Code treats an explicit `tools` list as a strict allowlist for built-in
and MCP tools. The `claude_code_subagent` module derives an `mcp__<server>__*`
entry for every server named in `extra_frontmatter.mcpServers` when `tools` is
supplied, including `tools: []`. String entries supply a server name directly;
inline mapping keys supply the name for a server definition. Derived entries
follow the declaration order and come after the supplied tools. Server names
must be non-empty and have no surrounding whitespace.

An exact `mcp__<server>__*` entry already in `tools` covers that server and
stays in its original position. A narrower tool name does not cover the
wildcard. Omitting `tools` leaves the field absent so Claude Code inherits the
parent's tool set and no MCP grants are derived. Claude's `mcpServers` front
matter is separate from the Codex provider's `mcp_servers` selection, which the
Codex module renders using its supported server configuration.

See the
[Claude MCP grants migration note](migration-0.2.0-claude-mcp-grants.md) for
the effect on existing managed subagents.

### Structured installer output

The installer writes machine-readable records to `stderr` for each significant
stage transition. Public log records contain the following fields:

| Field         | Description                                             |
| ------------- | ------------------------------------------------------- |
| `timestamp`   | UTC instant of the event in ISO 8601 format             |
| `stage`       | One of `download`, `extract`, `verify`, or `install`    |
| `level`       | One of `info`, `warning`, or `error`                    |
| `message`     | Human-readable description of the outcome               |
| `duration_ms` | Elapsed milliseconds for the stage                      |
| `retry_count` | Number of retries attempted, used by the download stage |

The same stream also includes bounded telemetry and trace records. Telemetry
uses `telemetry=installer stage=<stage> outcome=<outcome>` and trace records use
`trace=installer span=<span> lifecycle=<start|finish> outcome=<outcome>`.
Telemetry and trace operation names are `download`, `extract`, `publish`,
`verify`, and `install`; `publish` records the binary and alias replacement
boundary, while the corresponding public log line remains an `install`-stage
message.

Example output for a successful run:

```text
telemetry=installer stage=install outcome=start duration_ms=0 retry_count=0
telemetry=installer stage=download outcome=start duration_ms=0 retry_count=0
<timestamp> stage=download level=info duration_ms=412 retry_count=0 message="completed CodeRabbit CLI artifact download"
telemetry=installer stage=download outcome=success duration_ms=412 retry_count=0
<timestamp> stage=extract level=info duration_ms=38 retry_count=0 message="extracted CodeRabbit CLI archive"
telemetry=installer stage=publish outcome=start duration_ms=0 retry_count=0
<timestamp> stage=install level=info duration_ms=5 retry_count=0 message="published CodeRabbit CLI binary and alias"
telemetry=installer stage=publish outcome=success duration_ms=5 retry_count=0
telemetry=installer stage=verify outcome=start duration_ms=0 retry_count=0
<timestamp> stage=verify level=info duration_ms=17 retry_count=0 message="verified CodeRabbit CLI install"
telemetry=installer stage=verify outcome=success duration_ms=17 retry_count=0
<timestamp> stage=install level=info duration_ms=481 retry_count=0 message="completed CodeRabbit CLI install"
telemetry=installer stage=install outcome=success duration_ms=481 retry_count=0
```

On failure the final record carries `level=error` and a non-zero exit code is
returned. Pipe `stderr` through a log aggregator or redirect it with
`2>>install.log` to retain structured output for later inspection.

## Login Shell PATH

The `paths` role writes `~/.bashrc.d/00-paths` and appends managed source hooks
to `~/.bashrc` and `~/.bash_profile`. Login shells therefore normalize
duplicate managed entries and keep user-local commands ahead of package-manager
shims:

```text
PATH=$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.bun/bin:$HOME/go/bin:...
```

## Lody diagnostic commands

The `lody_diagnostics` role provides two groups of commands in the configured
`owner_user`'s `~/.local/bin`. The site playbook runs this role in the owner
user's context. Neither group runs diagnostics or changes any services when it
is installed.

- The Lody session commands, `lody-session-tree` and `lody-session-report`, are
  copied from this repository with executable permissions.
- `sysdoctor`, `sysdoctor-buildlimits` and `sysdoctor-cargo-cache` are the
  public [sysdoctor](https://github.com/leynos/sysdoctor) tool. The role
  installs it from its own repository at one pinned commit, as a `uv` tool, so
  nothing of it is copied from this repository to the host.

### The sysdoctor tool

The tool is documented in the [sysdoctor users' guide][sysdoctor-guide]: the
dashboard rows, the `--json` output and its versioned snapshots, the
build-limits and Cargo-cache companions, the Lody memory and log readings, and
how each probe reports missing evidence. This section covers the role.

| Variable                                | Default                               | Meaning                                    |
| --------------------------------------- | ------------------------------------- | ------------------------------------------ |
| `lody_diagnostics_sysdoctor_repository` | `https://github.com/leynos/sysdoctor` | Git repository the tool is installed from. |
| `lody_diagnostics_sysdoctor_rev`        | the commit in `defaults/main.yml`     | The one commit that is installed.          |

`lody_diagnostics_sysdoctor_rev` must be a full 40-digit lower-case commit. The
role refuses a branch, a tag or an abbreviated commit before it changes the
host, because those would move under it. The tool needs Python 3.14, which `uv`
fetches for the tool's own environment, and installing from Git needs `git` on
the host. The role reads `uv`'s receipt for the installed tool to decide
whether to install, so a run with nothing to change changes nothing, and check
mode reports the install without making it. To adopt a newer release, set
`lody_diagnostics_sysdoctor_rev` to its commit, run the site, and confirm the
install reports a change once and then none. A failed install leaves the
previous commands in place.

A host that still has the earlier copies, three launchers and twenty-two
`sysdoctor_*.py` modules in `~/.local/bin`, is upgraded on the first run after
the change: the role installs the pinned tool, replaces the three commands with
links into it, and then removes the copied modules. The Lody session commands
and their modules are not touched. Run `sysdoctor --help` to confirm the
installed command.

The CodeGraph activity row needs one permission that this repository grants.
CodeGraph resources and indexing activity come from the dedicated system service
`codegraph-engine.service` and its system journal; the other managed services
are queried through the owner's user manager. A failed probe of either manager
preserves results from the other. Missing journal permissions are reported as
unavailable activity, rather than a quiet engine. The engine role installs
`/etc/sudoers.d/sysdoctor-codegraph`, permitting the owner to run only the
fixed, passwordless read of that unit's last 30 journal records from five
minutes. It grants neither general journal access nor service control, and is
removed when engine management is handed off. The probe uses non-interactive
sudo and reports unavailable activity if the permission is absent or rejected.

### The Lody session commands

- `lody-session-tree SESSION_ID` shows the local agent process tree, including
  Node and Python entry points, and the last transcript update. It hides
  application arguments. Use `--workspace` to select a workspace explicitly.
  Session metadata is read with `--offline`, so the reported status can lag the
  daemon; the `Session:` line marks it as an offline snapshot.
- `lody-session-report` enumerates non-archived sessions with collection
  progress on standard error. It groups latest-turn errors, active sessions
  without history for over 20 minutes, stale history, active durations, and
  confirmed completions. Use `--minutes`, `--workspace`, or `--json` to adjust
  the report. Session data comes from Lody's local cache by default; `--sync`
  refreshes it through the Lody CLI. Omitting `--workspace` enumerates
  workspaces with a live Lody query, so that step always contacts the daemon.

Both Lody session commands use Python's standard library and
`/usr/bin/python3`, and require `lody` on `PATH`. Run the commands as the user
whose sessions are being inspected.

The first session report indexes retained daemon logs into
`$XDG_CACHE_HOME/lody-session-report/logs.sqlite3`, falling back to
`~/.cache/lody-session-report/logs.sqlite3` when the variable is unset or
relative. Subsequent runs reuse unchanged files and read only complete appended
lines from active plain logs. The index stores pertinent lifecycle/error
records, not full logs or agent transcripts. Session metadata and active
history lookups are read from Lody's local cache unless `--sync` is given; the
SQLite index covers only retained daemon logs.

The report also checks idle sessions with an unhandled latest user-message ID.
If that message is absent from local history and the last-message time exceeds
the configured threshold, it appears under undelivered/orphaned user turns.
This includes messages shown as "not delivered" in Lody. A failed history
lookup is incomplete evidence, not proof of an orphan. Missing local history
does not establish that the remote history has been deleted.

Use `--no-cache` to bypass the index or `--rebuild-cache` to reindex retained
logs. Changed, truncated, replaced, or newly compressed logs are reindexed;
removed logs are removed from the index. Cache lock contention or an unreadable
index produces a warning and falls back to scanning. The index is disposable
and can be removed without losing the source logs.

Missing logs or failed lookups are reported as incomplete evidence rather than
healthy sessions. Completion times require a matching retained turn-end event.
History age includes local agent transcript activity rather than heartbeat
updates. Use each command's `--help` for the remaining options.

[sysdoctor-guide]: https://github.com/leynos/sysdoctor/blob/main/docs/users-guide.md

## Lody Daemon PATH

When `lody` is enabled, `agent_tools` writes
`~/.config/systemd/user/lody-daemon.service` with a fixed service `PATH`
environment so the daemon is not dependent on shell startup files such as
`~/.bashrc`.

```text
PATH=$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.bun/bin:$HOME/go/bin:/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin
```

### Lody daemon supervision

The unit runs `~/.bun/bin/lody daemon-runner`, Lody's own supervisor, instead
of the worker (`lody start`). The runner is the unit's main process and starts
the worker as its child, with the environment Lody needs to treat it as
supervised. Lody 0.118 and later make a worker whose Loro WebAssembly live heap
stays over its 512 MiB budget drain its active turns and exit, but only when it
is supervised. Run bare, the worker stays up and every append and sync fails
(LodyAI/Lody#3570 and #3571; on 2 December 2026 that lasted five hours on the
reference host). Under the runner the worker is restarted automatically. Active
turns at that moment are interrupted by the drain.

What to expect:

- `systemctl --user status lody-daemon.service` shows the runner and, below it,
  `node ... lody start`. Lody's `lody daemon status` and `lody daemon stop`
  also work against the runner.
- A worker restart by the runner does not change the unit's start time or
  restart count. Look for the drain and the restart in `lody daemon logs` or
  `~/.lody/logs`. The runner does not forward the worker's console output to
  the journal, so `journalctl --user -u lody-daemon.service` shows the runner
  only.
- The runner caps the worker's V8 heap at 4096 MiB on this host. That is the
  size the worker was already limited to. To change it, add a local drop-in with
  `Environment=LODY_WORKER_MAX_OLD_SPACE_MB=<MiB>` (256 to 65536), then
  restart the service.
- `systemctl --user stop` takes up to about 35 seconds while the runner drains
  the worker; the unit allows 90 seconds.
- A `lody daemon stop` leaves the unit stopped. The runner giving up after
  repeated worker failures makes systemd restart it after five seconds.
- `sysdoctor` measures the worker, not the runner, and its `Lody memory` row
  names both PIDs. It reads `[event-loop]` readings from Lody's log files in
  this shape, including the newest part of the day's rotated `.log.gz`
  archives, and says so when the worker is missing, ambiguous or cannot be
  dated. A log that cannot be read is reported as unavailable or partial, not
  as a quiet worker, and a scan that discarded older content to stay within its
  8 MiB per-log budget says so instead of claiming the worker has logged
  nothing.

The first run after this change restarts the daemon once, because the unit file
changed. To roll back, write a drop-in that clears and replaces `ExecStart=`
with `%h/.bun/bin/lody start`, run `systemctl --user daemon-reload`, and
restart the service; this removes the self-healing. See
[ADR 0024](adrs/adr-0024-lody-daemon-runner-supervision.md) and the
[migration guide](migration-lody-daemon-runner-supervision.md). A runtime
drop-in that sets `ExecStart=` to the runner by hand is now redundant and can
be removed.

### Lody task limit

The `agent_tools` role manages the Lody service's persistent task limit with
`agent_tools_lody_daemon_tasks_max`, which defaults to `16384`. systemd maps
`TasksMax=` to the service cgroup's `pids.max`, giving the daemon more process
and thread headroom when it next starts. This setting does not raise CPU quotas
or establish or fix a possible subprocess lifecycle leak.

The role writes the setting persistently to
`~/.config/systemd/user/lody-daemon.service.d/zz-agent-tools-tasks-max.conf`.
The `zz-` filename sorts after the usual `override.conf`, so the managed value
takes precedence over a lower-priority `TasksMax=` there. The role leaves
`override.conf` and other local drop-ins untouched. Set the variable to an
empty string to remove the Ansible-owned drop-in and leave `TasksMax` unmanaged.

After applying a non-empty value, the role checks the effective systemd
property. If another later-sorting drop-in or configuration path overrides it,
the play fails with the effective value and the loaded drop-in paths. Remove or
rename the later-sorting or higher-priority `TasksMax=` assignment shown in
that diagnostic, while retaining any unrelated resource settings in the file;
use the role variable when a different task limit is required.

Changing only this resource drop-in requests a user-manager daemon-reload, but
does not restart a running Lody daemon or its agents and does not claim to
migrate the running service's cgroup limit. The persistent assignment is
available on a subsequent service start. A drop-in-only change does not trigger
login, restart, or start work. The existing restart behaviour remains tied to a
changed Lody package or service unit, and an inactive service is started as
before.

### Shared Lody storage

The dedicated CodeGraph engine runs as a different user, so it reads the Lody
data directory through the shared `lody` group. While
`agent_tools_lody_shared_storage_enabled` is true, which the site group
variables set for managed hosts, a root play provisions a storage root and
bind-mounts it onto `~/.lody`. Every agent-visible path stays the same, so no
worktree needs `git worktree repair`. The `LODY_DATA_DIR` setting is a
supported upstream alternative, but the role uses the bind mount so that agent,
worktree and MCP configuration paths do not change.

| Variable                                  | Default | Effect                                                              |
| ----------------------------------------- | ------- | ------------------------------------------------------------------- |
| `agent_tools_lody_shared_storage_enabled` | `false` | Back `~/.lody` with the shared storage root and guard the Lody unit |
| `agent_tools_lody_shared_storage_root`    | none    | Directory bind-mounted onto `~/.lody`; the site chooses it          |
| `agent_tools_lody_storage_migrate`        | `false` | Opt in to moving an existing populated `~/.lody` onto the root      |
| `agent_tools_lody_owner_manager_refresh`  | `true`  | Gate the user-manager restart on quiet compile admission            |

The defaults are the role defaults, apart from the root, which has none. The
site-wide group variables set the first variable to `true` and choose the root,
and the host variables of a host that migrates set
`agent_tools_lody_storage_migrate` to `true`.

A migrating run restarts the owner's `user@<uid>.service` when that manager
started without the `lody` group, because the restart is the only way to give
running user services the group. The restart stops every user service,
including compile admission, so the role first runs
`~/.local/bin/build-limits-status --json` as the owner and restarts only when
that reading is quiet: no group holds a token, no request waits, and no group
is running, draining or in server-drain.

That reading is a snapshot, not a lock. `build_limits` offers no operation that
refuses a new admission while the restart holds the decision, so a build
requested after the probe returns is admitted and then stopped by the restart.
Withhold builds for the duration of the run; nothing in the role claims to have
reserved the window. A busy supervisor stops the run with
`[lody-storage-manager-refresh-required]`. By then the migration has finished,
so a rerun cannot restart the manager: it finds `~/.lody` already mounted and
skips the migrating branch. Let the build drain, restart `user@<uid>.service`
manually, and converge again. The restart is bounded by `timeout 300`, which
covers the `systemctl` client only: if the bound fires, the run reports that
systemd continues the queued restart job and lists it, so wait for that job
rather than restarting the manager again. A host that runs no compile admission
sets `agent_tools_lody_owner_manager_refresh: false` and takes the unverified
restart; do not set it on a host that compiles code.

The storage root is owned by the owner and the `lody` group with mode `0700`.
Lody's catalogue writes set this mode on its parent, so it remains private
without interrupting CodeGraph. The role creates its `repos` child as
`owner:lody` mode `2750`, with read-only group access and default ACLs for new
worktrees. The `lody` group never gains write: the default ACL's owning-group
entry is pinned to `r-X`, and a migration removes group write from the copied
tree. The role grants nothing on the owner's home directory: the engine sees
only `repos` through a read-only bind at the original `~/.lody/repos` path in
its own mount namespace. The role writes an `/etc/fstab` bind entry from the
root onto `~/.lody`. The root's parent, such as `/data`, must support POSIX
ACLs; the role fails with `[lody-storage-acl-unsupported]` otherwise. A file
with an explicit `0600` mode stays unreadable by the engine until its mode is
corrected. Existing agent sessions keep their workspace paths; a client that
disconnected during the old permission failure must reconnect to the managed
MCP launcher. No engine or user-manager restart is needed solely for a
catalogue write.

The role refuses, before writing anything below it, a storage parent that has an
`/etc/fstab` entry but is not a mount point, and it refuses a host whose
recorded bind entry has outlived both the storage root and the data at the
mount point. Either shape would put a fresh, empty storage root on the root
filesystem and bind it over the owner's Lody directory while the real data sits
on a filesystem that is not mounted.

The role never moves existing data implicitly. A populated `~/.lody` that is
not yet backed by the storage root stops the run with
`[lody-storage-migration-required]` until the host sets
`agent_tools_lody_storage_migrate: true` for one transition run. The
[migration guide](migration-issue-331-codegraph-dedicated-user.md) describes
the migration steps, the other refusals and the post-migration checks.

While shared storage is enabled, the role also writes the drop-in
`~/.config/systemd/user/lody-daemon.service.d/zz-agent-tools-storage.conf` with
`RequiresMountsFor=%h/.lody`, `AssertPathIsMountPoint=%h/.lody`, and
`BindsTo=`/`After=` naming the owner's `~/.lody` mount unit.
`lody-daemon.service` therefore refuses to start when the bind mount is absent,
instead of writing a second, divergent data directory under the empty mount
point, and it stops if the mount is removed while it is running. The unit name
is derived with `systemd-escape`, because `BindsTo=` does not expand the `%h`
specifier. The role removes the drop-in when shared storage is disabled.
Disabling shared storage does not unmount or move any data.

### Restart behaviour

The `agent_tools` role reloads user units when the service unit or task-limit
drop-in changes. It restarts an active `lody-daemon.service` when the Bun
package or unit file changes, and starts the service when it was not active.

Those conditions are:

- The Bun global package installation loop reported that the `lody` package
  changed (e.g., installed for the first time or upgraded).
- The `lody-daemon.service` unit file was written or updated.
- The daemon was not already active when the play ran, so the service was
  started.

When none of these conditions hold, the daemon is left running without
interruption. This ensures playbook runs are idempotent: repeated execution
against an unchanged host neither restarts the service nor disrupts in-flight
sessions.

If `dev_env_enable_lody` is true but the host's `lody_auth_tokens` entry is
unavailable (the site passes it to the role as `agent_tools_lody_auth_token`,
empty when the entry is absent), the role skips login and service start work.
It does not stop an already-running daemon; stopping is reserved for hosts where
`dev_env_enable_lody` is explicitly false.

Running the playbook with `-v` prints a token-safe `lody daemon:` diagnostic
line that includes the host, service name, enabled state, token availability as
a boolean, and the selected action.

## User systemd session access

Non-interactive Ansible connections do not always inherit the managed user's
login-session environment. The `agent_tools` role therefore supplies
`XDG_RUNTIME_DIR=/run/user/<uid>` and
`DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/<uid>/bus` whenever it manages or
probes the Droid, Lody, and CodeGraph user services. This lets deployment runs
reach an existing user systemd manager without requiring an interactive login
shell.

## System Role Repairs

When `sssd-common` is installed, the `system` role restores `/var/log/sssd` if
it is missing. The directory is owned by `sssd:sssd` and uses mode `0770`. The
task passes `_default` for each SELinux context field: `seuser`, `serole`,
`setype`, and `selevel`, so the directory receives the policy-default context.

The SSSD repair leaves hosts without `sssd-common` untouched. The repair is
idempotent: once the directory matches this contract, subsequent playbook runs
report no change.

The role also persists `fs.inotify.max_user_instances=512` in
`/etc/sysctl.d/90-dev-env-inotify.conf` and applies it immediately, regardless
of whether SSSD is installed. This provides host headroom alongside the
CodeGraph daemon's default descriptor cap; see
[CodeGraph daemon CPU limits](#codegraph-daemon-cpu-limits) for the watch-usage
decision and verification commands.

### Swap policy

The role persists `vm.swappiness` in its own file,
`/etc/sysctl.d/90-dev-env-swappiness.conf`, and applies it immediately. The
kernel default of `60` pages out idle anonymous memory even when free memory is
ample: on 19 November 2026 the reference host held 3.8 of its 4 GB swap used
while about 80 GB was available. Most of that memory belonged to idle language
servers, but the resident CodeGraph engine was paged out too, and its request
latency matters to every attached agent. See
[ADR 015](adrs/adr-0015-build-host-memory-policy.md) for the decision.

| Variable                     | Default | Meaning                                          |
| ---------------------------- | ------- | ------------------------------------------------ |
| `system_vm_swappiness`       | `10`    | The value persisted, from `0` to `200` inclusive |
| `system_vm_swappiness_apply` | `true`  | Also write the value to the running kernel       |

*Table: swap policy settings for the `system` role.*

The value is validated as an integer in that inclusive range before the sysctl
drop-in is written. Per the
[kernel documentation](https://www.kernel.org/doc/html/v6.12/admin-guide/sysctl/vm.html),
swappiness is the rough relative IO cost of paging to swap against paging
file-backed pages, and `100` treats them as equally costly. At `0` the kernel
does not initiate swap until a zone's free and file-backed pages fall below its
high watermark. That is a strong preference, not a bound: the value says
nothing about how much of one process may be resident, and at low settings the
kernel reclaims page cache instead. The `codegraph-engine.service` per-service
bound is tracked separately in site issue 426.

Overrides must be typed. Ansible's `-e` form passes strings, so
`-e system_vm_swappiness=20` reaches the role as `"20"` and is rejected; the
rejection message names the variable and the value it received. Pass a typed
value instead:

```bash
ansible-playbook -i ansible/inventory.ini ansible/site.yml \
  -e '{"system_vm_swappiness": 20}'
```

With `system_vm_swappiness_apply: false` the run writes only the drop-in. The
running kernel keeps its value until the next boot, when
`systemd-sysctl.service` loads `/etc/sysctl.d/90-dev-env-swappiness.conf`. The
rootless Molecule scenario uses that flag because `vm.swappiness` is not
namespaced: writing it inside a container would change the policy for every
process on the host.

The filename matters. `sysctl.d` sorts every file by name across `/etc`, `/run`,
`/usr/local/lib` and `/usr/lib`, and the lexicographically latest entry for a
key wins. A file in `/etc` with the same name as a vendor file replaces that
file outright, and a later-named file such as `/etc/sysctl.d/99-tuning.conf`
overrides individual keys. Nothing in this repository writes such a file, so an
override can only come from an operator or a package. A tuned profile with a
`[sysctl]` stanza setting `vm.swappiness` can rewrite the value at profile
load, after `systemd-sysctl.service` has run.

Verify on a managed host:

```bash
sysctl vm.swappiness
# vm.swappiness = 10
cat /etc/sysctl.d/90-dev-env-swappiness.conf
# vm.swappiness=10
```

Repeat both checks after a reboot. A different live value there, while this
file still reads `vm.swappiness=10`, has two usual causes: a later-sorted entry
replaced the key while `systemd-sysctl.service` was loading the directory, or a
tuned profile or another tool rewrote it afterwards. Search every directory for
the first, record `tuned-adm active` for the second, and resolve the conflict
before relying on the drop-in:

```bash
grep -r swappiness /etc/sysctl.d /run/sysctl.d /usr/local/lib/sysctl.d \
  /usr/lib/sysctl.d
```

Lowering swappiness changes where the kernel looks for free memory; it does not
return pages that are already swapped out. If the swap device must be emptied,
cycle it when memory is genuinely available, never under pressure:

```bash
sudo swapoff /dev/md0 && sudo swapon /dev/md0
```

To roll back, set `system_vm_swappiness: 60`, the kernel default, keep
`system_vm_swappiness_apply: true`, and rerun the playbook. That rewrites the
drop-in and updates the running kernel. Deleting the drop-in alone does not
roll back, because the next playbook run re-creates it. To take the setting out
of the role's hands on one host, delete the drop-in, write the value by hand
with `echo 60 | sudo tee /proc/sys/vm/swappiness`, and keep the host out of
later `system` role runs.

The role also persists the transparent huge page (THP) defrag policy in
`/etc/tmpfiles.d/90-dev-env-thp.conf`, which `systemd-tmpfiles-setup.service`
writes to `/sys/kernel/mm/transparent_hugepage/defrag` at every boot. The
default, `defer+madvise`, was applied at runtime during the soft-lockup storm
on the reference host, in which concurrent mold links were implicated. The
compaction stall rate was 356/s before and 22/s after that change; the drop
accompanied it and is not attributed to it alone. Post-reboot and load results
are still pending; see [ADR 015](adrs/adr-0015-build-host-memory-policy.md).
The role leaves the `enabled` control alone.

| Variable                  | Default         | Meaning                                                   |
| ------------------------- | --------------- | --------------------------------------------------------- |
| `system_thp_defrag`       | `defer+madvise` | `always`, `defer`, `defer+madvise`, `madvise` or `never`  |
| `system_thp_defrag_apply` | `true`          | Also write the mode to the running kernel when it differs |

*Table: transparent huge page settings for the `system` role.*

After a reboot, confirm the mode is still bracketed as active:

```bash
cat /sys/kernel/mm/transparent_hugepage/defrag
# always defer [defer+madvise] madvise never
```

If another tool, such as a tuned profile, shows a different mode there, it
rewrote the control after boot; record `tuned-adm active` and resolve the
conflict before relying on the drop-in.

The
[0.2.0 build-host memory policy migration note](migration-0.2.0-build-host-memory-policy.md)
collects the THP and serialized-link changes, the pre-provisioning clean-up,
and the rollback steps in one place.

To roll back, set `system_thp_defrag: madvise`, the kernel default, keep
`system_thp_defrag_apply: true`, its default, and rerun the playbook; it
rewrites the drop-in and applies the mode at once. With
`system_thp_defrag_apply: false` the run rewrites only the drop-in, and the
running kernel keeps its mode until the next boot. Deleting the drop-in alone
does not roll back, because the next playbook run re-creates it. To take the
setting out of the role's hands on one host, delete
`/etc/tmpfiles.d/90-dev-env-thp.conf` and write the mode by hand with
`echo madvise | sudo tee /sys/kernel/mm/transparent_hugepage/defrag`, and keep
the host out of later `system` role runs.

### Pressure Stall Information

The EL10 6.12 kernel builds Pressure Stall Information (PSI) in but disables it
by default (`CONFIG_PSI=y`, `CONFIG_PSI_DEFAULT_DISABLED=y`), so on a stock host
`/proc/pressure` does not exist and no cgroup has `*.pressure` files. Tools
that read pressure, such as the sysdoctor "Pressure metrics" row, systemd-oomd
with `ManagedOOMMemoryPressure=` and PSI triggers, then have nothing to read.
The role adds the kernel argument `psi=1` to every boot entry, so the next boot
enables PSI.

| Variable             | Default | Meaning                                             |
| -------------------- | ------- | --------------------------------------------------- |
| `system_psi_enabled` | `true`  | Add `psi=1` to the boot entries; `false` removes it |

*Table: Pressure Stall Information setting for the `system` role.*

**The role never reboots.** It edits boot configuration only, so a changed run
leaves the running kernel as it was and the operator chooses the reboot window.
While the running kernel disagrees with the boot configuration, every run:

- prints a "Reboot required" warning;
- sets the `system_psi_reboot_required` fact; and
- keeps the marker file `/run/psi-reboot-required`. `/run` is a tmpfs, so the
  reboot removes the marker. A host without `grubby` skips the step and so
  never clears the marker either: one left by an earlier run stays until the
  next reboot.

The role needs `grubby` to edit boot entries. On a host without it, the role
skips the whole step instead of failing the run. It prints a warning only when
`system_psi_enabled` is true; with it false the skip is silent, so silence does
not mean `psi=1` was removed.

The role updates the boot entries with
`grubby --update-kernel=ALL --args=psi=1`, but only when an entry lacks the
argument, so a second run changes nothing. Kernels installed later keep the
argument through `/etc/kernel/cmdline`, which `kernel-install` reads, and the
`GRUB_CMDLINE_LINUX` assignment in `/etc/default/grub`. The role edits those
two files only when they already exist and, for GRUB, only when the assignment
is one double-quoted value (a single-quoted, unquoted or commented one is left
unchanged); it never creates them. If `/etc/kernel/cmdline` is absent,
`kernel-install` derives new entries from the running command line, so they gain
`psi=1` only after the first reboot. Check mode (`--check`) reads the real
boot entries, reports the pending change and writes nothing, including the
marker.

To verify after the reboot:

```bash
grep -o 'psi=1' /proc/cmdline
ls /proc/pressure
# cpu  io  memory
cat /sys/fs/cgroup/user.slice/memory.pressure
```

All three `/proc/pressure` files and the cgroup `memory.pressure` file must
exist. PSI is cheap, and the major distributions that enable it by default
accept that cost.

To switch it off, set `system_psi_enabled: false` and rerun the playbook. The
role removes `psi=1` from the same places and reports a pending reboot while
the running kernel still has it. An operator-set `psi=0` is left alone when
disabling; enabling replaces it with `psi=1`. To check what the next boot will
use without rebooting:

```bash
sudo grubby --info=ALL | grep '^args='
```

### Journal retention

The role writes `/etc/systemd/journald.conf.d/60-dev-env-retention.conf` to
raise the journal's disk budget above the stock cap. The stock cap is 10% of
the journal's file system, at most 4 GiB, for the default journal namespace; a
journal configured by a separate `journald@NAMESPACE.conf` reads its own
drop-ins and is not bounded by this value. On 13 November 2026 that retained
about 21 hours of history: a Lody crash rotated out before its `[event-loop]`
and `[GC]` lines, the only record of its WebAssembly heap growth, could be
exported for an upstream report.

| Variable                        | Default | Meaning                                 |
| ------------------------------- | ------- | --------------------------------------- |
| `system_journald_max_use`       | `32G`   | The `SystemMaxUse` value persisted      |
| `system_journald_keep_free`     | `100G`  | The `SystemKeepFree` value persisted    |
| `system_journald_max_file_size` | `1G`    | The `SystemMaxFileSize` value persisted |
| `system_journald_max_files`     | `100`   | The `SystemMaxFiles` value persisted    |
| `system_journald_apply`         | `true`  | Restart an active daemon after a change |

*Table: journald retention settings for the `system` role.*

Both sizes are strings. They accept a positive decimal integer of at most five
digits, with an optional `K`, `M`, `G` or `T` suffix; the suffix is a binary
unit, so `1G` is 1024 MiB. A bare number is bytes, so give a unit for a
retention limit. `system_journald_max_files` is a positive integer from 1 to
100000. `system_journald_max_use` must be at least `1M` and at least twice
`system_journald_max_file_size`; journald raises a smaller budget to twice its
512 KiB file minimum. `system_journald_max_file_size` must be between `512K` and
`4G`; journald raises a smaller file size to 512 KiB and caps a compact-mode
file at 4 GiB. journald also rounds both sizes up to the system page size
before applying the two-file rule. The effective file size can be up to one
page larger than requested, and the effective total can be up to two pages
larger when journald raises it to twice the aligned file size; on 4 KiB pages
the `1026K`/`513K` pair grows by 6,144 bytes. The `4G` cap is one byte below 4
GiB. A value outside either grammar, below the floor, or outside those systemd
bounds fails before the role writes anything:

```text
[system-journald-invalid-size] system_journald_max_use must be a positive
decimal size of at most five digits, with an optional K, M, G or T suffix; got
'0'.
```

The two file limits matter independently. systemd's default `SystemMaxFileSize`
is one eighth of `SystemMaxUse`, capped at 128 MiB, and `SystemMaxFiles`
defaults to 100. Together they would vacuum archived history at about 12.5 GiB,
roughly two days at the observed rate, even with a 32 GiB `SystemMaxUse`. The
managed `1G` file size and 100-file count leave the 32 GiB budget in charge.

journald reads drop-ins from `/etc/systemd/journald.conf.d`, `/run/...`,
`/usr/local/lib/...` and `/usr/lib/...` in lexicographic filename order,
regardless of directory, and the last assignment of a single-valued option
wins. The managed `60-` file therefore overrides a lower-precedence file such
as an operator's `10-tuning.conf`; a file sorted later, such as
`90-tuning.conf`, overrides it in turn. The role edits neither the vendor
`/etc/systemd/journald.conf` nor any other drop-in.

`system_journald_apply: false` still writes the drop-in but never restarts the
daemon. The handler restarts `systemd-journald` only when the drop-in changes,
the flag is true, check mode is off, and the service is active. A stopped
daemon is left stopped and reads the drop-in when it next starts. A unit in the
`failed` state is started and confirmed active, even when the failure predates
this run: the role treats a failed journal daemon as a fault to recover, not as
an operator stop. The one-time restart during the first provisioning run does
not interrupt SSH sessions. The role records the drop-in checksum in a
pending-activation marker before every write and clears it when the write
changes nothing, so a completed no-op does not restart journald. An outstanding
write is recorded as `pending`; a run stopped before the outcome is recorded
therefore schedules one activation, because the role cannot prove the template
was a no-op. If the template changes the drop-in, including a mode-only repair,
it records a `changed` outcome that the next run retries even when the checksum
and timestamp match. The handler marks the marker `activating` before touching
the service and clears it only after a confirmed activation, while a
last-restart stamp records success. If the restart itself fails, the play stops
and leaves the marker, so the next run retries the activation even though the
drop-in is unchanged. That retry restarts a unit that stayed active and starts
a unit the failed restart left failed. If the drop-in changed without a newer
timestamp, or only its mode was repaired, the marker still drives the retry. A
restart that returns success but leaves the unit `failed` is caught by a fresh
probe and also fails the play; a recovery start that does not confirm `active`
fails the play. If a start fails, correct the fault and run
`sudo systemctl start systemd-journald.service` before rerunning. `try-restart`
does not start a non-running unit.

The limits apply to persistent journal files under `/var/log/journal`. With
`Storage=auto`, journald uses persistent storage only when `/var/log/journal`
exists; not every image creates that directory. `journalctl --disk-usage`
reports the combined footprint of active and archived files, so it does not
distinguish runtime from persistent storage on its own. Run
`journalctl --header` (or `ls /var/log/journal`) to identify the journal files
and their paths. Read `systemd-analyze cat-config systemd/journald.conf` for
`Storage=` and check that new entries reach a persistent file, not merely that
one exists: an old file can remain under `/var/log/journal` after storage
changes to `volatile`, while new entries go to `/run`. Compare the newest
persistent file's timestamp with the current time:

```bash
ls -lt /var/log/journal/*/system.journal | head -1
```

- With `Storage=none`, storage is disabled, so no retention limit can keep
  history. Set `Storage=auto` or `Storage=persistent` in an operator-owned
  drop-in sorted after the file that assigns `none`.
- With `Storage=volatile`, entries live only in `/run`. Set `Storage=auto` or
  `Storage=persistent` the same way.
- After choosing `Storage=auto`, create `/var/log/journal` when it is missing,
  or correct an existing but unwritable directory:

  ```bash
  sudo install -d -o root -g systemd-journal -m 2755 /var/log/journal
  ```

With persistent storage configured, restart the daemon, run
`sudo journalctl --flush`, and confirm the newest persistent file is current
before expecting multi-day history:

```bash
sudo systemctl restart systemd-journald.service
sudo journalctl --flush
ls -lt /var/log/journal/*/system.journal | head -1
```

The flush moves volatile entries into the persistent journal; a restart alone
does not reliably do so. This role does not set `Storage=`; it manages only the
retention limits.

The cap limits disk space, not time. In one measured hour the user journal
received 318,667 entries of about 830 bytes each, which is roughly 6.3 GB per
day. At that rate 32 GiB keeps about five days, while the previous 4 GiB cap
kept about 16 hours. A higher log rate, a larger average entry, or a full disk
that trips `SystemKeepFree` shortens retention. journald deletes whole archived
files, so the space in use can briefly exceed the cap.

Verify the persisted and effective source values:

```bash
systemd-analyze cat-config systemd/journald.conf
journalctl --disk-usage
journalctl --header
journalctl --user -n +1 -o short-iso
```

`cat-config` lists the merged configuration sources and their order; it proves
which assignment is last, not which values the running daemon loaded.
`--disk-usage` reports the combined footprint of active and archived files, not
how long that footprint will last. `--header` lists the journal files, their
paths and their timestamps; an old file under `/var/log/journal` does not prove
that new entries are written there. The last command prints the oldest retained
user-journal entry; run it as the owner. A timestamp older than three days
shows the retained window reaches back that far, but one old entry does not
prove the intervening history is continuous. After normal build load, record
the oldest and newest timestamps and the entry count for the window (for
example with `journalctl --user --since ... --until ...`), and report any gaps;
that window, not one entry, is the acceptance evidence. The check says nothing
about a future higher log rate.

To roll back, set `system_journald_max_use: 4G` and
`system_journald_max_file_size: 1G`, keep `system_journald_apply: true`, and,
if needed, set `system_journald_keep_free` to the stock-calculated value, then
rerun the playbook. The role rewrites the drop-in and restarts an active
daemon; existing journal files stay, so the smaller cap takes effect as
journald vacuums archived files. Deleting the drop-in alone does not roll back,
because the next playbook run re-creates it. To take journald out of the role's
hands on one host, delete the drop-in, set the limits by hand, and keep that
host out of later `system` role runs.

### Returning journald to disk after a low-space spell

When the file system holding `/var/log/journal` is too full for journald to
create a new system journal file, journald logs to memory only, under
`/run/log/journal`, and deletes its `/run/systemd/journal/flushed` flag. It
looks for the system journal again only while that flag exists, so it never
goes back to disk by itself, even after space is freed. A memory journal is
small and rotates quickly, so a host can lose many hours of logs this way.
`journalctl --flush` is the supported way back.

The role installs a root-owned timer, `df12-journald-flush-recovery.timer`,
that runs `journalctl --flush` when all of these hold: persistent storage is
configured (`Storage=persistent`, or `Storage=auto` with `/var/log/journal`
present); the flag is absent and a runtime journal exists; the boot-time flush
service has finished; and the file system has room for the effective
`SystemKeepFree` reserve, the whole runtime journal and one more journal file.
On any other host, including one with volatile storage, the check ends at its
first test and the run logs nothing. The timer is on by default, because a large
`SystemKeepFree` is what makes the fallback likely, and the role's other
journald settings are on by default for the same reason. The
[0.2.0 journald flush recovery migration note](migration-0.2.0-journald-flush-recovery.md)
lists what changes on an existing host.

| Variable                                 | Default  | Meaning                                       |
| ---------------------------------------- | -------- | --------------------------------------------- |
| `system_journald_flush_recovery`         | `true`   | Install the timer; `false` removes it         |
| `system_journald_flush_interval`         | `5min`   | Delay after boot, and between checks          |
| `system_journald_flush_max_runtime_size` | `512M`   | The largest runtime journal flushed in one go |
| `system_journald_flush_oversize`         | `refuse` | `refuse`, or `shed` the oldest archived files |
| `system_journald_flush_backoff_seconds`  | `3600`   | Wait after a failed attempt before the next   |

*Table: journald flush recovery settings for the `system` role.*

Every line the timer logs carries the identifier `journald-flush-recovery`:

```bash
journalctl -t journald-flush-recovery
journalctl -t journald-flush-recovery -p err
```

A line that starts `flushed` records a flush, with the size flushed, the time
it took and the space left. A line that starts `waiting` says, once per spell,
that journald is in memory-only mode and what free space the timer needs; later
checks stay silent until the state changes. A line that starts `FAILED` is an
error and leaves the unit failed. The timer does not free disk space, and it
does not touch any other log sink.

The threshold is far above the point where journald stopped. journald stops
when free space cannot cover one new journal file; the timer resumes only when
the reserve, the runtime journal and one file fit. Resuming that high means the
flush does not push older persistent logs out to make room, and a host that is
still short of space does not flush, fall back and flush again.

journald copies the whole runtime journal in one pass of its event loop and
pings its watchdog (`WatchdogSec`, three minutes by default) only between
passes. A flush that takes longer is killed, and journald restarts. The time
grows with the number of entries in the runtime journal, which `RuntimeMaxUse`
bounds. In the container experiments behind these defaults a flush ran at about
100,000 entries a second on an idle host; a loaded disk is several times
slower, so the role flushes a runtime journal up to `512M` and treats a larger
one under `system_journald_flush_oversize`. With `refuse`, the timer logs
`FAILED` and leaves the journal for an operator. With `shed`, it deletes the
oldest archived files of the default runtime journal down to the limit (never
the active file, a namespace journal or the persistent journal), logs how much
it discarded and what is left, and flushes the rest only if the journal is then
within the limit. When the files journald is writing to are already above the
limit, shedding cannot help, so it deletes nothing and refuses; a vacuum that
fails or falls short ends in a `FAILED` line without a flush. If a flush still
kills journald, the `FAILED` line says journald was restarted, probably by its
watchdog, and the timer waits `system_journald_flush_backoff_seconds` before
trying again, because each kill leaves a core dump. The role does not change
`WatchdogSec`.

journald caches how much free space the file system has for 30 seconds, and a
flush vacuums older persistent journal files down to the limit that cache
implies. A flush straight after space is freed can therefore delete the oldest
persistent entries although the disk has room. The timer avoids this: the first
check that finds enough room records the time and logs a `waiting 31 seconds`
line without flushing, and a later check flushes only if the room has been
there for at least 31 seconds. A flush therefore follows the freeing of space
within two timer intervals and two minutes, plus the time the checks themselves
take: about twelve minutes at the default of five. A check may run just before
the space is freed, so only the next one records the time and the one after it
flushes, and systemd may start each check up to a minute late (the timer keeps
the default `AccuracySec`). An interval shorter than 31 seconds can add up to
31 seconds to that bound, and a back-off after a failed attempt delays the
flush further. The wait starts again whenever a check finds the room gone. One
case is not covered: space that is lost and freed again between two checks,
less than 31 seconds before the later one, looks like old room. A manual
`journalctl --flush` has no such wait, so after freeing space, leave the flush
to the timer.

To opt out, set `system_journald_flush_recovery: false` and rerun the playbook;
the role stops the timer and removes the units and script. To flush by hand, run
`sudo journalctl --flush`; check the runtime journal's size first with
`du -sh /run/log/journal`.

Journal retention is not a guarantee for compile-admission metrics. journald
rate limits and vacuuming can lose records, and the bounded
[metrics consumer](#metrics) reports the readable window rather than promising
that a record survives. See
[ADR 013](adrs/adr-0013-compile-admission-metrics.md) for the trust boundary.

The
[0.2.0 journald retention migration note](migration-0.2.0-journald-retention.md)
collects the one-time restart, disk-budget change and troubleshooting steps.

## Git

The `git` role configures `owner_user`'s global Git configuration only; it
leaves root's Git configuration untouched. The role applies the settings named
by `git_settings`, a list that is empty by default; the site's list is in
`ansible/group_vars/all/git.yml`. Provisioning no longer sets a global
`diff.external`, so ordinary `git diff` stays a replayable patch. The
`packages` role still installs Difftastic, which provides `difft`.

Use the opt-in alias for a semantic, human-readable diff:

```bash
git difft
```

The alias expands to `-c diff.external=difft diff`, so it enables the external
tool for that invocation only.

Verify the result as `owner_user`:

```bash
git config --global --get-all diff.external
git config --global --get-all alias.difft
```

The first command prints nothing and exits with status `1`, meaning the key is
absent. The second prints exactly `-c diff.external=difft diff`.

If a `diff.external` value is inherited from a file included by the global
configuration, the role reports it and leaves the included file unmanaged.
Remove the setting from the included file to stop ambient external diffs.

See [Git configuration](git-configuration.md) for migration and regression
coverage.

## System Packages

The `packages` role enables the CRB and EPEL repositories and installs the RPM
packages named by `packages_dnf_packages`, a list that is empty by default. The
site's list is maintained in `ansible/group_vars/all/packages.yml`; add new
packages there.

The following packages are currently provisioned:

- `ninja-build` — provides the `ninja` binary, required when projects use
  Ninja as their build backend (e.g. Meson, or CMake configured with
  `-G Ninja`).
- `htop` — provides an interactive process viewer for inspecting CPU, memory,
  and process state on managed hosts.
- `python3-httpx` — provides the HTTP client used by the CodeRabbit CLI
  installer.
- `unzip` — extracts zip archives for tooling that still depends on an
  external extractor.
- `ncdu` — disk-usage analyser.
- `valgrind` — memory-error detector and profiler.
- `bpftrace` — dynamic tracing with eBPF.
- `lsof` — lists open files and network connections.
- `iotop-c` — interactive I/O monitor, the Rocky 10 variant of iotop.
- `bat` — `cat` replacement with syntax highlighting.
- `strace` — system-call tracer.
- `tcpdump` — network-packet analyser.
- `lldb` — LLVM debugger.
- `fzf` — fuzzy finder for the shell.
- `perf` — Linux performance profiler.
- `bubblewrap` — unprivileged sandboxing. The package provides the `bwrap`
  binary, which by default creates a new mount namespace; an unprivileged run
  also uses a user namespace, and `--unshare-pid`, `--unshare-net` and the other
  `--unshare-*` options isolate further namespaces.
- `dotnet-sdk-8.0` — provides the .NET 8 SDK used by Dafny and C#
  compilation targets.
- `cmake` — cross-platform build-system generator, paired with the existing
  `ninja-build` backend.
- `clang-tools-extra` — supplies `clang-tidy`, `clang-format`, and `clangd`
  for C and C++ linting, formatting, and editor language-server support.
- `gtest-devel` and `gmock-devel` — GoogleTest and GoogleMock headers and
  libraries for C++ unit and interaction tests.
- `rpm-build` — provides the `rpmbuild` binary for building RPM packages from
  spec files. Note the package is named `rpm-build`; `rpmbuild` alone is the
  binary and does not resolve as a DNF package name.
- `mock` — builds RPMs in clean, reproducible chroots. It refuses to build for
  users outside the `mock` group, so the `user` role appends the owner user to
  that group; the `packages` role runs first in `ansible/site.yml`, so the
  group already exists by the time the owner user joins it.
- `rpminspect` and `rpminspect-data-generic` — analyse built RPMs for policy
  and packaging-convention violations. `rpminspect` ships only the binary and
  refuses to run without a configuration file; `rpminspect-data-generic`
  supplies `/usr/share/rpminspect/generic.yaml` and tracks the tool version
  (both 2.1). The generic data ships no vendor default, so invocations must
  pass the config explicitly, e.g.
  `rpminspect -c /usr/share/rpminspect/generic.yaml`. The vendor-specific
  `rpminspect-data-centos` is deliberately not used: it is pinned at 1.4
  against the 2.1 tool and requires `libabigail`, which neither Rocky 10 nor
  EPEL 10 provides, so requesting it fails the entire DNF transaction.
- `tmt` and `tmt+provision-container` — the Test Management Tool along with
  its container provisioner, so test plans can be run against podman-backed
  guests without a virtual machine.
- `ffmpeg-free` — the FFmpeg multimedia framework, providing the `ffmpeg`
  transcoder and the `ffprobe` stream inspector. EPEL builds it under Fedora's
  free-codec policy rather than as RPM Fusion's full build, but it still
  carries the `mpeg4` encoder and decoder and the `ppm` and `rawvideo` encoders
  that BeatCue's real-media fixtures use. The `packages` Molecule scenario
  asserts that codec set, so a later build that drops a codec fails the gate
  rather than the media tier.

`mock`, `rpminspect`, `rpminspect-data-generic`, `tmt`,
`tmt+provision-container`, `gtest-devel`, `gmock-devel`, and `ffmpeg-free` come
from EPEL, which the role enables before the install task runs.

## GitHub CLI

The `packages` role installs `gh` from GitHub's official `gh-cli` RPM
repository instead of EPEL. EPEL's build lags the releases that the agents'
CI-watching guidance needs: `gh event listen` (Event Streams) first ships in
2.105.0. The general package list therefore no longer contains `gh`; the role's
`tasks/github_cli.yml` owns it.

The role:

- downloads GitHub's signing key to `/etc/pki/rpm-gpg/RPM-GPG-KEY-gh-cli` and
  refuses any file whose SHA-256 differs from the one GitHub publishes. The
  file holds two keys, fingerprints `2C6106201985B60E6C7AC87323F3D4EA75716059`
  and `7F38BBB59D064DBCB3D84D725612B36462313325`; the checksum pins both, the
  role verifies the first before import, imports any published key still
  missing from the RPM keyring, and then confirms both are present. Packages
  are currently signed by the second key;
- writes `/etc/yum.repos.d/gh-cli.repo` with `gpgcheck=1` and the verified key
  file as its `gpgkey`. GitHub's own repository file does not set
  `repo_gpgcheck`, and neither does the role;
- installs `gh >= 2.105.0` with the `epel*` repositories disabled and `gh-cli`
  explicitly enabled for that one transaction. Other repositories, such as
  BaseOS, stay enabled so dependencies still resolve. EPEL's repository file is
  left alone, so every other package still resolves as before, and a missing
  upstream package fails the run instead of falling back to EPEL;
- replaces a `gh` installed from another source. An EPEL `gh` that already
  meets the minimum would satisfy the version constraint and be left alone, so
  the role also reads the installed package's signature and the repository dnf
  recorded as its origin. When it was not signed by one of the pinned GitHub
  keys, the role runs `dnf distro-sync gh` with `epel*` disabled and `gh-cli`
  enabled, which moves the host to the `gh-cli` build even if that is a
  downgrade. When it is GitHub-signed but came from somewhere else, such as a
  local RPM file (recorded as `@commandline`), distro-sync would have nothing
  to do for an identical build, so the role runs `dnf reinstall gh` from
  `gh-cli` instead. If `gh-cli` does not carry that exact build, the run fails;
- asserts that exactly one `gh` is installed, that its version meets the
  minimum, that it is signed by a pinned GitHub key, and that dnf records
  `gh-cli` as its origin.

A host that already has EPEL's `gh` therefore ends with the single upstream
package, whatever EPEL's version, and a second run changes nothing. The role
never reads or writes `~/.config/gh` or any GitHub credentials. See the
[migration guide](migration-issue-502-github-cli-upstream.md) for the operator
steps on an existing host.

| Variable                      | Default                  | Effect                                                                                                                          |
| ----------------------------- | ------------------------ | ------------------------------------------------------------------------------------------------------------------------------- |
| `packages_gh_manage_upstream` | `true`                   | Manage the repository and key. When `false`, `gh` is installed from the repositories already enabled and no version check runs. |
| `packages_gh_minimum_version` | `2.105.0`                | Lowest acceptable version; the run fails if the repository cannot supply it.                                                    |
| `packages_gh_key_sha256`      | GitHub's published value | Checksum the key file must match. Update it with the fingerprints if GitHub rotates the key.                                    |

To check provenance on a host:

```bash
rpm -qi gh | grep -E '^(Version|Packager|Source RPM)'
dnf repoquery --installed --qf '%{from_repo}' gh   # gh-cli
gh --version
```

### Rolling back to EPEL

Set `packages_gh_manage_upstream: false` for the host so that later runs stop
managing the repository, then on the host:

```bash
sudo rm /etc/yum.repos.d/gh-cli.repo /etc/pki/rpm-gpg/RPM-GPG-KEY-gh-cli
rpm -qa gpg-pubkey --qf '%{NAME}-%{VERSION}-%{RELEASE} %{SUMMARY}\n' | grep 'GitHub CLI'
sudo rpm -e <each gpg-pubkey name listed above>
sudo dnf clean metadata
sudo dnf distro-sync gh
```

`dnf distro-sync gh` replaces the upstream package with the version in the
remaining enabled repositories (EPEL), downgrading if necessary. The result has
`from_repo` `epel`, and `gh event listen` is then absent until EPEL catches up.
User configuration is untouched throughout.

### Missing command or missing Event Streams access

The two failures look different:

- A CLI that is too old lacks the command. `gh event listen --help` prints
  `unknown command "event" for "gh"`, and `gh --version` reports below 2.105.0.
  Fix the package, not the account.
- A current CLI always answers `gh event listen --help` with usage, even with no
  credentials and no preview access. Without a token,
  `gh event listen --resource <pull request URL> --event <type>` asks you to run
  `gh auth login`; with a rejected token it reports
  `HTTP 401: Bad credentials` from `api.github.com/event-subscriptions`. An
  account without the Event Streams preview is refused by that endpoint after
  authentication, so the failure is an HTTP error from `event-subscriptions`
  rather than an unknown command.

The Molecule scenarios therefore assert only that `gh event listen --help`
succeeds without credentials; they never need preview access. GitHub states the
exact refusal an unenrolled account receives; this guide does not record it,
because it was not observed.

## Waiting for CI with vk watch

[`vk watch`](https://github.com/leynos/vk/blob/main/docs/users-guide.md) waits
for a pull request's checks and signs in as a GitHub App, so the wait spends
the App's request allowance and not the user's. The opt-in
`df12.workstation.vk_watch` role installs the App's private key and names the
App; it does not install `vk`.

Set `vk_watch_app_id` to the App's ID, and map `vk_watch_private_key` from a
secrets store. The role changes nothing until both are set. A value that is not
a private key stops the run and leaves the installed key in place. The
[role README](../ansible/ansible_collections/df12/workstation/roles/vk_watch/README.md)
lists the variables and gives an example play.

## .NET Global Tools

`make check` reports Dafny installation and update decisions without asserting
the results of .NET tool commands that the dry run skips. The Dafny
installation state reports a planned change in check mode only when the pinned
tool is missing or an installed version needs updating. It reports no change
when the installed tool already matches the pinned release.

The `dafny` role installs Dafny as a user-scoped .NET global tool pinned to
version `4.11.0`:

```bash
dotnet tool install --global dafny --version 4.11.0
```

The `packages` role installs `dotnet-sdk-8.0` before user roles run. The
`dafny` role reads the reported version of any existing `~/.dotnet/tools/dafny`
executable, extracts its version token, and updates it whenever that version
falls outside the pinned `4.11.0` release family: it matches the three-part
`4.11.0` version while accepting an optional fourth build component, such as
`4.11.0.60312`, as already within the family, so only a genuinely different
version triggers a reinstallation. It also links Dafny to `~/.local/bin/dafny`,
which is already part of the managed user `PATH`.

## bash_completion

The `bash_completion` role installs bash-completion from a pinned RPM built by
the `leynos/bash-completions-rpm` release pipeline. It runs in the `servers`
play in `ansible/site.yml`, after `packages`, so every managed server receives
the same pinned bash-completion.

The Rocky 10 repositories ship bash-completion 2.11, which predates the
`_comp_` API and the on-demand completion loader that current completion
scripts expect. The pinned build installs upstream 2.18.0 and keeps the distro's
`Epoch: 1`, so it upgrades cleanly over the Rocky RPM and is not superseded by
a later `dnf upgrade`.

Installation is idempotent: the role compares the installed
`Epoch:Version-Release` against the pin and only downloads and installs the RPM
when they differ. Running the playbook with `--check` reports the pending
install and makes no changes.

The release RPMs are unsigned, so the DNF install sets
`disable_gpg_check: true`. Integrity rests instead on a SHA256 checksum
verified at download time, so `bash_completion_checksum` is the control that
makes the installation trustworthy.

The role exposes the following overridable variables:

| Variable                      | Default           | Purpose                                            |
| ----------------------------- | ----------------- | -------------------------------------------------- |
| `bash_completion_version`     | `2.18.0`          | Upstream bash-completion version to install.       |
| `bash_completion_rpm_release` | `1.el10`          | RPM release component of the pinned package.       |
| `bash_completion_release_tag` | `v2.18.0-1`       | GitHub release the asset is fetched from.          |
| `bash_completion_checksum`    | (pinned SHA256)   | SHA256 of the release asset; update with the tag.  |
| `bash_completion_evr`         | `1:2.18.0-1.el10` | Expected `Epoch:Version-Release` after installing. |

## Upstream Binary Tools

Some developer tools are neither available from the Rocky 10 DNF repositories
nor distributed as Rust crates. These are installed from pinned upstream binary
releases with checksum verification rather than through DNF or `cargo-binstall`.

Every external download in the repository — these tools, and the pinned
archives installed by `node_packages`, `infra_tools`, and `uv_tools` — is
bounded. The request carries an explicit timeout (30 seconds by default), and a
stalled connection or transient upstream error is retried three times, five
seconds apart, before the task fails. Checksum verification still runs on every
attempt, and exhausting the retries fails the deployment with the download
diagnostics rather than continuing with a missing or unverified artefact. Each
role exposes `<role>_download_timeout`, `<role>_download_retries`, and
`<role>_download_delay` for hosts that need a different bound; `infra_tools`
shares one set across its TFLint and Conftest archives.

For TFLint and Conftest, `make check` reads installed versions and reports
planned upgrades without downloading or extracting archives. A missing or
outdated tool is planned only after the role confirms that the host
architecture has a pinned build and checksum, so an unsupported architecture
fails the run with the pin diagnostic rather than reporting an installation it
could not perform. If an existing executable cannot report its version, the dry
run fails with the command error so an uncertain upgrade is not presented as a
reliable plan.

- `shellcheck` — shell-script static analyser, installed on Rocky 10 from a
  pinned upstream binary release because the DNF package is unavailable. The
  `shellcheck` role downloads the official static `linux.<arch>.tar.xz`
  release, verifies its SHA256 checksum, installs it under
  `/opt/shellcheck/<version>/shellcheck`, and exposes it on `PATH` as the
  `/usr/local/bin/shellcheck` symlink. On hosts converged before this change,
  the role also removes any previously DNF-managed `shellcheck` RPM so
  ShellCheck is no longer updated through DNF. Set
  `shellcheck_download_timeout` (default `30` seconds) to bound each request,
  `shellcheck_download_retries` (default `3`) to bound retries for transient
  checksum-verified archive-download failures, and `shellcheck_download_delay`
  (default `5` seconds) to set the delay between attempts. `make check`
  previews installation changes; version verification runs during an actual
  deployment. On a fresh host, the preview reports the pending installation
  without attempting extraction into directories that the dry run has not
  created.

## Rust toolchain (rustup)

The `rustup` role installs the Rust toolchain by running the official
`rustup-init` bootstrapper. It is idempotent: if
`{{ rustup_cargo_home }}/.cargo/bin/cargo` already exists, is a regular file,
and is executable, the role skips the download and installation entirely, so
re-running the playbook on a provisioned host makes no changes.

Cargo detection uses a filesystem `stat` of
`{{ rustup_cargo_home }}/.cargo/bin/cargo`, not a `command -v cargo` PATH
probe. A PATH probe fails in Ansible's non-login shell, where
`{{ rustup_cargo_home }}/.cargo/env` has not extended `PATH`, which previously
caused the role to re-install rustup on every run (issue #79); the `stat` check
is independent of `PATH` and so detects an existing toolchain correctly.

Running the playbook with `-v` prints two diagnostic lines for the role:

- A `cargo detection: path=…` line with `exists=`, `isreg=`, and
  `executable=` fields — whether cargo was found at the detection path, is a
  regular file, and is executable.
- `rustup install: skipped (cargo already present)` or
  `rustup install: completed` — whether the bootstrap ran.

The role exposes two user-facing variables:

| Variable              | Default                  | Purpose                                                                                                                                                                                                          |
| --------------------- | ------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `rustup_cargo_home`   | `{{ ansible_env.HOME }}` | Override to support `become` or non-standard home directories.                                                                                                                                                   |
| `rustup_init_version` | (pinned in defaults)     | Semver pin for rustup-init; update alongside `rustup_init_checksums`. It only affects first-time bootstrap, so remove an existing toolchain or run the updater separately to change an already provisioned host. |

## Rust Glancer for Claude Code

The `rust_glancer` role installs the
[Rust Glancer](https://github.com/rust-glancer/rust-glancer) language server
and registers it with Claude Code, so new sessions answer go-to-definition and
find-references for Rust through Rust Glancer rather than the rust-analyzer
plugin: Rust Glancer replaces rust-analyzer, so a new session has exactly one
Rust language server, and it is Glancer. It targets Claude Code's built-in
`LSP` tool; it is not an MCP server. One variable chooses the provider, and the
role does nothing until it is set:

| `rust_glancer_provider` | Effect                                                                                   |
| ----------------------- | ---------------------------------------------------------------------------------------- |
| `unmanaged` (default)   | The role changes nothing, so upgrading the collection changes no host.                   |
| `rust_glancer`          | Install Rust Glancer, enable its Claude Code plugin and disable every other Rust server. |
| `rust_analyzer`         | Roll back: disable the Rust Glancer plugin and restore what the role switched off.       |

```yaml
- hosts: rust_developers
  roles:
    - role: df12.workstation.rust_glancer
      vars:
        rust_glancer_provider: rust_glancer
        rust_glancer_rust_toolchains:
          - stable
```

The role downloads a pinned upstream release, verifies its SHA-256 before
extracting anything, and installs only the `rust-glancer` executable at
`~/.local/bin/rust-glancer`. Releases are pinned for Linux on x86-64 and
aarch64; any other platform fails with the supported list, and a release the
role does not pin needs `rust_glancer_sha256` from an audit of that release.
There is no "latest" download and no remote install script. A failed checksum,
an unsupported platform or a named toolchain that is not installed stops the
run before the current executable or the user's settings change, and `rust-src`
is added to a toolchain only after the executable has been installed. A failure
after that point but before the settings edits begin, such as a failed
`rust-src` addition, leaves the new executable in place with the previous
settings; the role keeps no copy of the old executable. The settings are
written by separate tasks, so a failure during them can leave the earlier edits
in place. Running the role again finishes the job.

The role is new in the 0.2.0 release and changes no host until
`rust_glancer_provider` is set. The
[Rust Glancer migration notes](migration-0.2.0-rust-glancer-role.md) cover
adopting it and rolling it back.

Claude Code's configuration directory is created with mode `0700` only when it
is missing, and the executable's directory (`~/.local/bin` by default) with mode
`0755` only when it is missing. An existing directory keeps its mode, and
`settings.json` keeps its own.

Registration is a settings edit. The role writes a local marketplace under
`~/.local/share/rust-glancer/claude-marketplace` and edits
`~/.claude/settings.json` through the structured JSON module, keeping every
other key: it adds the marketplace under `extraKnownMarketplaces`, enables the
Rust Glancer plugin under `enabledPlugins`, and sets every other plugin that
could serve Rust to `false`. It does not run `claude` or write Claude Code's
own plugin state, and a fresh headless session needs no wrapper, no
plugin-directory flag and no interactive shell. The settings file is rewritten
through the JSON module, which sorts its keys, so a hand-ordered file is
reordered the first time the role changes it.

Claude Code starts the first enabled plugin that declares `.rs`, so leaving
rust-analyzer enabled beside Rust Glancer would not give two servers; it would
give rust-analyzer. The role therefore switches off the official rust-analyzer
plugin under both names Claude Code gives its marketplace
(`rust-analyzer-lsp@claude-plugins-official` and
`rust-analyzer-lsp@anthropic-plugin-directory`), whether the user had it
enabled, disabled or not at all, and any other enabled plugin whose language
server declaration maps `.rs`, found by reading Claude Code's own files. An
enabled plugin whose declaration the role cannot find (a marketplace that has
not been fetched yet, for example) stops the run before anything changes, with
its name in the message. Install it, add it to
`rust_glancer_rust_analyzer_plugins` if it serves Rust, or add it to
`rust_glancer_unrelated_plugins` if it does not. The rust-analyzer executable
stays installed, because other tools use it.

The role manages the user scope only. A repository's `.claude/settings.json` or
`.claude/settings.local.json`, and managed settings, outrank the user's
settings, and a repository that enables a rust-analyzer plugin starts
rust-analyzer again for sessions in that repository. The role does not edit
repositories. To check one, run the role's helper over the user's settings and
the repository's, using the script's path in the installed collection:

```sh
python3 -I rust_lsp_plugins.py --config-dir ~/.claude \
  --settings ~/.claude/settings.json \
  --settings .claude/settings.json \
  --settings .claude/settings.local.json
```

Any plugin in the `serving_rust` list of its report, other than
`rust-glancer-lsp@df12-local-lsp`, is a second Rust server. Remove the entry
from the repository's file, or set it to `false` there. A plugin listed under
`unidentified` could not be read in full (`problems` says why), so it may also
serve Rust. Claude Code records one installation per scope and project, so this
includes a plugin with any recorded installation whose copy is missing, unless
it belongs to a project whose directory has been deleted; reinstall or update
the plugin. A settings file that exists but is not valid JSON makes the command
exit 1 with no report; a missing one is read as empty.

Name the toolchains that should get the `rust-src` component in
`rust_glancer_rust_toolchains`. The role checks that each is installed, adds
`rust-src` where it is missing, and never installs or changes a toolchain it
was not given. Rust Glancer reads the standard library's sources from there.

The role never restarts a daemon or a Claude Code session. It replaces the
executable by renaming a copy into place, so a server that is already running
keeps its open file, and the next session starts the new release. Rolling back
likewise affects new sessions only.

Rolling back edits settings only, and restores what the role changed. The first
time the role switches a plugin off, it records in
`~/.local/share/rust-glancer/displaced-plugins.json` whether the user had it
enabled, disabled or not at all, and keeps the value of an entry that was
enabled with something other than `true`, such as an array of version
constraints. Rolling back sets the Rust Glancer plugin to `false`, then, for
each recorded plugin that still reads `false`, writes back what the user had if
they had it enabled, removes its entry if the user never had it, and leaves it
disabled if the user had disabled it. It forgets the record afterwards. An
entry the user changed since is not overwritten, and a host that never ran the
role is left alone. When no rust-analyzer plugin ends up enabled (the user had
it disabled or never had it, and has not enabled one since), rollback leaves no
Rust language server, and the run prints a message naming the plugin entries to
enable and the settings file to edit. It leaves the executable and the
marketplace files in place, so choosing Rust Glancer again is a settings
change. The rust-analyzer binary and other editors are never touched. A host
where the trial was set up by hand, with rust-analyzer already disabled by
hand, is adopted as the user's own disabled entry, so rollback leaves it
disabled; enabling that entry returns such a host to rust-analyzer, and
`unmanaged` stops the role managing a host.

An existing hand-made layout with the same paths and plugin names is adopted:
the role keeps the installed executable when it already reports the pinned
version, adds no duplicate entry, and reports no change on the second run. The
role's README lists every variable.

## Rust Crates

The `rust_crates` role installs user-scoped Rust command-line tools, normally
with `cargo-binstall`. The canonical list is maintained in
`ansible/ansible_collections/df12/workstation/roles/rust_crates/tasks/main.yml`;
update that task file when adding or removing Cargo-installed tools.

The following Rust tools are currently provisioned:

- `cargo-nextest` — next-generation Rust test runner.
- `cross` — cross-compilation toolchain wrapper.
- `mergiraf` — structured merge driver.
- `git-delta` — syntax-highlighting pager for `git diff`.
- `eza` — modern `ls` replacement, installed via Cargo on Rocky 10 where the
  DNF package is unavailable.
- `hyperfine` — command-line benchmarking tool, likewise Cargo-only on Rocky
  10.
- `flamegraph` — generates flame graphs from profiler output.
- `inferno` — flame graph and stack-collapse tooling.
- `merman-cli` — Mermaid diagram command-line tooling.
- `action-validator` — GitHub Actions workflow linter.
- `sccache` — shared compilation cache.
- `weave-cli` and `weave-driver` — Weave orchestration tools installed with
  `cargo install` from the upstream GitHub repository's `v0.7.1` tag because
  these packages are not published at that version on crates.io.
- `mcp` — command-line client that turns MCP servers into terminal commands,
  installed with `cargo install` from the `v0.6.2` tag of
  <https://github.com/avelino/mcp>. The `mcp` name on crates.io belongs to an
  unrelated file-copy utility, so the crate must come from the upstream
  repository rather than the registry.
- `leta` — agent task runner.
- `pg-embed-setup-unpriv` — unprivileged PostgreSQL embed setup, pinned to
  0.5.2 rather than following its latest release. The repositories whose
  database tests run on it pin the same version, so a workstation provisions
  what their CI does; the pin moves with them. It is not installed through
  cargo-binstall, which reads no checksum for this crate. The role downloads
  the release archive for the host's architecture, installs
  `pg_embedded_setup_unpriv` and `pg_worker` only after the archive matches its
  published `.sha256` sidecar, and fails the converge on a mismatch. An
  installed copy that already reports the pinned version, with an executable
  `pg_worker` beside it, is left alone; a missing or non-executable `pg_worker`
  is repaired. In check mode the role reports the pending install instead of
  running it.
- `srgn` — structural search-and-replace tool.

The `weave` role enrols reviewed source types in Weave user-wide. It registers
the merge driver globally, then writes a managed block to the global Git
attributes file Git reads (`core.attributesFile`, else
`$XDG_CONFIG_HOME/git/attributes`, else `~/.config/git/attributes`) selecting
`merge=weave` for each extension in `weave_global_merge_extensions`: `rs`, `py`,
`ts` and `tsx` by default. Data, Markdown and lock files are refused
user-wide. After writing the block, the role checks with `git check-attr` that
every enrolled type resolves to `weave` in a repository without its own
attributes. A block removed by hand is restored on the next converge, and a
later global line that disables an enrolled type, such as `*.rs -merge`, fails
the converge. Check mode writes nothing and skips that check.

Repository attributes take precedence over the global file, so a repository can
bypass enrolment with `*.rs !merge` in `.git/info/attributes` or
`*.rs merge=text` in `.gitattributes`, or enrol reviewed data paths of its own.
Provisioning also removes the pre-`v0.5.1` global activation: the
marker-delimited block, plus every historical activation line for types that
are not enrolled, even when an operator edit has dropped the markers and left
duplicate copies. The cleanup reads the shared file at most once per role
application and rewrites it only when it removes a line, so a second converge
leaves the file alone. Operator lines, repository attributes and a differently
named driver such as `merge=weave-custom` are left untouched. See
`docs/weave-deployment.md` for the procedure and
`docs/migration-weave-v0.5.1-repository-opt-in.md` for migration.

### `git_attribute_info` module

The public `df12.agent_configs.git_attribute_info` module answers the same
`git check-attr` question for many paths and repositories in one invocation.
Each query names an absolute repository, relative paths and attribute names.
Results are correlated with the query `id` and report Git's `set`, `unset`,
`unspecified` or string value. The module is read-only, reports
`changed: false` in normal and check mode, and lets Git resolve global,
per-directory, repository and `.git/info/attributes` precedence, so it never
parses `.gitattributes`.

For example:

```yaml
- name: Resolve Weave enrolment across a repository's review surface
  df12.agent_configs.git_attribute_info:
    queries:
      - id: repository
        repository: /srv/repo
        paths: [src/main.rs, README.md]
        attributes: [merge]
  register: attributes
```

Compatible queries share one Git process per repository and attribute vector,
and the requested paths travel to Git on standard input so a large batch cannot
outgrow the argument limit. Each repository must be the root of a work tree:
the module asks Git once per repository for its effective root
(`git rev-parse --show-toplevel`) and fails the task when Git resolves it
somewhere else. A subdirectory, a bare repository, or a repository whose
`core.worktree` names another directory therefore fails rather than answering
for something other than the named repository. Malformed Git output, a missing
`git` or an unreadable work tree also fails the task rather than reporting
`unspecified`.

Each Git process also writes two bounded events to standard error, naming the
operation (`rev-parse` or `check-attr`), its outcome and its duration, so a
slow root check can be told apart from a slow attribute batch in the task
result. The events never record the repository path or Git's own output.

An inherited `GIT_DIR`, `GIT_WORK_TREE` or `GIT_COMMON_DIR` is ignored for the
query, so the repository the caller names always governs. Every other Git
setting is preserved, including `GIT_INDEX_FILE`, `GIT_ATTR_SOURCE` and global
configuration, so an inherited index or attribute source answers as
`git check-attr` would answer under that environment.

The module requires Git 1.8.5 or newer, the first release that honours `-z` on
`check-attr` input as well as output and provides `git -C`. See
[the migration note](migration-issue-374-git-attribute-info.md) for the new
module and what it replaces.

### Developer-tool package version policy

The Rust-crate, Go-package, Bun-package, and uv-tool roles deliberately pin
only the packages whose installation source or runtime compatibility requires a
fixed release:

- `weave-cli` and `weave-driver` use the upstream Weave `v0.7.1` Git tag,
  set by `rust_crates_weave_version`;
- `mcp` uses the upstream `avelino/mcp` `v0.6.2` Git tag;
- Bun itself uses the checksummed `1.4.2` release, upgrading older installations
  while preserving the same version or a newer user-installed release;
- `agent-browser` uses Bun package version `0.34.0`, paired with the upstream
  skill from tag `v0.34.0`; and
- `css-view` uses a fixed Git commit.

All other Rust crates, Go packages, Bun global packages, and uv-managed Python
tools float: the roles ensure that they are present without selecting an exact
package version. Reapplying the playbook therefore accepts an already installed
version, including a newer version installed by the user, rather than replacing
it with an older pinned release. The checksummed uv executable used to manage
Python tools is a bootstrap runtime rather than a uv-managed package; its
presence guard likewise leaves an existing user-updated executable untouched.

A Bun package request that names an explicit `spec` is the exception, because
it names an installation source rather than a release. See
[Bun package requests](#bun-package-requests) for how such a request is
reapplied.

For Bun, `--check` still runs `~/.bun/bin/bun --version`. It reports a pending
installation or upgrade when Bun is absent or older than `1.4.2`, without
staging or downloading the archive. If an existing Bun executable fails that
probe or prints an unusable version, provisioning fails before replacing it. At
verbosity 1 (`-v`), the Bun role reports its detected state and installation
decision, including the target version and whether check mode is active.

### Weave crate install diagnostics

At Ansible verbosity 1 (`-v`) or higher, the `rust_crates` role reports its
install decision for each Weave crate. The diagnostic is silent by default; it
does not appear when `make site` or `make check` runs without `-v`. One line is
emitted for each of `weave-cli` and `weave-driver`, giving one of two outcomes:

- `install tagged Git source` — the installed package does not match the
  pinned `v0.7.1` tag and source, so the role installs it from the upstream
  repository.
- `keep installed tagged Git source` — the installed package already
  matches the pinned tag and source, so the role leaves it untouched.

## Code Duplication Check

`make lint` includes a blocking code-duplication check over the maintained
production Python roots. The check uses the pinned Rust detector `nose 0.20.0`;
it does not install the unrelated Python package named `nose`.

This is a required contributor check when changing maintained production
Python. For the migration from the previous workflow, see the
[1.2.6 migration note](migration-1.2.6-nose-duplication-gate.md).

Run `make duplication` to check the current tree. It first runs
`df12-duplication install`, which downloads a prebuilt release artefact and
verifies it against the digest table shipped in df12-python-lints, so upstream
artefact access is required. `make lint` runs the same target. Use Linux or WSL
for the gate; native Windows is unsupported, and provisioning does not compile
a fallback binary.

The wrapper exits with `0` when the reported families are clean or allowed, `1`
when a family has no matching exception, and `2` for configuration or tool
errors. A blocking family makes the `make duplication` recipe fail, so Make
exits with status `2`. The detector ranks families and reports only the top 30;
a passing run does not establish that the rest of the repository is
duplication-free.

To record a reviewed exception, use:

```sh
make duplication-allow FIRST='path/to/first.py::operation' \
  SECOND='path/to/second.py::operation' REASON='specific explanation'
```

Omit `SECOND=...` for a one-member exception. The gate matches exceptions by
the named locations, so every member of a reported family must be covered. Keep
the reason specific to why those copies must remain separate; see
[ADR 0021](adrs/adr-0021-code-duplication-gate.md) for the full policy and the
[developers' guide](developers-guide.md#code-duplication-gate) for contributor
workflow details.

## Python Tools

The `uv_tools` role installs user-scoped Python command-line tools with `uv`.
The tools are installed under the managed user's uv tool directory and expose
their commands through the user's normal shell `PATH`. Set `uv_tools_uv_path`
when a host installs `uv` somewhere other than the default
`{{ ansible_facts['user_dir'] }}/.local/bin/uv`. Set `uv_tools_man1_dir` when
the user manual-page directory is not `$XDG_DATA_HOME/man/man1` or the default
`~/.local/share/man/man1` fallback.

The role installs the tools named by `uv_tools_tools`, a list that is empty by
default, and the site chooses its own. Entries take the package `name` and
optionally `with_executables_from` and `with_packages`. Two companion lists
shape the migration: `uv_tools_legacy_receipt_names` names tools whose
Git-sourced installs the role replaces, and `uv_tools_man_page_tools` names
tools whose manual pages it links. The site's lists are in
`ansible/group_vars/all/uv_tools.yml`.

The role is idempotent for `uv` bootstrapping in Ansible's non-login,
non-interactive shell model: it validates `uv` at `uv_tools_uv_path` and
repairs or reinstalls only if the path is missing, not a regular file, or not
executable. This avoids relying on shell profile `PATH` mutations during role
execution.

Run `uv_tools` serially per host/user when multiple playbook runs can target
the same machine at the same time. The role does not take an installer lock, so
concurrent bootstrap runs can race while extracting `uv` or provisioning tools.
Run the play with `-v` when diagnosing a host. The role prints the registered
per-tool `uv_tools_tool_results` and the post-deploy `uv tool list` inventory
at verbosity level 1.

The underlying `uv_tool` modules also emit structured JSON log entries through
Ansible's module logging hook when it is enabled by the controller callback,
syslog or journal configuration. Each entry includes `operation: uv_tool`,
`action`, `changed`, `name` when a tool is being managed, `state`, `version`,
and failure fields such as `error` and `rc` when a `uv` command fails. Both the
`df12.packaging.uv_tool` and `df12.agent_configs.uv_tool` modules redact `cmd`,
`stdout`, and `stderr` from structured logs by default; those fields only
appear when Ansible module debug logging is enabled on the controller. Use
these logs when controller-side module logging is collected centrally;
otherwise use `-v` for the role-level diagnostics above.

The following Ansible tools are available after the playbook runs:

- `ansible` — runs ad hoc Ansible commands and links the `ansible-core`
  executables, including `ansible-playbook`, for local playbook workflows.
- `molecule` — runs role scenario tests for local role validation, including
  the Podman Molecule driver plugin.
- `ansible-lint` — checks playbooks and roles for Ansible best practices.

The site's list also installs the repository's other Python developer tools,
such as `ruff`, `pyrefly`, `ty`, `yamllint`, `copier`, `mbake`, `py-spy`,
`basedpyright`, `repomix`, `python-slugify`, `git-donkey`, `nixie-cli`, and
`lading`. Those three Leynos tools install from their released PyPI packages.
On the first reconvergence after this change, the role replaces prior
Git-sourced `git-donkey` and `lading` environments and the superseded `nixie`
environment. It preserves existing PyPI installations and their user-selected
versions. The role installs the `post-turn-quality-stop-hook` from
`https://github.com/leynos/post-turn-quality-stop-hook` at a pinned commit,
unlike the other tools, which float.

### Post-turn quality hook pin

The hook runs at the end of every agent turn, so the role does not follow the
upstream default branch. `uv_tools_post_turn_hook_rev` in
`ansible/ansible_collections/df12/workstation/roles/uv_tools/defaults/main.yml`
holds the full 40-digit commit of the `v0.1.0` release tag, and
`uv_tools_post_turn_hook_repository` holds the repository URL. The commit is
pinned rather than the tag because an upstream tag can be moved or re-created.

On each run the role reads the hook's `uv-receipt.toml`. It reinstalls the hook
when the receipt does not record the pinned commit, or when the
`post-turn-quality-stop-hook` command the receipt names is missing or not
executable. This also moves a host that still carries the earlier unpinned
install onto the pinned commit. The replacement is made in place with
`uv tool install --force --reinstall`. uv does not make that replacement
atomic, so the command can be absent for a moment while it is rewritten, and an
agent turn that ends in that moment can miss the hook. This happens only when
the role actually reinstalls: after a pin change, or to repair a missing or
non-executable command. A host that already has the pinned commit is left
unchanged, and `--check` reports a pending reinstall without performing it.

To adopt a new release, replace `uv_tools_post_turn_hook_rev` with the new
tag's commit and update the tag named in the comment above it; the next run
reinstalls the hook on every host. The role fails before changing anything when
the value is not a full lower-case commit. The installation needs `git` on the
managed host, as uv fetches the commit with it.

See the
[0.2.0 post-turn hook pin migration notes](migration-0.2.0-post-turn-hook-pin.md)
for the one-time in-place replacement of an unpinned install and for rollback.

The `git-donkey` PyPI wheel includes manual pages for all of its commands. The
role links those pages from the isolated uv tool environment into the managed
user's manpath, so commands such as `man git-donkey` and `man git-plonk` work
without a custom `MANPATH`.

`pyscn` is also installed as a code-quality analyser for Python projects. Use
it to detect structural issues, dead code and excessive complexity before those
problems become harder to review.

## Role Test Harness

The pytest role harness in `tests/role_harness/` executes collection roles
through `ansible-runner` against `localhost` with `connection: local`. It gives
collection-role tests a fast inner loop for converge, check mode, idempotence,
and argument-spec validation without Podman, Molecule, or a live managed host.
`make test` runs it against the
`dev_env_rocky_tests.role_harness.example_marker` fixture role.

The harness exposes four actions, each returning a typed domain result:

- `RoleHarness.converge(role_vars)` runs the role normally.
- `RoleHarness.check(role_vars)` runs the role with `--check`.
- `RoleHarness.idempotence(role_vars)` runs the role twice; both runs must
  succeed and the second run must report `changed_count == 0` (otherwise an
  `AssertionError` carrying the offending domain result is raised). It returns
  the second result.
- `RoleHarness.expect_arg_spec_error(role_vars, variable=..., kind=...)`
  asserts that `meta/argument_specs.yml` rejects bad input.

Import `RoleHarness`, `RoleHarnessConfig`, `DEFAULT_COLLECTIONS_PATH`,
`RoleResult`, `SuccessfulRoleResult`, `FailedRoleResult`, `RoleFailure`,
`RoleFailureKind`, `ArgumentError`, and `ArgumentErrorKind` from the
`role_harness` package root. The `role_harness.runner` and
`role_harness.runner_support` modules are private adapter infrastructure: they
carry runner return codes, status labels, statistics, raw events, environment
mappings, and runner paths, and are not part of the public API.

Each action returns a `RoleResult` whose concrete type is either a
`SuccessfulRoleResult` or a `FailedRoleResult`. `RoleResult` is an abstract
base class and cannot be instantiated directly; callers inspect the concrete
result returned by the harness. Both variants carry `changed_count`, `ok_count`,
`failed_count`, and `argument_errors`. `argument_errors` contains classified
argument-spec failures with their variable, kind, and message. A failed result
additionally carries `failure_reasons`, a tuple of `RoleFailure` values. Each
reason has a stable `RoleFailureKind` of `incomplete_result`, `execution`, or
`task_failures`, plus a domain-level diagnostic message.

`is_successful()` returns `True` only for a `SuccessfulRoleResult`, and
`has_failures()` returns `True` only for a `FailedRoleResult`. Use these
methods to branch on the outcome:

```python
import pathlib

from role_harness import RoleHarness
from role_harness.conftest import assert_role_baseline


def test_example_role_baseline(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    assert_role_baseline(
        role_harness,
        {"example_marker_path": str(tmp_path / "marker")},
    )


def test_example_role_reports_its_changes(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    result = role_harness.converge(
        {"example_marker_path": str(tmp_path / "marker")},
    )
    assert result.is_successful(), result
    assert result.changed_count >= 1, result
```

Within this repository, the `role_harness` fixture provides a harness for the
fixture collection role, and `role_harness.conftest.assert_role_baseline`
asserts the standard converge, idempotence, and check-after-converge shape. Use
them when a role has that shape; narrow with `isinstance` if a test needs to
read `failure_reasons` from a failed result.

The harness is not a Molecule replacement: because it targets `localhost`, it
cannot prove privilege escalation, SELinux behaviour, DNF transactions,
systemd-user services, or other managed-host effects. Keep using
`make test-podman` or `make molecule` for those cases.

The design rationale for the typed result boundary is recorded in
`docs/adrs/adr-0009-role-harness-result-boundary.md`. Test authors upgrading
from an earlier release should follow
`docs/migration-0.2.0-role-harness-result-boundary.md`.

## Factory Droid DeepSeek Models

`dev_env_install_droid` and `dev_env_enable_droid_server` request the Droid
surfaces: the CLI, and the daemon distribution when server mode is enabled. The
agent runtime work is gated separately by
`agent_tools_configure_factory_droid_runtime`. Only when that runtime gate is
enabled does `agent_tools` distribute Factory Droid skills and configure two
Factory Droid custom models:

- `deepseek-v4-pro[1m]`
- `deepseek-v4-pro`

Both models use DeepSeek's Anthropic-compatible endpoint:

```text
https://api.deepseek.com/anthropic
```

The API token is not stored in plaintext in the repository. The site passes the
vaulted `deepseek_api_key` variable to the role as
`agent_tools_deepseek_api_key` (the play fails, naming that argument, if it is
empty while Factory Droid is configured), and the role writes it into Factory
Droid's `~/.factory/settings.json` custom model configuration.

For `state: present`, the `factory_droid_model` module requires non-blank
values for `model`, `display_name`, `base_url`, and `api_key`. Whitespace-only
values are rejected before the settings file is updated. Review direct custom
model tasks when upgrading; see the
[migration note](migration-0.2.0-factory-droid-model-validation.md).

## DeepWiki MCP

Every agent client configured by this playbook receives the official DeepWiki
Model Context Protocol (MCP) server at `https://mcp.deepwiki.com/mcp`. The
server provides documentation and question-answering tools for public GitHub
repositories without requiring authentication.

Codex, Claude Code, Cursor, Factory Droid, and DeepSeek-TUI use their native
HTTP MCP configuration. goose uses its equivalent native `streamable_http`
extension with the same endpoint URI:

```yaml
extensions:
  deepwiki:
    type: streamable_http
    name: deepwiki
    uri: https://mcp.deepwiki.com/mcp
    enabled: true
    headers:
      X-Client: dev-env-rocky
```

The `uri` value is the official DeepWiki endpoint and is required for a present
`streamable_http` extension. Removing an extension with `state: absent` does
not require a URI. The goose module omits empty `envs` and `headers` mappings
rather than writing empty placeholders. Header names and values must be
strings; the module's `headers` argument is protected by `no_log`. Returned
extension data replaces header values with `REDACTED`, but redaction does not
remove values from the managed configuration. DeepWiki needs no secret.
Secret-bearing tasks, such as the goose Firecrawl task, must remain separate
tasks with `no_log: true` so credentials do not enter Ansible output.
Re-running the playbook updates only the named `deepwiki` entry in each
client's structured configuration file.

## Firecrawl MCP

The playbook installs the `firecrawl-mcp` package through the global Bun
package role and links the executable into `~/.local/bin/firecrawl-mcp`. Codex,
Claude Code, and Cursor are then configured with this MCP server.

Codex receives:

```toml
[mcp_servers.firecrawl]
command = "firecrawl-mcp"

[mcp_servers.firecrawl.env]
FIRECRAWL_API_KEY = "..."
```

Claude Code receives:

```json
{
  "mcpServers": {
    "firecrawl": {
      "command": "firecrawl-mcp",
      "env": {
        "FIRECRAWL_API_KEY": "..."
      }
    }
  }
}
```

Cursor receives:

```json
{
  "mcpServers": {
    "firecrawl": {
      "command": "firecrawl-mcp",
      "env": {
        "FIRECRAWL_API_KEY": "..."
      }
    }
  }
}
```

goose receives:

```yaml
extensions:
  firecrawl:
    name: firecrawl
    type: stdio
    enabled: true
    cmd: firecrawl-mcp
    envs:
      FIRECRAWL_API_KEY: "..."
```

The real API key is not stored in plaintext in the repository. The role reads
the key the site passes as `agent_tools_firecrawl_api_key` (mapped from the
vaulted `firecrawl_api_key` variable; the play fails, naming that argument,
while it is empty) and writes it into the Codex, Claude Code, Cursor, and goose
MCP environments. The local Vault value is maintained from
`~/__firecrawl_token`.

To rotate the Firecrawl key:

1. Write the new token to `~/__firecrawl_token`.
2. Refresh the ignored Vault file `ansible/group_vars/all/vault.yml` with
   `ansible-vault`.
3. Run `make site`, or run a narrower play for the affected host.
4. Verify that `~/.codex/config.toml`, `~/.claude.json`, and
   `~/.cursor/mcp.json` contain the `firecrawl` MCP server, that
   `~/.config/goose/config.yaml` contains the `firecrawl` extension, and that
   `~/.local/bin/firecrawl-mcp` is executable.

## Optional Playwright MCP wrapper

The playbook does not enable a Playwright Model Context Protocol (MCP) server
for any managed agent, and it never removes or rewrites independently managed
Playwright entries. The one exception is a leftover of its own making,
described next.

If an affected machine was converged before this change, it may still carry a
Playwright entry that an earlier revision of the playbook wrote. On the next
converge, a transitional clean-up step removes that leftover entry from Codex
CLI, Claude Code, Cursor CLI, Factory Droid, and goose configurations, wherever
it finds one. It only touches entries it recognizes as its own; an entry
configured independently, pointing at its own command, is left alone. This
clean-up is temporary and switches itself off after 2026-11-08, so operators
should not rely on it running indefinitely.

All of the container bootstrap lives in a single shipped wrapper script,
`playwright-mcp-podman`, which the `agent_tools` role installs at
`~/.local/bin/playwright-mcp-podman` (mode `0755`) for operators who choose to
configure it independently. The wrapper pulls the image, installs
`@playwright/mcp` into a persistent mounted npm project, downloads the matching
browser revision, and then launches the MCP server. Every one of those noisy
bootstrap steps is redirected to standard error, so the standard-output stream
the stdio MCP protocol speaks over stays clean and the handshake is never
corrupted by progress output.

An independently managed Codex entry can use timeouts for a cold-cache first
run:

```toml
[mcp_servers.playwright]
command = "~/.local/bin/playwright-mcp-podman"
startup_timeout_sec = 300
tool_timeout_sec = 120
```

An independently managed Claude Code entry can use the wrapper command:

```json
{
  "mcpServers": {
    "playwright": {
      "command": "~/.local/bin/playwright-mcp-podman"
    }
  }
}
```

The other clients can use their native MCP configuration format. The wrapper's
warm, persistent caches keep subsequent launches fast; the slow first run
populates `~/.local/state/playwright/` once.

The wrapper keeps its state under `~/.local/state/playwright/`, which the role
also pre-creates:

- `cache/ms-playwright` — the downloaded browser revisions.
- `cache/npm` — the npm cache for the mounted project.
- `work` — the persistent npm project where `@playwright/mcp` is installed.
- `output` — the MCP server's output directory.
- `profile` — the writable browser profile mounted when
  `PW_PROFILE_MODE=persistent` is set.
- `bootstrap.lock` — the lock file used to coordinate exclusive access during
  image pulls and package/browser installation.

The wrapper defaults to isolated browsing (a fresh profile per session). Set
`PW_PROFILE_MODE=persistent` to mount a writable `profile` directory instead.
The image tag, npm package spec, and browser are likewise tunable through the
`PW_MCP_IMAGE`, `PW_MCP_PACKAGE`, and `PW_MCP_BROWSER` environment variables;
the defaults track `:latest`, so pin them if a reproducible build matters.

By default the wrapper uses the generic `mcr.microsoft.com/playwright` image
plus a mounted npm project, which keeps Firefox and WebKit installable and lets
the MCP package refresh independently of the image. To use Microsoft's pre-baked
`mcr.microsoft.com/playwright/mcp` image instead, point `PW_MCP_IMAGE` at it
and set `PW_MCP_PACKAGE=''` so the wrapper skips the npm install step; note
that image currently documents headless Chromium only.

## CodeGraph MCP

The `node_packages` role installs `@astudioplus/codegraph-mcp` globally through
Bun. CodeGraph indexes a repository into a call and dependency graph and serves
that graph to agents over MCP, so an agent can ask which symbols call a
function rather than grepping for the answer.

The package runs native setup during its Bun global install, so the role marks
its post-install script as trusted. Bun refuses to run post-install scripts for
untrusted global packages, so an operator installing it by hand must trust it
explicitly:

```bash
TMPDIR=/data/tmp bun install -g @astudioplus/codegraph-mcp@0.21.0
bun pm -g trust @astudioplus/codegraph-mcp
```

The upstream package installs its own `codegraph-mcp` executable under
`~/.bun/bin`. The `agent_tools` role installs a separate, stdlib-only guard at
`~/.local/bin/codegraph-mcp`, so package updates cannot overwrite it. Codex,
Claude Code, Cursor CLI, goose, Factory Droid, CodeWhale and mcp CLI use this
same managed launcher with `CODEGRAPH_ENGINE=1` and an empty argument list.

The managed launcher scopes indexing to the checked-out Git worktree containing
the client process's current directory. A launch from a nested source directory
uses the worktree root; ordinary checkouts and linked worktrees are supported,
including linked worktrees whose `.git` entry is a file. Every explicit
`--workspace` or `-w` value must resolve to that same root. The launcher
rejects home, filesystem root, ancestors of home, non-repositories, bare
repositories and Git metadata directories before contacting the engine. These
checks scrub Git environment overrides so they cannot turn an unrelated
directory into an accepted workspace.

The engine runs as a different user, so the launcher also admits only Lody
worktrees. The workspace root must sit beneath `<passwd home>/.lody/repos/`,
where the home comes from the password database rather than from `HOME`, and
the root must have group `lody` with group read and search permission. A
worktree elsewhere, such as one under `~/Projects`, is out of scope and is
refused with `[codegraph-mcp-outside-lody-tree]`. A Lody worktree that the
`lody` group cannot read is refused with
`[codegraph-mcp-workspace-unreadable]`. The private `~/.lody` catalogue parent
is outside the engine's mount; the launcher checks group search from `repos`
down to the selected worktree. If the launcher cannot read the running engine's
mount view and the catalogue parent is private, its refusal names the
`/proc/<peer PID>/mountinfo` failure; inspect that access before retrying.

The guard accepts only workspace selections (`--workspace`, `--workspace=`,
`-w`, or `-wX`) and the `--mcp`, `--connect`, and `--stdio` mode flags. It
rejects other upstream options, including `--socket`; every managed client
currently uses an empty argument list. The direct relay is deliberate because
upstream `--connect` can spawn an engine when its socket is unavailable.

The client connects only to the system service `codegraph-engine.service`,
through the socket `/run/codegraph/cg-engine.sock`. Before relaying anything it
requires `/run/codegraph` to be owned by `codegraph` with group `lody`, the
socket to be owned by `codegraph`, and the socket peer's user identifier (UID)
to be the `codegraph` UID. It then reads the output of
`systemctl --system show codegraph-engine.service` and requires the unit to be
loaded and active, to report `User=codegraph`, and to have the peer as its
`MainPID` inside its `ControlGroup`. It relays MCP bytes over stdio, and never
starts the service, spawns a replacement engine or falls back to standalone
indexing. The launcher accepts the attach protocol only when the staged
`/opt/codegraph/bin/.engine-version` marker is exactly `0.21.0`; re-verify the
upstream attach contract before changing that allow-list. An engine outage or
disconnect is a non-zero client failure, not a reason to start indexing in the
agent process. Agent startup never starts or restarts the service.

The socket directory is restricted to the `lody` group, and a session gains a
supplementary group only when it starts. A session without `lody` fails with
`[codegraph-mcp-daemon-unavailable]`; the message names the group and asks for
a new login or agent session. Restart the agent session rather than retrying.
The launcher first confirms the session is outside the group, because SELinux
reports a denied socket access with the same `EACCES`. A session that already
holds `lody` and is still refused keeps the plain permission error and points at
`codegraph-engine.service`; joining the group again cannot help, so check the
host's SELinux policy instead.

The engine exits successfully after its idle timeout and systemd waits five
seconds before restarting it. A client launched in that interval can fail with
`[codegraph-mcp-daemon-unavailable]`; retry after
`systemctl is-active codegraph-engine.service` reports `active`. The client
does not close this recovery window by starting the service itself.

Launcher failures use stable stderr categories. Workspace and argument
rejections use `[codegraph-mcp-invalid-workspace]`,
`[codegraph-mcp-forbidden-root]`, `[codegraph-mcp-outside-worktree]`,
`[codegraph-mcp-outside-lody-tree]`, `[codegraph-mcp-workspace-unreadable]` and
`[codegraph-mcp-unsupported-argument]`. Mode and protocol compatibility errors
use `[codegraph-mcp-engine-mode-required]` and
`[codegraph-mcp-unsupported-engine]`. Engine and socket errors use
`[codegraph-mcp-daemon-unavailable]`, `[codegraph-mcp-socket-unverified]`,
`[codegraph-mcp-engine-owner]` and `[codegraph-mcp-connection-lost]`.
`[codegraph-mcp-engine-owner]` reports that the socket, its directory or the
unit is not owned by the dedicated `codegraph` user. Diagnostics stay on stderr
so stdout remains the MCP protocol stream. A rejected workspace reports that no
CodeGraph client was started.

When rolling out this guard, restart agent sessions to disconnect existing
home-scoped connections. Restarting the engine alone does not prevent an
unchanged client from registering its home directory again.

### CodeGraph resident engine

Linux charges inotify watches and instances to a user, so the `agent_tools`
role runs the resident engine as the dedicated `codegraph` user. An engine that
exhausts its quota then leaves the owner's user manager and agent sessions
responsive. [ADR 016](adrs/adr-0016-codegraph-dedicated-user.md) records the
decision, and the
[migration guide](migration-issue-331-codegraph-dedicated-user.md) describes
the transition from the former user service `codegraph-daemon.service`.

The role manages the system service `codegraph-engine.service`, defined in
`/etc/systemd/system/codegraph-engine.service`. It runs as `User=codegraph` with
`Group=lody` and `UMask=0007`, from `WorkingDirectory=/var/lib/codegraph`, and
creates `/run/codegraph` through `RuntimeDirectory=codegraph` with mode `0750`.
The unit selects the native server binary for the host architecture (`x86_64`
uses `linux-x64`; `aarch64` uses `linux-arm64`):

```text
/opt/codegraph/bin/codegraph-server-linux-<architecture> \
  --serve --socket /run/codegraph/cg-engine.sock
```

The service has no seed workspaces, which prevents a connection without a
`cg_attach` frame from selecting home as its workspace. It is confined with
`NoNewPrivileges=yes`, `ProtectSystem=strict`,
`ReadWritePaths=/var/lib/codegraph` and `PrivateTmp=yes`, and is installed
`WantedBy=multi-user.target`. When shared Lody storage is enabled, the unit
also sets `RequiresMountsFor=` for `~/.lody` and the storage root, so the
engine does not start before the data it reads is mounted, and it replaces
every home directory with `ProtectHome=tmpfs` before binding only the storage
root's `repos` child read-only at `~/.lody/repos`. The engine therefore sees
worktrees at the paths agents use and nothing else under a home; the owner's
own home keeps its private `0700` mode. Without shared storage the unit falls
back to `ProtectHome=read-only`.

The role creates two identities. The system group `lody` always exists, because
shared storage and the owner's supplementary groups need it, and the owner
joins it through `user_supplementary_groups`. The system user `codegraph` has
home `/var/lib/codegraph` with mode `0700` and shell `/sbin/nologin`, and
`lody` as a supplementary group. The user exists only while
`agent_tools_manage_codegraph_daemon` is true.

The `node_packages` role installs the package first in `ansible/site.yml`. A
root play then stages the engine. The owner's package is writable by every
process running as the owner, so the play refuses a package binary that is not
a regular file, copies it into the root-only `/opt/codegraph/staging`
directory, and requires that copy's SHA-256 to equal the published upstream
checksum for the host architecture, pinned in
`agent_tools_codegraph_engine_sha256`. Only the verified copy is installed in
`/opt/codegraph/bin`, owned by `root:root`, beside an `.engine-version` marker
rendered from the pinned version `0.21.0`. The play runs its `ldd` and `--help`
probes as `codegraph` through `runuser`. The role rejects any other
architecture before it creates a unit, with
`[codegraph-daemon-unsupported-architecture]`. Updating the package version
therefore needs the role's version and checksum pins and the launcher's version
constant to change together.

The engine's standard output and error go to the system journal; inspect them
with `journalctl -u codegraph-engine.service`. The resident engine exits
successfully after its idle timeout, so the unit always starts it again after
five seconds through `Restart=always` and `RestartSec=5`. A start limit of five
starts in 300 seconds (`StartLimitBurst=5`, `StartLimitIntervalSec=300`) bounds
restart loops.

When the service is already active, the role restarts it only when the
installed binary, the unit file (including its index exclusions), or its
resource drop-in changed. An unchanged playbook run therefore leaves the
resident server and its client sessions undisturbed. Check its state with:

```bash
systemctl status codegraph-engine.service
```

The engine cannot be left running under the owner. If an owner process still
runs an engine with `--serve`, the play fails with
`[codegraph-engine-stray-owner-process]` and lists each process. The role never
kills a process; the
[migration guide](migration-issue-331-codegraph-dedicated-user.md#stray-owner-engines)
describes how to inspect and stop each one.

The owner's play also retires the former user service. It stops, disables and
removes `codegraph-daemon.service` and its drop-in directory from
`~/.config/systemd/user` when they exist.

#### External supervision

For external supervision, explicitly set
`agent_tools_manage_codegraph_daemon: false` and
`agent_tools_use_codegraph_daemon: true`. The external supervisor must run the
same system unit name, `codegraph-engine.service`, with the socket at
`/run/codegraph/cg-engine.sock`, as user `codegraph` with `Group=lody` and no
seed workspaces. During hand-off, the root play stops and disables its existing
system unit and keeps the staged binary and marker in `/opt/codegraph/bin`; the
external supervisor must then install, enable and start the matching unit. The
launcher verifies the socket owner, the unit's `User=` and that the socket peer
is the unit's `MainPID` in its `ControlGroup`, so a different service name,
socket or user does not satisfy the contract. Setting the client connection
variable to false is rejected; standalone MCP clients are retired and never
used as a fallback.

#### CodeGraph daemon CPU limits

Indexing can keep the resident engine busy on many CPUs at once. On a 24-CPU
host shared by several agent sessions, an unconstrained engine was measured at
about eleven logical CPUs and left the machine unresponsive. The role therefore
bounds the service with a drop-in at
`/etc/systemd/system/codegraph-engine.service.d/resources.conf`, which also
carries the memory limits described below:

```ini
[Service]
CPUWeight=25
CPUQuota=800%
LimitNOFILE=4096
MemoryMax=32G
MemorySwapMax=0
```

| Variable                                       | Default | Effect                                                                        |
| ---------------------------------------------- | ------- | ----------------------------------------------------------------------------- |
| `agent_tools_codegraph_daemon_cpu_weight`      | `25`    | `CPUWeight=`: the engine's share against other system services; default 100   |
| `agent_tools_codegraph_daemon_cpu_quota`       | `800%`  | `CPUQuota=`: at most eight logical CPUs of execution time                     |
| `agent_tools_codegraph_daemon_nofile_limit`    | `4096`  | `LimitNOFILE=`: bounds the engine's descriptors, and so its inotify instances |
| `agent_tools_codegraph_daemon_memory_high`     | empty   | `MemoryHigh=`: an optional soft throttle; empty omits the directive           |
| `agent_tools_codegraph_daemon_memory_max`      | `32G`   | `MemoryMax=`: the hard ceiling that ends a runaway engine                     |
| `agent_tools_codegraph_daemon_memory_swap_max` | `0`     | `MemorySwapMax=`: swap available to the engine; `0` disables swap             |

The quota is relative to one CPU, so `800%` allows eight CPUs' worth of time
whatever the host's size; it is not 800% of the whole host. The weight is
relative to the engine's siblings in `system.slice`, so it does not favour
agents' builds, which run under `user.slice`; against builds the quota is the
only bound. An idle host still lets the engine use its full quota.

Do not lower the quota below `600%` without measuring. Each newly attached
workspace starts a background embedding job, and a burst of attaches runs
several at once. At `400%` those jobs left too little CPU for the engine to
answer MCP `initialize` within the clients' 60-second deadline, so agents saw
"CodeGraph MCP failed to connect" until the liveness check restarted the engine
(site issue 420).

The limits trade indexing throughput for host responsiveness: a lower weight or
quota lengthens indexing and query latency while the engine is busy. Tune them
per host in inventory, for example on a larger machine:

```yaml
agent_tools_codegraph_daemon_cpu_weight: 50
agent_tools_codegraph_daemon_cpu_quota: 1200%
```

The weight accepts 1–10000 or `idle`; the quota accepts a whole percentage from
`1%` to `21474836%`, such as `200%`. Set either variable to an empty string to
leave that control unset. The role rejects any other value with
`[codegraph-daemon-invalid-cpu-limit]` before it writes the unit, because
systemd would otherwise ignore the directive and leave the engine unbounded. A
changed value rewrites the drop-in, reloads systemd, and restarts an active
engine; an unchanged value does neither. The role replaces any handwritten
`resources.conf` at that path, so move local limits into the variables rather
than editing the file. The limits apply to `codegraph-engine.service` only, not
to a shared slice that other applications also use.

The memory limits accept a byte count with an optional single-letter `K`, `M`,
`G` or `T` suffix (such as `32G` or `1.5G`), a whole percentage of physical
memory from `1%` to `100%`, or `infinity`. Set any of the three variables to an
empty string to omit its directive. The role rejects any other value, including
`GB`, `GiB` and `MiB` suffixes and a zero size, with
`[codegraph-engine-invalid-memory-limit]`, because systemd would otherwise drop
the directive with only a journal warning and leave the engine unbounded.
`MemorySwapMax` is the exception: it additionally accepts a literal `0`, which
systemd documents as disabling swap for the unit, and it refuses percentages,
because systemd 257 scales a percentage `MemorySwapMax=` against physical
memory rather than swap, so `80%` would not mean 80% of swap; give it an
absolute size instead. Every other zero form, such as `0G`, is refused.

Size `memory_max` against the host's memory budget rather than its total RAM.
The unit limit reserves nothing for other workloads, so a ceiling close to a
small host's total memory can exhaust the host before the engine reaches it. The
`32G` default assumes a host with substantially more memory than that; lower
it on smaller hosts and leave headroom for everything else. The role refuses a
measured ceiling above the host's available memory, the smaller of its total
RAM and a container's root cgroup limit, with
`[codegraph-engine-memory-max-above-host]` before it writes anything;
`infinity`, or setting
`agent_tools_codegraph_daemon_memory_max_above_host_allowed: true`, is the
explicit exception for a deliberate case such as a disposable test fixture. The
role also refuses a `MemoryHigh` above `MemoryMax` with
`[codegraph-engine-inverted-memory-limit]`: systemd applies the two
independently, so the hard limit would be reached before the throttle ever
applied. Percentages are compared against systemd's memory base: the smaller of
the host's exact physical memory and the root cgroup's limit, which is what a
container reports. When only the rounded fact is available, the comparison uses
the conservative bound of its one-MiB interval, so a pair whose order the
rounding could change is refused. A host with no memory total at all leaves the
percentage uncompared.

Do not set `MemoryHigh` without understanding what it does. Above that limit
the kernel throttles every allocation in the cgroup until it can reclaim
memory, and the engine's resident set is anonymous memory that cannot be
reclaimed once host swap is full. The engine then stays alive but stops
answering MCP clients, and `Restart=always` never fires. That is how it failed
on the reference host in November 2026 (site issue 426). Use `MemoryMax` as the
bound: at the limit the kernel reclaims what it can, and if usage cannot be
brought under it the kernel OOM-kills the engine and systemd starts it again.
`agent_tools_codegraph_daemon_memory_swap_max: 0` keeps the engine resident so
reclaim cannot move the problem into host swap, where the stall would continue.

`OOMPolicy=stop` is pinned in the unit beside `Restart=always`. When the kernel
kills any process in the unit, the unit stops and the restart policy brings it
back, rather than leaving a partly dead engine running.

A host that overrode `agent_tools_codegraph_daemon_memory_high` keeps that
override; the role renders what inventory says. Remove the override, or justify
it against the stall above, when upgrading. The
[migration guide](migration-issue-426-codegraph-engine-memory-ceiling.md)
describes the check.

The descriptor cap accepts 64–1048576, or an empty string to omit it, and the
role rejects any other value with `[codegraph-daemon-invalid-nofile-limit]`
before it writes the unit. It exists because Linux limits inotify per user, not
per process or service: a long-running engine once held 120 of a host's 128
inotify instances, which stopped systemd containers from starting. Every
inotify instance is a descriptor, so the cap bounds the instances the engine
can hold. It cannot bound the engine's inotify *watches*, which no service
setting controls. The `system` role sets the host allowance to 512 in
`/etc/sysctl.d/90-dev-env-inotify.conf` and applies it during provisioning.
[systemd-sysctl](https://www.freedesktop.org/software/systemd/man/latest/sysctl.d.html)
loads the drop-in on boot; a later sysctl configuration can override it. With
the default 4096-descriptor cap, the cap no longer keeps the engine below the
host's 512 inotify instances; the dedicated `codegraph` UID keeps any instance
leak out of the container manager's per-user quota. The cap still bounds the
engine's descriptor use, but it does not fix the engine's leak or guarantee
recovery when the cap is hit. A cap that is too low starves the engine, so
lower it with care.

For site issue 249, the decision is to accept the measured 293,425 watches
(about 29% of the host's roughly 1,011,810 allowance). Provisioning leaves
`fs.inotify.max_user_watches` unmanaged: lowering that shared per-user quota
would also constrain other clients and containers, without assigning the engine
its own share. Issue #326 later measured that the engine's `--exclude` shrinks
only the index and that `--max-files` caps indexed files, so neither bounds
watches; see
[CodeGraph daemon index exclusions](#codegraph-daemon-index-exclusions). Issue
site issue 331 later gave the engine a dedicated user, which provides a
separate quota; see [ADR 016](adrs/adr-0016-codegraph-dedicated-user.md).

On 16 October 2026, the engine held 1,006,435 watches and the visible owner
total reached the 1,011,776-watch quota. The user manager then reported that it
could not add compiler-cgroup watches, and empty compiler scopes accumulated.
The earlier 293,425-watch usage assumption no longer holds; follow site issue
313 for the investigation and recovery evidence. Stopping the engine releases
its watches; the descriptor cap does not bound watch accumulation, and the
build-limits cache-recovery command does not affect these watches. Because the
engine now runs as `codegraph`, its watches are charged to that user rather
than to the owner.

After provisioning, verify the runtime allowance and persistent setting:

```bash
sysctl fs.inotify.max_user_instances
cat /etc/sysctl.d/90-dev-env-inotify.conf
```

Both should report 512. Repeat the runtime check after the next scheduled host
reboot. Keep `system_inotify_apply: true` (the default) on managed hosts;
`false` writes only the persistent setting for rootless test containers.

See the [migration guide](migration-inotify-provisioning.md) for affected hosts
and upgrade steps.

Confirm the limits systemd applied with:

```bash
systemctl show codegraph-engine.service \
  -p CPUWeight -p CPUQuotaPerSecUSec -p LimitNOFILE \
  -p MemoryHigh -p MemoryMax -p MemorySwapMax -p OOMPolicy
```

The defaults report `CPUWeight=25`, `CPUQuotaPerSecUSec=8s`, `MemoryHigh` as
`infinity`, `MemoryMax=34359738368`, `MemorySwapMax=0` and `OOMPolicy=stop`.
Confirm the kernel's own values too, because a unit property and the cgroup
attribute can differ while a runtime override is in force:

```bash
cg=/sys/fs/cgroup$(systemctl show -p ControlGroup --value codegraph-engine.service)
cat "$cg/memory.high" "$cg/memory.max" "$cg/memory.swap.max"
```

The defaults report `max`, `34359738368` and `0`. `memory.events.local` counts
the pressure the engine met while that cgroup exists. A non-zero `oom_kill`
records an OOM kill, but it is not on its own proof that `MemoryMax` was the
trigger: a host-wide OOM can kill the engine below its ceiling. Read `max` and
`oom` alongside it, and correlate the kill with the kernel journal
(`journalctl -k`) before raising the ceiling. systemd recreates the service
cgroup when the unit stops, so these counters restart at zero after an
automatic restart. The unit journal's `oom-kill` failure and the memory peak it
prints are the durable record.

Do not use `systemctl revert codegraph-engine.service` to undo a local
override. It restores the vendor unit and removes every drop-in, including the
managed `resources.conf`, and the next converge rewrites the managed file but
cannot restore state the reverted run changed. Change the role variables and
run the playbook again instead. A runtime `systemctl set-property --runtime`
override is a separate drop-in that persists until it is removed or the host
reboots; the managed file replaces it only for the settings the managed file
itself assigns, so an override of a setting the managed file omits, such as
`MemoryHigh`, stays in force. Inspect `systemctl cat` and `DropInPaths` and
remove identified runtime fragments; the
[migration guide](migration-issue-426-codegraph-engine-memory-ceiling.md#retiring-the-reference-host-hot-fix)
describes the procedure.

When `agent_tools_manage_codegraph_daemon` is false the role neither validates
nor writes the drop-in, and the ownership hand-off leaves an existing drop-in
beside the unit.

#### CodeGraph daemon index exclusions

The role appends one `--exclude <name>` argument to the unit's `ExecStart` for
each entry of `agent_tools_codegraph_daemon_exclude_dirs`:

```text
  --serve --socket /run/codegraph/cg-engine.sock \
  --exclude target \
  --exclude node_modules \
  ...
```

The default list is `target`, `node_modules`, `.git`, `dist`, `build`, `.venv`,
`venv`, `__pycache__`, `.uv-cache`, `.cache`, `.cargo`, `site-packages`,
`.hypothesis`, `.pytest_cache`, `.ruff_cache` and `.mypy_cache`. The role
defaults explain each entry. CodeGraph 0.21.0 skips any directory whose
basename equals an entry, at any depth, in addition to its own built-in list.
The engine applies these exclusions to the initial index and to later file
changes. For example, a package installed into `.venv/` after the worktree is
attached stays out of the index. The 2026-11-19 addendum to
`docs/adrs/adr-0008-codegraph-resident-daemon.md` records this scope.

The exclusions shrink the index only. **They do not reduce inotify watches.**
The engine's file watcher still adds one watch for every directory of each
attached worktree, including excluded ones, and for every directory created
later. A measurement against the real binary found the same watch count with
and without exclusions; see the 2026-10-24 addendum to
`docs/adrs/adr-0008-codegraph-resident-daemon.md`. Issue site issue 327 tracks
bounding the watches. Until then, stopping the engine releases all of its
watches, and removing generated trees from worktrees is the only way to lower
the count while the engine keeps running. Check it with:

```bash
pid=$(systemctl show -p MainPID --value codegraph-engine.service)
sudo sh -c "grep -h '^inotify wd:' /proc/$pid/fdinfo/* | wc -l"
sysctl fs.inotify.max_user_watches
```

Override the whole list in inventory; Ansible replaces lists rather than
merging them, so start from the defaults and add or remove names:

```yaml
agent_tools_codegraph_daemon_exclude_dirs:
  - target
  - node_modules
  # ...the remaining default names...
  - generated-out
```

Keep `.uv-cache`, `site-packages` and `.hypothesis` in an override. The
engine's built-in list does not cover them, so dropping them puts those trees
back in the index, and the agent instructions deployed by this role tell agents
that the default names are excluded.

An empty list renders no `--exclude` argument and leaves only the engine's
built-in exclusions. See the
[index exclusions migration guide](migration-issue-326-codegraph-index-exclusions.md)
for affected hosts and the restart this causes. Each entry must be a bare
directory name of letters, digits, `.`, `_` and `-`, must not start with `-`,
and must not be `.` or `..`. The role rejects anything else, including a string
in place of a list, with `[codegraph-daemon-invalid-exclude-dirs]` before it
writes the unit. A changed list rewrites the unit, reloads the system units and
restarts an active daemon; the engine runs under the system manager, so the
reload is `systemd.daemon_reload`, not a user-manager one. When
`agent_tools_manage_codegraph_daemon` is false the role neither validates nor
renders the list.

#### CodeGraph engine liveness check

`Restart=always` brings the engine back when it exits, but not when it stays
running and stops answering. On the reference host that left every agent with
"Codegraph MCP failed to connect" for hours until someone restarted the service
by hand. The role therefore installs `codegraph-engine-liveness.timer`, which
runs `codegraph-engine-liveness.service` every five minutes. Each run:

1. skips the check when the engine is stopped, or started less than ten
   minutes ago, so a cold start or an operator's `systemctl stop` is left alone;
2. attaches a small root-owned workspace, `/opt/codegraph/liveness-probe`, and
   sends one MCP `initialize`, the same first exchange an agent makes;
3. tries up to three times, 30 seconds apart, and checks the engine again
   after every failed attempt, giving up if it stopped or restarted itself; and
4. restarts `codegraph-engine.service` when every attempt fails, at most three
   times in any hour.

Every run writes one line to the journal:

```bash
journalctl -u codegraph-engine-liveness.service --since today
```

| Line                                                     | Meaning                                                |
| -------------------------------------------------------- | ------------------------------------------------------ |
| `outcome=healthy attempt=1 elapsed_ms=42`                | The engine answered                                    |
| `outcome=skipped reason=startup-grace`                   | Too soon after a start; also `engine-inactive`         |
| `outcome=restarted reason=initialize-timeout attempts=3` | The engine never answered and was restarted            |
| `outcome=restart-suppressed reason=...`                  | It never answered, but the hour's restarts are used up |
| `outcome=restart-failed reason=...`                      | It never answered and the restart failed               |

The reasons are `initialize-timeout` (connected, never answered),
`socket-unavailable` (nothing listening), `disconnected` (hung up) and
`invalid-response` (an error, malformed or over 1 MiB). A restart that could
not be recorded is not made, and its line ends `history=unwritable`. A restart
history that could not be read ends the line with `history=damaged` or
`history=unreadable`; it then counts as empty, so it never blocks a restart,
and the next recorded restart rewrites it. When the history can be neither read
nor written, the line carries both problems, for example
`history=unwritable history_read=damaged`.

A restart recorded in the future, as a backward clock step leaves a genuine one
or corruption leaves a bad one, counts as made at the time of the check, and
the check saves it that way. A clock step back therefore never grants extra
restarts. Once that rewrite is saved, a future-dated record holds the budget
spent for at most one window, measured on the wall clock. The budget is only as
good as that clock:

- If the rewrite cannot be saved, every suppressed line ends
  `history=unwritable` and the service fails, and the future-dated records keep
  the budget spent until the wall clock passes them or a later rewrite
  succeeds. Fix the state directory's permissions or free space to clear it.
- A further step back before the window ends restarts that window, so the budget
  stays spent for longer.
- A step forward expires the records early, so restarts can resume before an
  hour of real time has passed. The cap still holds within each window.

Rocky Linux runs `chronyd` by default. Its stock configuration steps the clock
only just after boot and slews it afterwards, so such steps are rare.

A suppressed or failed restart, or a run that cannot read the engine's state,
makes the service fail, so it also appears in `systemctl --failed`. Run a check
at once with `sudo systemctl start codegraph-engine-liveness.service`.

The restart budget assumes one check at a time. The service provides that:
starting it while a check is still running joins that run instead of starting
another. Do not run the check's command directly beside the timer, because two
concurrent checks could each restart the engine against the same budget.

| Variable                                                | Default | Effect                                             |
| ------------------------------------------------------- | ------- | -------------------------------------------------- |
| `agent_tools_codegraph_liveness_enabled`                | `true`  | Installs and starts the timer; `false` disables it |
| `agent_tools_codegraph_liveness_interval`               | `5min`  | Time between runs, in whole `s`, `min` or `h`      |
| `agent_tools_codegraph_liveness_timeout_seconds`        | `60`    | How long one attempt waits for `initialize`        |
| `agent_tools_codegraph_liveness_attempts`               | `3`     | Failed attempts in one run before a restart (1-99) |
| `agent_tools_codegraph_liveness_retry_delay_seconds`    | `30`    | Pause between attempts                             |
| `agent_tools_codegraph_liveness_startup_grace_seconds`  | `600`   | Engine uptime below which a run does not check     |
| `agent_tools_codegraph_liveness_max_restarts`           | `3`     | Restarts allowed per window; `0` only reports      |
| `agent_tools_codegraph_liveness_restart_window_seconds` | `3600`  | Length of that window                              |

The role refuses a malformed value with `[codegraph-liveness-invalid-settings]`
before it writes anything. Set `agent_tools_codegraph_liveness_max_restarts: 0`
to watch an engine without ever restarting it. The restart history lives in
`/var/lib/codegraph-liveness/restarts.json`; deleting it resets the hourly
budget. A restart ends every agent session attached to the engine, so each
agent reconnects and its worktree is indexed again. Sessions to a silent engine
are already failing, which is why the check restarts at all.

The check runs as root only so that it can restart the engine. It holds no
capabilities, reaches the engine's socket through the `lody` group, and can use
only Unix sockets. Handing the engine off
(`agent_tools_manage_codegraph_daemon: false`) also stops and disables the
timer.

The check recovers a stuck engine; it does not stop the engine getting stuck.
Site issue 426 tracks the memory limits that caused the stalls, and ADR 008's
2026-11-21 addendum records the evidence. Hosts that already run the engine
should read the
[liveness check migration guide](migration-issue-429-codegraph-engine-liveness.md).

The design rationale for the shared engine and its restart policy is recorded in
`docs/adrs/adr-0008-codegraph-resident-daemon.md`, and
[ADR 016](adrs/adr-0016-codegraph-dedicated-user.md) supersedes its user-scoped
placement. Operators moving an existing host to the dedicated user should
follow the [migration guide](migration-issue-331-codegraph-dedicated-user.md).
Operators upgrading from an earlier release should also follow
`docs/migration-0.2.0-codegraph-resident-daemon.md`.

## The mcp CLI

The `mcp` CLI turns MCP servers into terminal commands. It reads its server
registry from `$MCP_CONFIG_DIR/servers.json` when that variable is set and
otherwise from `~/.config/mcp/servers.json`; the `mcp_cli` role manages the
latter, which is what managed hosts use.

The managed CodeGraph entry uses the same absolute launcher as the agent
clients. A manually maintained registry must use the account's absolute home
path; JSON command values do not expand `~` through a shell.

The role publishes two servers:

```json
{
  "mcpServers": {
    "deepwiki": {
      "url": "https://mcp.deepwiki.com/mcp"
    },
    "codegraph": {
      "args": [],
      "command": "/home/you/.local/bin/codegraph-mcp",
      "env": {
        "CODEGRAPH_ENGINE": "1"
      }
    }
  }
}
```

DeepWiki answers questions about public repositories over HTTP. CodeGraph uses
the same guarded launcher described in [CodeGraph MCP](#codegraph-mcp). The
`agent_tools` role installs that launcher; the upstream Bun package remains
separate and updateable.

The registry is operator-editable, so the role merges rather than replaces.
Servers added by hand and unrelated top-level keys such as `serverAuth` are
carried through untouched; only the two managed entries are rewritten, and each
is replaced wholesale rather than deep-merged so a superseded transport cannot
survive as a stale `command` beside a new `url`. Re-running the playbook makes
no change once the merged content matches the file on disk.

Operator-owned entries can contain credentials. The role therefore keeps the
configuration directory at mode `0700` and registry at mode `0600`.

### `mcp_cli_registry` module

The public `df12.agent_configs.mcp_cli_registry` module owns the same
read-validate-merge-write transaction when it is needed outside the site-local
role. Supply the registry `path`, its shared `lock_path`, and a
`managed_servers` mapping. The module preserves unrelated registry content and
replaces each named server definition wholesale. `max_bytes` limits the size of
an existing registry before it is parsed (the default is 1 MiB), `mode` must be
the private `0600` permission, and `lock_timeout` accepts finite values from
`0` through `60` seconds.

For example:

```yaml
- name: Manage an MCP CLI registry
  df12.agent_configs.mcp_cli_registry:
    path: "{{ ansible_env.HOME }}/.config/mcp/servers.json"
    lock_path: "{{ ansible_env.HOME }}/.config/mcp/servers.json.lock"
    managed_servers:
      deepwiki:
        url: https://mcp.deepwiki.com/mcp
    mode: "0600"
```

The module supports Ansible check mode. It reports whether the registry would
change, without writing the registry or creating its lock file; its lock metric
is `not-attempted`. The role uses this module with `mcp_cli_servers_path`,
`mcp_cli_registry_lock_path`, and the `mcp_cli_servers` mapping, and keeps
registry content out of diffs and module results.

#### Migration from the helper

Earlier role versions copied a private helper to the path held in
`mcp_cli_registry_helper_path` and invoked it with `ansible.builtin.command`.
The transaction now comes from the collection module, so remove overrides of
that helper-path variable. Keep using `mcp_cli_config_dir`,
`mcp_cli_servers_path`, `mcp_cli_registry_lock_path`, and `mcp_cli_servers` to
configure the role; callers that used the helper directly should use the module
interface above instead.

### Diagnostics

To collect secret-safe registry diagnostics during a playbook run, set
`mcp_cli_debug=true` and run Ansible with at least one verbosity flag, for
example `ansible-playbook -v -e mcp_cli_debug=true ansible/site.yml`. The role
reports only whether the registry was new or existing, whether the merge
updated it, the managed server names, and the roles that provide their runtime
tools. It never renders the registry contents or preserved operator values.

Malformed operator configuration fails with a bounded category:
`[invalid-json]` for invalid JSON and `[invalid-registry-shape]` when the root
or `mcpServers` value is not an object. An invalid `mcp_cli_servers` override
reports `[invalid-managed-server-set]`. A registry larger than
`mcp_cli_max_registry_bytes` reports `[registry-too-large]`; the limit defaults
to 1 MiB. If the registry lock cannot be acquired within
`mcp_cli_lock_timeout_seconds` (10 seconds by default; finite values from `0`
through `60` seconds are supported), the role reports `[lock-timeout]`.

Override `mcp_cli_servers` to manage a different set of servers, or
`mcp_cli_config_dir` when a host keeps the registry somewhere other than
`~/.config/mcp`.

## Bun package requests

The `node_packages` role passes each package entry to the `bun_global` module,
which accepts a name, an optional exact `version`, and an optional `spec`.
`spec` is an explicit installation target for `bun install -g`, such as a Git
reference or a tarball URL; it is mutually exclusive with `version`, because
the two name the same thing in different ways. The role's own profile supplies a
`spec` only for `css-view`, which is installed from a pinned repository commit
by default.

### Reapplication and idempotence

A request that names no `spec` is satisfied by any installed version. The
module reads the installed version from the package's own metadata under the
global directory, installs only when the package is missing or the requested
`version` differs, and otherwise reports no change, so a user-installed update
survives a playbook run. The global manifest is consulted only for the install
target a `spec` request compares against and for the `trustedDependencies`
list, so a package whose manifest entry is absent is still inspected through
its own metadata.

A package marked `trust_postinstall` is trusted once, and only if there is
something to run. A package whose manifest declares no `preinstall`, `install`
or `postinstall` script (an empty one is none), and has no `binding.gyp`, needs
no trust, so no command runs and no change is reported. The `prepare` scripts
count as well for a git package, judged by the target Bun recorded in its
global manifest, whether or not the request names a `spec`. A registry version,
a local path or a tarball does not count them. If the manifest or the recorded
target does not settle the question, the module trusts the package.

A requested trust step reports why it did or did not ask in `trust_decision`:

| Value                   | Meaning                                                 |
| ----------------------- | ------------------------------------------------------- |
| `already_trusted`       | Bun already records trust for the package.              |
| `no_scripts`            | There is nothing to run.                                |
| `has_scripts`           | There are scripts, so trust is asked for.               |
| `could_not_tell`        | A manifest gave no answer, so trust is asked for.       |
| `decided_after_install` | Check mode only: the package has still to be installed. |

A manifest or `binding.gyp` that cannot be looked up, a manifest that cannot be
read, or one of the wrong shape also draws a warning that names the path and
the fault, never the contents. An absent file does not.

A request that names a `spec` is re-applied whenever the target recorded in the
global manifest differs from the requested one. Bun records a Git or URL target
in the form it was given:

- An unchanged pin therefore plans no install. A second run reports no install
  change, though a separately requested trust step may still run.
- A pin that has moved to a different revision plans an install, and the run
  reports `changed` and names the new target.
- A target Bun normalizes when it records it never compares equal, so that
  request installs on every run. This errs towards honouring the operator's
  target rather than silently accepting a package built from something else.

For a package that is already installed, only the recorded target decides
whether further work is planned, so a request with a moved `spec` installs even
though a version is already present. A package whose metadata is absent
installs regardless of what the manifest records, because there is nothing to
compare against.

### Validation rules

A request that cannot name a package is refused before any command runs. The
module reports the reason as the module's `msg`:

- `name`, `spec`, and `version` must not be present but empty. An empty string
  is not the same as omitting the parameter: `spec: ""` was accepted by earlier
  releases and compared unequal to every recorded target, so the package was
  reinstalled on every run.
- A blank `name` is refused for both `state: present` and `state: absent`.
- `spec` and `version` together are refused by Ansible's own mutual exclusion
  before the module's message is reached.

With `state: present`, a skill definition that supplies no description is also
refused, and text of spaces alone counts as none. `openai_yaml` and
`openai_yaml_content` are mutually exclusive whenever both are supplied:
because the check is on presence rather than truthiness, an empty
`openai_yaml: {}` beside a non-empty `openai_yaml_content` is refused instead
of one of the two silently winning. That rule applies to
`df12.agent_configs.codex_cli_skill`, whose managed files are `SKILL.md` and
optional support files such as `agents/openai.yaml`.

Hosts that install a Bun package from an explicit `spec`, or that pass any of
these parameters, should follow the
[0.2.0 Bun package request migration note](migration-0.2.0-bun-package-requests.md)
before their next convergence.

## pi Coding Agent

The `node_packages` role installs `@earendil-works/pi-coding-agent` globally
through Bun. The package needs no post-install trust, and its `pi` command is
available from the managed shell PATH once the playbook has run.

## css-view

The `node_packages` role installs `css-view` globally from the Leynos GitHub
repository through Bun. The package is pinned to a repository commit and trusts
its post-install script so Playwright downloads the browser binaries needed by
the command, including Chromium. The site supplies the entry through
`node_packages_extra_bun_packages` in
`ansible/group_vars/all/node_packages.yml`.

Run `css-view` from the managed shell PATH:

```bash
css-view https://example.org --browser chromium --pretty
```

## TypeScript compiler

The `node_packages` role installs `@typescript/native-preview` through Bun and
links `~/.local/bin/tsc` to the `tsgo` executable in `~/.bun/bin`. Earlier
releases linked `tsc` to `~/.local/bin/tsgo`, which nothing creates, so the
command did not run; the next run repoints the link.

When the role installs a package, Bun publishes its commands in `~/.bun/bin`,
because later tasks run and link them there. A `BUN_INSTALL_BIN` in the
environment of the Ansible run does not change that. The role does not
reinstall a package that is already at the wanted version, so it does not move
commands that an earlier installation published elsewhere. On such a host,
publish them once as the owner, before the next run, as the
[0.2.0 Bun global command directory migration note](migration-0.2.0-node-packages-bun-global-bin.md)
describes.

## agent-browser

The `node_packages` role installs `agent-browser` `0.34.0` globally through
Bun. When that package installation changes, the role runs
`agent-browser install` to install its browser assets. An unchanged package
does not repeat the post-install action.

The `agent_tools` role installs the matching `agent-browser` skill from the
upstream `v0.34.0` tag for every configured agent. The package version and
skill tag share one playbook variable so they cannot drift during an
intentional version update.

## Sccache Environment

The `sccache_user` role writes these environment values for Codex and Claude:

- `RUSTC_WRAPPER`
- `RUSTC_HEARTBEAT_SECS`
- `SCCACHE_DIR`
- `SCCACHE_CACHE_SIZE`

Codex receives them under `shell_environment_policy.set` in
`~/.codex/config.toml`, which is the table it passes to tool shells. Earlier
releases wrote them to a top-level `[env]` table. Codex ignores that table and
warns about it in every session, so the role removes it, including any entries
added by hand. A value that is still wanted belongs in
`shell_environment_policy.set`, as text; the
[migration note](migration-0.2.0-codex-sccache-environment.md) shows how.
Claude receives the values under the JSON `env` object in
`~/.claude/settings.json`.

Claude also receives a scoped `PATH` value in `~/.claude/settings.json` so
stop-hook commands can find user-installed tools without changing Codex or the
system environment. The role builds the user-owned path entries from the
managed user's home directory and includes `~/.cargo/bin`, `~/.local/bin`, and
`~/.bun/bin`.

The obsolete `~/.claude/config.toml` file is removed because Claude does not
use that TOML path for these settings.

While compile admission is enabled, the role leaves `RUSTC_WRAPPER` to
`build_limits_user`; see [Concurrent build limits](#concurrent-build-limits).

## Concurrent build limits

Compile admission limits how many Cargo compiler groups run at once across the
machine, for every agent, repository and worktree, without changing any
command. A guildmaster token pool holds the budget, and the owner's admission
supervisor takes one token per compiler group and returns it when every process
of that group has exited. Compilations still go through sccache. The package
that provides the adapters, the supervisor and the status, recovery and metrics
commands is developed in
[leynos/buildlimits](https://github.com/leynos/buildlimits); its user's guide
is the authority for what the commands print and how the supervisor behaves,
including the wording of recovery guidance that later releases refined. This
guide covers provisioning it. Both flags default to `false`:

| Variable                                             | Effect                                                                               |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `dev_env_build_limits_provision`                     | Install the pool, the adapters and the owner's services                              |
| `dev_env_build_limits_enabled`                       | Route Cargo and the agents' compilers through admission                              |
| `build_limits_slots`                                 | Compiler groups admitted at once; `2` by default                                     |
| `build_limits_cache_outcomes`                        | `off` by default; a site selects `record` for observational sccache outcomes         |
| `build_limits_cache_outcomes_max_age_days`           | Oldest retained outcome age in days; `30` by default, `0` disables age eviction      |
| `build_limits_cache_outcomes_max_bytes`              | Logical uncompressed bytes retained across history; the legacy `12582912` by default |
| `build_limits_cache_outcomes_max_records`            | Record cap; `0` means no cap in segmented mode                                       |
| `build_limits_cache_outcomes_archive_headroom_bytes` | Temporary archive replacement headroom outside the retained budget                   |
| `build_limits_cache_outcomes_archive_preset`         | XZ preset from 0 to 8; `6` by default (`9` exceeds the 512M bound)                   |
| `build_limits_cache_outcomes_archive_enabled`        | Install, enable and start the archive oneshot and daily timer                        |
| `build_limits_nofile_limit`                          | Supervisor soft and hard open-file limits; `524288` by default (minimum `4096`)      |
| `build_limits_serialize_mold_links`                  | Add `MOLD_JOBS=1` so the owner's mold links run one at a time; `true` by default     |

*Table: compile-admission switches; a site's recording opt-in and retention
policy are in host variables.*

On every host, whether or not outcomes are recorded, a compile through a rustup
proxy now has one extra step before it asks for admission: `build-limits-rustc`
runs `rustc --print sysroot` to find the toolchain's own compiler. The package
measured about 31 ms for that call and limits it to 10 seconds. A lookup that
fails does not fail the build; the request goes on through the proxy and, where
outcomes are recorded, loses its own label. Do not compare build timings from
before and after this pin directly.

A known limitation of this pin: the lookup's duration is not measured, so
status and metrics cannot show how much of a slow build the lookup accounts
for, and only a host that records outcomes in sccache mode counts lookups that
fail. [leynos/buildlimits#158](https://github.com/leynos/buildlimits/issues/158)
tracks the measurement.

The managed sccache 0.14.0 supports RFC 0002 W1 outcome recording. This records
bounded, private observations without changing admission order or token
accounting. The first rollout from the older package pin needs two passes at a
quiet point. Run the first pass from the repository checkout with recording
off, after installing the playbook's collection dependencies:

<!-- tested-example: build-limits-recording-first-pass -->
```bash
make molecule-dependencies
PACKAGING_MODULES=./ansible/ansible_collections/df12/packaging/plugins/modules
AGENT_MODULES=./ansible/ansible_collections/df12/agent_configs/plugins/modules
ANSIBLE_CONFIG=./ansible/site.cfg \
ANSIBLE_COLLECTIONS_PATH=./ansible/ansible_collections:~/.ansible/collections:/usr/share/ansible/collections \
ANSIBLE_LIBRARY="${PACKAGING_MODULES}:${AGENT_MODULES}" \
ANSIBLE_MODULE_UTILS=./ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
ansible-playbook -i ansible/inventory.ini ansible/site.yml \
  -e build_limits_cache_outcomes=off \
  -e build_limits_cache_outcomes_archive_enabled=false
```

The first pass also disables the archive timer: the role refuses an enabled
timer without recording, and stopping it before the policy write keeps a
previously enabled timer from applying a newer bound. Confirm that the owner's
uv receipt names the new pin and that `build-limits-status --json` reports
`admission.ready: true` without a `cache_outcomes` section. The role also
requires its pending restart marker to be absent. Only then, at another quiet
point, run `make site` to apply the `record` setting, the retention policy (for
example 30 days / 15,000,000,000 bytes) and the archive timer. A direct first
pass with `record` stops before package installation; a dry run reports the
required stage. `record` requires `build_limits_cache_mode: sccache`; switching
to `direct` also requires `build_limits_cache_outcomes: 'off'`. The
[developers' guide](developers-guide.md) describes the pin and rollout order.
After activation, check `build-limits-status --json` for an enabled
`cache_outcomes` section and `build-limits-metrics --since 1d` for outcome
evidence. An empty outcome history is not a cache hit or a failed deployment:
the recorder needs completed cached builds and a supported live cache server. A
request that cannot be labelled from its own evidence still needs an eligible
quiet window. The
[per-request label migration note](migration-0.2.0-build-limits-request-labels.md)
describes the labels, the history format and what a downgrade needs. After a
later sccache upgrade, an unsupported statistics reading can disable recording
while compile admission continues. If history stays empty, rerun
`build-limits-status --json`. An unsupported reading reports
`cache_outcomes.enabled: false` and
`cache_outcomes.last_reason: unsupported_version`; plain `build-limits-status`
includes `last reason unsupported_version`. A `reason: recorder_disabled`
instead describes a failed recorder shell and does not identify an unsupported
version. Check the live sccache server version against the recorder's supported
versions before treating empty history as normal.

While a host records outcomes in sccache mode, sccache runs a generated shell
shim in place of `rustc`. The supervisor writes the shims under
`$XDG_RUNTIME_DIR/buildlimits/shims` and a marker file for each running cached
compile under `$XDG_RUNTIME_DIR/buildlimits/markers`. The runtime directory
must allow programs to run from it; otherwise requests fall back to the counter
window and are not labelled from their own evidence.

- `build-limits-status` adds `N labelled of M outcomes` to its recording line:
  the outcomes since the supervisor started that are known to be a hit or a
  miss, out of all outcomes. The clause appears once at least one outcome is
  labelled.
- The same line adds `window fallbacks: <reason> <count>` for requests left to
  the counter window. A failed rustup lookup appears here, for example as
  `proxy_unanswered`. The clause appears once a fallback has occurred. A host
  that does not record outcomes reports no such count.
- `build-limits-metrics` adds `labelled`, the number of hit or miss outcomes in
  the chosen window, and `label_rate`, their share of the window's outcomes.

History is written in format version 6 while recording is on. Version 5 and
older history stays readable. See the
[migration note](migration-0.2.0-build-limits-request-labels.md) before going
back to an older pin.

Codex receives `RUSTC_WRAPPER`, `RUSTDOC`, `BUILD_LIMITS_RUSTUP` and
`BUILD_LIMITS_HEARTBEAT_SECS` through `shell_environment_policy.set`, which
supplies its tool shells independently of the systemd user environment. A field
trace with Codex CLI 0.153.4 found that Codex does not pass a top-level `[env]`
table to tool shells; see site issue 328. For the migration on the next enabled
run, see the Codex compile-admission
[migration note](migration-issue-332-codex-shell-environment-policy.md).

### Priority admission

Admission is first-in, first-out unless a host opts in. The admission role's
`admission_priority` setting is `off` by default; `gating` lets
procedural-macro and build-script compiles overtake queued work, because other
crates must wait for them. `admission_priority_max_bypass` (default `4`, from 1
to 1000) bounds how many times one request may be overtaken before it is
protected, so ordinary work cannot wait indefinitely. While the switch is `off`
the role renders neither key and the supervisor configuration is unchanged, so
a package pin that predates the keys is unaffected. The role refuses an unknown
switch value or a bound outside the range before it writes the file, and it
checks the bound while the switch is `off` too. A bound given as text may have
at most 19 digits, leading zeros included. Both settings are described in
leynos/buildlimits#109 and leynos/buildlimits#121.

Enable in this order. First run the role with the switch still `off`, so that
the host has a package that knows the keys. The default `admission_package_rev`
does; a site that overrides it must first move to a commit that includes
leynos/buildlimits#121. If the host runs a release that predates
leynos/buildlimits#14, pause builds before that first run, because its
supervisor restart terminates running compiles. Only then, at a quiet point, set
`admission_priority: gating` on one host and run the role again. The
[0.2.0 migration note](migration-0.2.0-build-limits-priority-admission.md)
covers the settings, who is affected and how to go back.

### Retention and archiving

A host with `build_limits_cache_outcomes_max_age_days: 30` and
`build_limits_cache_outcomes_max_bytes: 15000000000` retains cache-outcome
history for **30 days or 15,000,000,000 logical uncompressed bytes**, whichever
bound is reached first. The byte budget is decimal: 15,000,000,000 bytes, not
15 GiB. `max_records: 0` removes the package's legacy 10,000-row cap in
segmented mode, so neither bound can be shortened by a smaller hidden count
limit. The byte budget counts active, sealed and archived history, including
segment headers and every row's terminating newline. An archive contributes its
sidecar's logical size, so XZ compression never moves the boundary; physical
compressed bytes are reported beside it. Eviction is oldest-first: rows older
than the age cutoff, then the leading rows of closed history until the byte or
record bound is met. A positive byte budget below the package's 172-byte
replacement header is refused before anything is written, because the
supervisor loads the same floor.

A byte budget above one 12 MiB segment, or zero for an unlimited budget,
switches the store to segmentation at the next supervisor start. Existing rows
are not rewritten: new appends seal into `cache-outcomes.sealed`, and the
timer's archive command compresses sealed segments into
`cache-outcomes.archive` using the package's writer-coordinated protocol. The
salt file, record domain and compile-admission behaviour do not change. No
temporary host-side archive or retention workaround was installed, so there is
no separate history to retire; the managed replacement adopts the existing
store in place. A running supervisor keeps the policy it loaded at start, so a
reduced bound reaches the writer at its next restart and closed history at the
next archive or retention run.

`buildlimits-outcome-archive.service` is a non-interactive oneshot started by a
daily, persistent user timer. It runs `build-limits-outcome-archive run` under
bounded CPU (`50%`), I/O (idle class, weight 10) and memory (`512M`), keeps its
state in the owner's private `~/.local/state/buildlimits`, and takes the
package's non-blocking archive lock. It never compresses the actively appended
file and never restarts the supervisor. A firing that finds the lock held, the
store unsettled or the filesystem short of headroom exits `75`, and the next
firing retries. `build_limits_cache_outcomes_archive_headroom_bytes` is the
temporary space an atomic replacement may use; it is checked separately and
never counted against the 15 GB retained-history budget. The role enables the
timer only after the running supervisor reports the rendered policy, and only
when recording, sccache mode and a segmented byte budget are configured. A run
that would change `supervisor.toml` reads the owner's user manager and stops
the timer and any running archive command first, even when activation is
deferred, because the archive command reads that file directly. A run that
cannot reach the manager fails closed, since it cannot rule out a live unit;
check mode reports the plan instead. Activation restarts the supervisor,
verifies the policy, then enables the timer.

A run with `admission_activate: false` still installs the archive units, and a
timer that an earlier run enabled keeps firing the definition that the user
manager loaded last. Such a run therefore asks the manager whether either
archive unit is out of date, and reloads the manager if one is. The reload
starts, stops and restarts nothing. A run with no manager, meaning neither its
private socket nor its process, skips the question. A run fails when a manager
that is present cannot answer. Find out why it does not, for instance with
`systemctl --user is-system-running` and `journalctl --user`, and rerun once it
answers. Check mode asks nothing, so it does not report a pending reload.

When upgrading from a release whose archive unit set `PrivateTmp=yes`, remove
any drop-in that sets it and run `systemctl --user daemon-reload`. The
[migration note](migration-0.2.0-outcome-archive-privatetmp.md) gives the steps.

If a run of the archive service exits `1` and reports `reason: unreadable`, a
file or directory it needs could not be used. The report uses that reason for
every filesystem error except a full disk or an exhausted quota, which it calls
`no_headroom`, and a run that stops early shows `history: 0 records` whatever
is stored, so check these causes in turn:

- A sandboxing option that needs a namespace. The managed unit must not set one
  such as `PrivateTmp=yes`: a user manager then runs it in a private user
  namespace in which root-owned `/` and `/home` appear as uid 65534, and the
  archiver refuses a state directory below an owner other than the user or
  root. Look for one, or a drop-in that sets one, in
  `systemctl --user cat buildlimits-outcome-archive.service`.
  `RestrictNamespaces=` needs no namespace and can stay. Remove any drop-in
  that sets a namespacing option and run `systemctl --user daemon-reload`.
- The owner and permissions of `~/.local/state/buildlimits`, its files and the
  directories above it.
- Input or output errors in the system journal.

Confirm that the next timer firing reports `status: ok`.

Report the effective policy and retained history with:

```bash
build-limits-status --json
build-limits-outcome-archive inspect --json
build-limits-outcome-archive retain --dry-run
```

`build-limits-status` reports the limits the running supervisor adopted and the
active file's rows and logical bytes. `inspect` reports the same limits plus
retained records, logical and physical bytes, the observed span, evictions,
gaps, missing or corrupt sidecars and dropped entries. Its `--json` form is
stable. The `build-limits-metrics --max-records` option is a journal-query cap,
and the supervisor's `attributed` and `readings` counters are lifetime
counters, not retained history.

### Provision

Set `dev_env_build_limits_provision: true` and run `make site`. The privileged
play installs the pinned guildmaster package and `kernel-modules-extra` for the
running kernel, sets the capacity and adds the owner to the `guild` group. The
owner's play installs the `buildlimits` package from
[leynos/buildlimits](https://github.com/leynos/buildlimits) as a uv tool, which
provides `build-limits-rustc`, `build-limits-rustdoc`,
`build-limits-supervisor`, `build-limits-status`, `build-limits-recover`,
`build-limits-metrics` and `build-limits-outcome-archive` in `~/.local/bin`. In
cached mode it enables the sccache service but starts the notifying supervisor
first; systemd starts sccache only after the supervisor accounts for previous
cache work and sends `READY=1`. In direct mode, the managed cache stays
stopped. When cached mode needs to start an inactive supervisor, provisioning
refuses if the cache is active or its state cannot be verified as stopped;
coordinate a quiet drain, stop the managed cache, and rerun provisioning. An
already-active supervisor and cache can continue under unchanged settings. A
changed package, setting or unit restarts the supervisor gracefully (see
[Install the pinned package](#install-the-pinned-package)); the guard on an
active cache is the only refusal.

After activation, the admission role retries a failed
`build-limits-status --json` query for a bounded period (15 retries, two
seconds apart by default). If it still fails, provisioning stops at the
readiness check and reports the final return code, stdout and stderr,
supervisor service properties, and a 50-line journal tail. It does not continue
into process or credential checks. Malformed JSON, missing required fields,
unhealthy status and an unexpected cache mode receive separate diagnostics. A
stopped or restarting supervisor is reported as a service-state failure; the
device-group diagnosis is reserved for a running process whose credentials lack
the group. The admission role
[operator guide](../ansible/ansible_collections/df12/buildlimits/roles/admission/README.md)
documents these checks and the retry variables. Retained failure output may
include request labels and working directories from status JSON or journal
entries, so restrict access accordingly. See the
[0.2.0 readiness migration note](migration-0.2.0-build-limits-admission-readiness.md)
for operator guidance.

`make check` previews guildmaster changes without verifying live capacity;
post-activation capacity verification runs during actual deployment.

#### When capacity verification fails

The role accepts one kind of evidence for the running pool: the `--tokens`
value in the argument vector of the daemon's *main process*, read from
`/proc/<MainPID>/cmdline`. The unit expands `/etc/sysconfig/guildmaster` into
that vector when it starts, so it records what this process was started with,
even if the file has changed since. The daemon rejects an invalid `--tokens`
value with exit status 2 before it creates the pool, so a process that is
running holds the capacity its vector names. The role reads the unit's
`InvocationID` and `MainPID`, then the process's command line and start time,
then the unit again. It accepts the reading only if both reads agree and the
unit is still active.

The start-up line `token pool capacity N` in the system journal is only
corroboration. A pool that has run for weeks has had that line rotated out of
the journal, so its absence is normal and never fails verification. When the
line is present, it must agree with the command line, and a disagreement fails.

The configured `--tokens` value says what was requested, and
`build-limits-status` reports the supervisor's own `capacity` setting; neither
establishes what the running daemon actually holds. A read from `/dev/guild`
would take a token, and the device's `poll` reports only that a token is
available, so neither can be used to observe capacity.

The role fails rather than accept an unknown capacity, and names what went
wrong:

- `Fail with the module's query error` — `systemctl show` or `journalctl`
  failed. The message quotes the command and its error. Nothing is known about
  the pool; fix the query failure, which may be permissions or the service
  manager itself, and rerun.
- `Fail when the active unit reports no invocation` — the unit is active but
  reports no current `InvocationID`, so its main process cannot be bound to a
  start. `systemctl start` will not help: systemd returns success for an active
  unit without replacing its invocation. Investigate with
  `systemctl show guildmaster.service --property=ActiveState,SubState,InvocationID`
  and `journalctl --system --unit guildmaster.service`. If the unit must be
  replaced, drain and restart it as described below.
- `Fail when the unit never became active` — the unit stayed `activating` for
  the whole timeout, or settled in another state. Read
  `systemctl status guildmaster.service` and the unit's journal, including its
  exit status: exit status 2 means the daemon rejected its `--tokens` value
  before creating the pool.
- `Fail when the invocation changed during verification` — the pool restarted
  while it was being checked, so what was read belongs to an invocation that no
  longer runs. This is expected only after a planned restart. Confirm the
  invocation settles, then rerun the playbook.
- `Fail when the argument vector establishes no capacity` — the unit is active
  on a stable invocation, but its command line gives no capacity. The message
  says why: the process could not be read, the main PID changed during the
  read, the daemon was started without `--tokens` (it then sized the pool from
  the online processor count at start, which cannot be recovered), or the value
  or form is one the verifier does not accept. The journal is not the problem
  and is not consulted.

Two further failures come from the assertions that follow:

- `Require the configured capacity` — the process was started with a capacity
  that differs from `guildmaster_tokens`, or the unit is not active. The
  message quotes the command line. The configuration file may have been changed
  after the pool started: replace the pool as described below.
- `Require a retained journal line to agree with the command line` — the
  journal holds a `token pool capacity` line for this invocation that names a
  different value from the command line. The two pieces of evidence describe
  different pools, so neither is trusted. Inspect both before restarting.

Recover only the cases that need a new process: a pool started without
`--tokens`, one started with the wrong capacity, or one whose process cannot be
read. Do it at a quiet point. Record which managed cache and supervisor
services are active, stop the cache first, then stop the supervisor and wait
for its work to drain. Confirm both services are inactive. Verify that no
process holds `/dev/guild` before restarting `guildmaster.service`. Confirm the
new process's command line carries the configured `--tokens` value, then start
the previously active supervisor. If the cache was previously inactive, stop
`buildlimits-sccache.service` explicitly after the supervisor starts;
otherwise, restore the previously active cache. Rerun `make site`. If the drain
cannot complete or device holders remain, resolve that work before restarting
the pool. The role never restarts the pool on its own. A pool whose journal has
merely rotated needs no restart: the next `make site` verifies it from its
command line.

A stopped or failed unit still fails whether or not it logged a capacity. A
`make check` dry run still defers verification of a start or restart it has not
applied; it never accepts an unknown capacity in place of the deferred check.

User-manager reload timeouts can also follow an accumulation of empty compiler
scopes. Inspect the user-manager journal and the compiler scopes'
`cgroup.events` and `cgroup.procs`; preserve every populated scope. Removing
verified-empty cgroups does not immediately clear the manager's existing
in-memory unit graph. Check registered units as well as cgroup directories
before considering the cleanup complete. Keep their transient unit files until
retirement completes, so a reload preserves slice membership and collection
policy. Allow a progressing reload to finish and keep a user-manager restart as
a last resort because it interrupts Lody and unrelated user services. The
observed failure and manual cleanup results are tracked in site issue 313.

#### Install the pinned package

Provisioning installs the package from its own repository, at one commit that
the `admission` role pins in `admission_package_rev`. The managed host needs
`git` and network access to GitHub; nothing is staged from the provisioning
machine, which no longer needs `rsync`. The role runs
`uv tool install --python 3.14 --reinstall --force` for that commit only when
uv's receipt in the `buildlimits` tool environment does not already record it,
or a console script is missing or broken, so a rerun that finds the pinned
package changes nothing and restarts nothing. `--force` is what lets the new
tool take over the links that an earlier install left in `~/.local/bin`.

A host that was provisioned with the vendored `python/build_limits` package has
a `build-limits` tool environment and a staged source tree. Once the supervisor
is running the new package and reports healthy, the role removes both. It
removes the environment as a directory and never with uv's own tool removal,
which would delete the links the new tool now owns. See the
[planned `df12.buildlimits` 0.2.0 migration note](migration-standalone-buildlimits.md)
for the upgrade and rollback steps.

To adopt a newer release, change the value of `admission_package_rev` and run
`make site`; the
[developers' guide](developers-guide.md#bumping-the-buildlimits-pin) gives the
procedure. The role restarts the supervisor with
`systemctl --user restart buildlimits-supervisor.service`. From the pinned
release that restart waits for running compiler groups, keeps waiting builds
queued and returns when the new code is ready, so it can take as long as the
longest running compile. Nothing needs stopping first. A host still running a
release from before the graceful restart takes that release's old, disruptive
stop once; pause builds and wait for `build-limits-status` to report `held 0`
and `no requests waiting` before applying it.

The supervisor requests `build_limits_nofile_limit` as both its soft and hard
open-file limit. The user play passes this through
`build_limits_user_nofile_limit` to the admission role, which renders
`LimitNOFILE=` and verifies the running process's `/proc/PID/limits` values.
The managed sccache service retains its inherited limits.

The admission role checks that the user manager's hard limit and the kernel's
`fs.nr_open` can grant the requested value. If either is lower, choose a
supported value of at least `4096` that fits both limits and accommodates
caller soft limits. Raising the user manager's limit requires a separate
operator decision and a drained maintenance window; provisioning does not
change host-wide or user-manager limits. The systemd
[resource-limit documentation](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html)
describes the soft:hard form and user-manager restrictions.

A changed supervisor unit, such as a new descriptor limit, is applied by the
same graceful restart; run `make site`. If activation was deferred with
`admission_activate: false` in a direct role configuration, run
`systemctl --user daemon-reload` and then
`systemctl --user restart buildlimits-supervisor.service` yourself. The role
refuses, naming the action, if the managed cache is active or its stopped state
cannot be verified, either while starting admission without an active
supervisor or while switching to direct mode. At a quiet point, let cached work
drain, stop the managed cache, confirm its unit is `inactive` or `failed`, then
retry; do not interrupt active compiler groups. Check `MainPID` and
`/proc/PID/limits` afterwards as described in the role's
[operator guide](../ansible/ansible_collections/df12/buildlimits/roles/admission/README.md).

This change raises descriptor headroom for the supervisor. It does not prove
that descriptors are leak-free. The queue budget and relocation changes in site
issue 255 address durable descriptor handling independently of this headroom
setting. Keep three results distinct: repository tests validate the proposed
configuration, a separate host check confirms it was applied, and rerunning the
previously affected gates confirms their outcome under the new setting.

See the
[0.2.0 migration note](migration-0.2.0-build-limits-descriptor-headroom.md) for
configuration, drained deployment and recovery steps.

The first provisioning run may require this operator action:

- If the running kernel has no `cuse` module and no matching
  `kernel-modules-extra` exists, update the kernel together with
  `kernel-modules-extra`, reboot, and run `make site` again.

#### Automatic recovery of a stale user manager

Adding the owner to `guild` changes nothing for a process that is already
running, and a user manager passes its own groups to every service it starts. A
manager that started before the grant therefore keeps the admission supervisor
from opening the device, and neither a daemon reload nor a supervisor restart
changes that. Provisioning now recovers this itself.

After granting the group, the privileged play reads the running
`user@UID.service` manager's process credentials from `/proc/MainPID/status`
and compares them with the device group. The check accepts the filesystem GID
or a supplementary group, which are the identifiers a Linux file access check
uses; the effective GID alone does not authorize access. It never decides from
the account database or from whether the grant task changed anything: a
previous failed run may already have granted the group while leaving the
manager stale.

- A manager that already holds the group is left running. A second unchanged
  `make site` restarts no manager and interrupts no service.
- A stale manager is restarted once. Before it goes, provisioning stops the
  user services named in `guildmaster_drain_user_units` (the managed sccache
  server first, then the supervisor), waits until a complete scan reports no
  holder of `/dev/guild`, restarts the manager, and waits until the new manager
  process holds the group, its `/run/user/UID/systemd/private` socket exists,
  and `systemctl --user is-system-running` reports `running` or `degraded`. It
  then starts only the units that were previously running, in reverse order, so
  admission becomes ready before its cache.
- A stopped manager is started only when linger is enabled, because only a
  lingering account keeps one running. Provisioning never changes linger state;
  the `user_linger` role owns it.
- Check mode reports the restart it would make and acts on nothing. A dry run
  does not stop a service or replace a manager.

The restart replaces every service the manager runs. Compiler groups admitted
by the supervisor are terminated with it, and a transient or manually started
unit outside the configured drain list is terminated too. Enabled units return
when the new manager starts and the configured drain units are restored
explicitly. Interactive SSH sessions are separate user-session scopes and are
not ended.

The owner play then repeats the credential check before it installs or starts
any admission unit. It waits, within a bounded retry budget, for the manager's
bus to answer, and refuses a manager whose credentials still lack the group.
That refusal names the automatic recovery and, for a standalone caller that
does not use the privileged role, the manual fallback: at a quiet point run
`sudo systemctl restart user@UID.service`, or reboot, and rerun provisioning.
Restarting the supervisor alone does not help.

If the restart or the readiness proof fails, provisioning stops with the
manager's status, the last 40 journal lines, the account identity, the previous
and new manager process identifiers, the credential fields and the required
GID. Start the configured drain units at a quiet point once the manager answers
again, then rerun `make site`.

### Enable

After the host and project acceptance gates in the RFC pass, set
`dev_env_build_limits_enabled: true` and run `make site`. The owner's play
records the current wrapper values, then points Cargo's `~/.cargo/config.toml`,
Codex's `shell_environment_policy.set`, Claude's environment settings, a
`~/.config/environment.d` drop-in and a `~/.bashrc.d` fragment at the adapters.
It refuses, changing nothing, if a wrapper setting holds a value other than
`notdeadyet` or sccache. When a setting is removed from the managed list, the
next enabled run restores its recorded prior value. This removes the old Codex
`env.*` keys; an empty `[env]` table can remain. The role makes a finishing
pass when restoration is pending. An operator-changed value is left alone,
reported in a warning and dropped from the handover record.

To verify that Codex supplies the wrapper independently of inherited
environment variables, remove `RUSTC_WRAPPER`, `RUSTDOC`, `BUILD_LIMITS_RUSTUP`
and `BUILD_LIMITS_HEARTBEAT_SECS` from the launcher's environment, start Codex
without the systemd user environment, and run `printenv RUSTC_WRAPPER` in a
Codex tool shell. It should print the `build-limits-rustc` adapter path.
Restart other agents and launchers at a quiet point; running processes keep
their old environment.

A build that waits for a slot prints a line such as
`[build-limits] serde: waiting for a compile slot (1 ahead, 45s)` to standard
error. A long compilation prints `[rustc-heartbeat]` lines. If the managed
sccache server is down, a build still runs, uncached, and says so on standard
error.

Run each candidate's gates sequentially within its worktree. Other repositories
and independent worktrees may run their own gates concurrently. Start each gate
once and let Cargo's package-cache lock and compile admission queue its work; a
healthy pool with every slot held is normal operation. Use
`build-limits-status` to check health and progress, rather than waiting for the
whole host or compiler pool to become idle before submitting work. Wait outside
the queue only for an explicitly identified exclusive resource, or report
unhealthy admission. Unrelated lint or tests do not, by themselves, invalidate
functional test results.

Descriptor pressure can temporarily produce a `busy` refusal before the
supervisor records a compile request. The adapter retries that refusal with
bounded backoff under its existing supervisor-availability deadline and prints
one waiting line. Once recorded in the queue, a request continues to report
progress and remains cancellable. A persistent refusal is an infrastructure
error; the adapter never bypasses admission to run a compiler directly. When a
fully decoded request exceeds the known nonzero total descriptor budget,
admission returns a final `descriptors` refusal with the required count and
budget. A truncated frame is permanently refused for descriptor overage only
when its complete, valid compile declaration exceeds a known nonzero budget.
Fitting or unknown-budget declarations remain retryable; incomplete or
malformed input follows the existing protocol-error path. Temporary
current-headroom pressure also remains retryable.

If the supervisor cannot accept a connection because of descriptor pressure, it
pauses only the listener watch and retries on a later event-loop tick. The
listening socket and kernel backlog remain in place, so arrivals can wait while
existing requests and compiler groups continue. This controlled backpressure
does not mark admission unhealthy or change active groups or their tokens.
`build-limits-status` includes point-in-time descriptor fields; those fields
are provisional pending issue #238's observability decision.

`build-limits-status` also explains an unhealthy supervisor's reason, the
current sccache drain fault and any required recovery action. If a drain query
fails repeatedly, the supervisor retains affected tokens, reports operator
action after eight consecutive failures, and retries every 30 seconds. Let
builds using the shared cache drain, stop the owned sccache service at a quiet
point, and leave it stopped until the supervisor verifies `MainPID=0`, an
inactive or failed unit, and an empty cgroup. A live server with zero visible
compiler children is not proof that detached work has ended. Do not kill the
supervisor or interrupt active or unrelated compiler groups; its service may
remain stopping while those tokens are retained. `TimeoutStopSec=infinity`
prevents systemd from forcing that accounting to end early. Once the drain is
accounted, the unhealthy supervisor exits with status 1 and `Restart=always`
may attempt a fresh instance. `Wants=` and `Before=` order sccache startup
after supervisor readiness; they do not stop sccache when the supervisor exits.
During a normal restart, the restart barrier waits for compiler work to drain,
stops the managed cache, and verifies that it is stopped and empty before the
supervisor becomes ready; systemd then starts the cache behind that readiness.
Startup exits with status 2 if writing the barrier, stopping the cache,
completing the stop within its timeout, proving the stopped-and-empty state, or
querying the manager or cgroup fails before the status socket opens.
`RestartPreventExitStatus=2` leaves that failure down for operator action.
Follow the recovery steps below. The `retained detached work` fault means the
manager found a live cache holding compiler work beyond what the running or
draining cached groups can own; that token returns by attribution once the
excess work ends. A failed manager or cgroup query gives no count to attribute,
so its token stays held until a later probe can count the work, or until
recovery verifies the service stopped and empty.

Cancellation or signal termination can also leave a `SERVER_DRAIN` token while
the supervisor remains healthy. The supervisor returns that token by
attribution, without stopping the cache: once the live server shows no compiler
work beyond what the other running or draining cached groups can own, the token
goes back on the next poll. Release is a capacity decision, not proof that the
orphaned compiler has finished. A running cached group that has not yet spawned
a compiler can own the orphan's visible root, so the token can return while
that compiler still runs. A token stays held while the server shows work that
no cached group can own, or while that work cannot be counted. If attribution
still cannot release the token, only a recovery transaction, which stops the
cache and verifies it stopped and empty, then returns it. Under the default
`starved` policy (`admission_cache_recovery`), the supervisor opens that
transaction itself when the drain fault is live work and a request is waiting,
outside the cool-down after an earlier transaction, and either the probe finds
no visible compiler root while no cached group is moving or the drain has held
its token for 300 seconds without a break. Under `manual`, attribution still
returns the token once the orphaned work finishes and a later probe accounts
for the server's work; a recovery transaction starts only when an operator runs
`build-limits-recover`; see
[Recover a retained managed cache](#recover-a-retained-managed-cache). Enough
retained slots can use all available capacity and pause new admission. At a
quiet point, after accepted work is accounted for and status shows a healthy
supervisor with no `SERVER_DRAIN` tokens, an operator can resume caching by
starting `buildlimits-sccache.service` explicitly:
`systemctl --user start buildlimits-sccache.service`. Do not start it while a
drain is unknown or retained, or while the supervisor is unhealthy.

### Bound the sccache server's memory

Cache-miss compiles run inside `buildlimits-sccache.service`, so most of its
memory is compiler memory. By default neither it nor its slice has a limit.
Three variables of the admission role limit that memory, and a fourth sets what
an out-of-memory kill takes with it; the policy alone limits nothing. Each is
unset by default and writes one directive into the drop-in
`~/.config/systemd/user/buildlimits-sccache.service.d/20-memory.conf`:

| Variable                            | Directive       |
| ----------------------------------- | --------------- |
| `admission_sccache_memory_high`     | `MemoryHigh`    |
| `admission_sccache_memory_max`      | `MemoryMax`     |
| `admission_sccache_memory_swap_max` | `MemorySwapMax` |
| `admission_sccache_oom_policy`      | `OOMPolicy`     |

With all four unset, the role removes only a `20-memory.conf` that it wrote,
which it knows by the comment at its head; a handwritten file of that name is
left in place. Setting any of the four replaces it.

A slot admits one compiler with every process it starts, such as its linker, so
size the limit for `admission_slots` times the largest combined peak of one
such group, plus the server.

Hosts that upgrade need no action: see the
[build-host memory policy migration note](migration-0.2.0-build-host-memory-policy.md).

#### Throttle or kill

`MemoryHigh` throttles: once the unit's memory passes it, every cache-miss
compile the server holds slows down, keeps its tokens longer and can starve
queued builds, while the unit looks healthy. `MemoryMax` kills, and `OOMPolicy`
decides what else goes with the victim. The following was observed with sccache
0.14.0 and admitted compiles: rustc, through the buildlimits adapter and
supervisor, into a server capped at 512 MiB, with one compile that could not
fit the cap and one harmless compile in flight.

- With `OOMPolicy=stop`, systemd's usual default, the unit failed with
  `oom-kill` and restarted. In five runs out of five, both compiles fell back
  to compiling in the client's own control group and exited 0, printing
  `The server looks like it shut down unexpectedly, compiling locally instead`
  (the harmless one did not print it in one run). The oversized compile
  therefore ran again outside the server's bound. In two further runs with a
  larger one, it was still compiling there after more than three minutes, using
  gigabytes.
- With `OOMPolicy=continue`, the server kept its process in ten runs out of
  ten. In eight, only the oversized build failed (exit status 254). In the
  other two, the kernel killed the harmless compiler too, and both builds
  failed.

These are trial counts on one host, not rates.

The kernel chooses the victims among the processes in the unit, usually the
ones using the most memory, which need not include the one whose allocation
failed. It can be another compile, or the server itself. If the server is
killed, its unit stops and restarts; clients in flight should then fall back as
they did under `stop`, but that case was not observed. A ceiling with
`continue` therefore does not guarantee that only one build is lost.

#### How a change applies

The role reloads the user manager and restarts nothing. What the reload does to
a running server depends on the systemd version:

- systemd 258 and later write all the directives to the running unit at the
  reload.
- systemd 257, as shipped by Rocky Linux 10, applies `OOMPolicy` and reports
  the new `MemoryHigh`, `MemoryMax` and `MemorySwapMax`, but leaves the unit's
  control group unchanged until a restart.

So on every activating run that manages the bound, the role also compares the
control group with the unit's properties, using
`df12.buildlimits.user_unit_memory`. Where they differ, it writes the limits
with `systemctl --user set-property --runtime`, removes the drop-ins that
command creates under the runtime directory, and reloads; the kernel keeps the
limits. This also corrects a host where an earlier reload was not enough, and
it lifts the limits when the run withdraws them.

Before that write, the module records the values in
`df12-buildlimits/buildlimits-sccache.service.set-property.json` under the
owner's runtime directory, and removes the record once the drop-ins are gone.
If the run is killed in between, the next one finds the record, removes the
runtime drop-ins that hold exactly the recorded values, warns of how many, and
goes on. A runtime drop-in with any other value is left in place, and is
refused like any other. One case cannot be told apart: if the owner sets the
*same* value with `set-property` after the interrupted run, the file is
identical to the role's, and the next run removes it. Set the value again after
that run, or better, set it in an owner-managed persistent drop-in, such as
`~/.config/systemd/user/buildlimits-sccache.service.d/50-owner.conf`, which the
role never removes. A record that cannot be read or understood fails the run,
which names it.

The role manages the bound only while a variable is set or a drop-in of its own
exists. Otherwise it asks the manager nothing, reloads nothing and leaves the
unit's limits as they are, including an owner's limit that the kernel does not
hold yet.

A run that stops part way, whether it fails or is killed, is finished by the
next activating run. To withdraw the bound, the role first empties its drop-in,
leaving only its heading, then reloads, makes the kernel follow and only then
removes the file, so the file records the work until it is done. A run that
stops between writing a limit and reloading leaves the limit waiting for the
next reload, by whoever makes it. Before its own first reload of the owner's
user manager, the role checks that the running server fits a waiting
`MemoryMax`, and stops if it does not, naming the file. A reload made by
someone else before then cannot be prevented: systemd applies the waiting
limit, and on systemd 258 the kernel kills inside a server that does not fit it.

The role reads the user manager about the bound in two cases. An activating run
that manages the bound asks it. A run with `admission_activate: false` asks
only when the role's own drop-in exists, because such a run can still reload
the manager to retire the archive timer; it only reads, and an absent manager
is a warning, not a failure. Without a drop-in, it does not ask the manager
about the bound at all.

The requested values must be the ones in force. After the reload the role
compares each one with what the manager reports, and fails, naming the
property, both values and the unit's drop-ins, when another setting overrides
it, for example a later drop-in or `set-property --runtime MemoryMax=infinity`.
It does not remove the owner's setting, and it withdraws its own drop-in. A
runtime limit that somebody else set for a property the role does not set stays
in force; where the role would have to write over such a file, it fails instead
and names the file.

Because a new `MemoryMax` applies at once, the role refuses a limit at or below
the anonymous and shared memory the running server holds, and stops if that
memory cannot be read or the user manager does not answer. Kernel memory
charged to the unit, such as page tables and stacks, is not counted, so leave
room above what the server holds. If the bound cannot be applied, the role
withdraws it in the order above, takes the limits from the running server where
it can, and fails, so that no later reload applies them unchecked. An
activating run prints the settings in force and what the control group holds.

It also refuses a size that systemd would ignore: a zero `MemoryHigh` or
`MemoryMax`, or 8 EiB and above. A zero `MemorySwapMax` is allowed and forbids
swap. A finite `MemoryHigh` above a finite `MemoryMax` is refused, because the
kernel would reach the ceiling first and never throttle. With
`admission_activate: false` the role neither writes nor removes the drop-in,
and says so, because any later reload would apply the change to a server that
may have grown; the next activating run does it and reloads.

Check the applied bound with:

```bash
systemctl --user show buildlimits-sccache.service \
  --property=MemoryHigh,MemoryMax,MemorySwapMax,OOMPolicy
group=$(systemctl --user show -P ControlGroup buildlimits-sccache.service)
grep . "/sys/fs/cgroup$group"/memory.{high,max,swap.max}
```

The first command shows what the manager was told, and the second what the
kernel holds, rounded down to a page, with `max` for `infinity`.

No metric reports the server's OOM kills yet
([leynos/buildlimits#192](https://github.com/leynos/buildlimits/issues/192)),
so the journal is how an operator detects them:

```bash
journalctl --user -u buildlimits-sccache.service -g 'OOM killer|oom-kill'
```

Under either policy, each kill logs this line:

```plaintext
buildlimits-sccache.service: A process of this unit has been killed by the OOM killer.
```

Under `OOMPolicy=stop` the unit then fails and restarts, logging:

```plaintext
buildlimits-sccache.service: Failed with result 'oom-kill'.
```

These lines were observed on systemd 258. The control group also counts the
kills among its own processes, in `oom_kill`:

```bash
cat "/sys/fs/cgroup$(systemctl --user show -P ControlGroup \
  buildlimits-sccache.service)/memory.events.local"
```

A restart starts a new control group with the count at 0, so after a kill under
`stop` only the journal has the record. Under `continue` the count stays until
the server next restarts.

### Serialize mold links

While admission is enabled, `build_limits_serialize_mold_links`, `true` by
default, adds `MOLD_JOBS=1` to the owner's managed environment. Every admitted
link that keeps `MOLD_JOBS=1` then runs one at a time for that user; a later
such link waits for the active one, and each link keeps mold's own thread
count, one per core up to 32. Compile slots do not account for a link's
fan-out, so this bounds it. The setting reaches
`~/.config/environment.d/60-build-limits.conf`, `~/.bashrc.d/60-build-limits`,
Claude's `env.MOLD_JOBS` and Codex's `shell_environment_policy.set.MOLD_JOBS`.
It is per user: mold locks `$XDG_RUNTIME_DIR/mold-lock`, or a `/tmp` path
without that variable, so other users' links still run alongside. The admission
supervisor gives every admitted compiler with `MOLD_JOBS=1` the configured
`mold_lock_dir`, which defaults to the owner's runtime directory, so links from
agents with a cleaned environment share the same lock. It refuses to start, as
for any configuration fault, only when `mold-lock` there cannot be opened or
locked the way mold does, or is not a regular file; a lock held by a running
link is accepted. The supervisor only serializes links it admits; a link
launched outside admission with a different `XDG_RUNTIME_DIR` takes a different
lock and need not wait. See
[ADR 015](adrs/adr-0015-build-host-memory-policy.md) for the decision.

The playbook reloads the user manager when the `environment.d` file changes,
but running processes keep their environment. Restart the agents and their
launchers afterwards, including `lody-daemon.service` for Lody-launched agents.

To link in parallel for one command, run it with `env -u MOLD_JOBS`, or with
`MOLD_JOBS` set to any value other than `1`, which mold ignores; its links skip
the shared lock and can run alongside other admitted links. To stop serializing
altogether, set `build_limits_serialize_mold_links: false` and run `make site`;
the play retires the managed value while admission stays enabled. It removes
`MOLD_JOBS` from `~/.config/environment.d/60-build-limits.conf` and
`~/.bashrc.d/60-build-limits`, and restores a recorded earlier Claude or Codex
value, removing it only where none was recorded. Disabling admission does the
same with the rest of the managed environment. A project that also wants fewer
threads per link can opt in through its own Cargo configuration, for example
`rustflags = ["-C", "link-arg=-Wl,--thread-count=8"]`.

Delete any hand-made `MOLD_JOBS` setting before the first managed run. A
separate drop-in such as `~/.config/environment.d/61-mold-jobs.conf` would keep
the variable set after the toggle is switched off, and a hand-added Claude or
Codex entry would be recorded as the earlier value and restored on give-back.
The
[0.2.0 build-host memory policy migration note](migration-0.2.0-build-host-memory-policy.md)
covers the clean-up, the `mold_lock_dir` requirements and the full rollback
procedure.

### Status

```bash
build-limits-status
journalctl --user --unit buildlimits-supervisor.service
systemctl show guildmaster.service --property ActiveState,ExecMainStatus
```

`build-limits-status` shows the capacity, the held tokens, waiting requests and
running compiler groups, and exits non-zero if the supervisor is unhealthy.
Guildmaster reports none of these, so the status comes from the supervisor. Its
plain-text output explains unhealthy state, drain faults and required recovery
actions. The `--json` document also includes descriptor limits, the
open-descriptor sample, request retention, high-water and budget. These are
point-in-time diagnostics; `build-limits-metrics` summarizes the bounded
journal observations available for its selected window.

If startup cannot account for an earlier sccache service, it exits with status
2 before opening the status socket. `RestartPreventExitStatus=2` makes that
refusal sticky rather than retrying automatically. `build-limits-status` cannot
connect yet; inspect the unit status and user journal for the operator action:

```bash
systemctl --user status buildlimits-supervisor.service
journalctl --user --unit buildlimits-supervisor.service
```

Restore manager-query connectivity if needed, coordinate a quiet cache stop,
verify the stopped service and empty cgroup, leave sccache stopped, then
explicitly restart the supervisor. Do not interrupt unrelated builds.

It also samples the supervisor's open descriptors and effective soft and hard
open-file limits on every query. `build-limits-status --json` exposes fixed
numeric fields under `descriptors`: `open`, `soft_limit`, `hard_limit`, and
`sampling_errno`. These process gauges have no request, group or path labels.
An enumeration failure reports `open: null` and its numeric errno rather than
zero; the text summary says `unavailable`. Limits of `-1` mean unlimited.
Sampling excludes the enumeration descriptor itself, but includes live status
connections. These observations help track headroom; they do not prove leak
freedom or bound queued descriptor retention.

### Recover a retained managed cache

An interrupted cached build can leave accepted work inside the managed sccache
server after its compiler scope has emptied. The pinned package attributes the
server's visible compiler roots to the cached groups that can still own them.
Attribution returns a token once the visible work is within what those groups
can own, so many orphans clear without an operator. A token stays held while
the server shows work that no cached group can own, or while that work cannot
be counted. Held tokens then never fall, the queue grows, and a subsequent
provisioning run stalls behind the same acceptance. Attribution restores
capacity but is not proof that no accepted request remains. The restart
barrier, the start-up accounting and the recovery transaction still demand a
verified stopped-and-empty cache, so the stop-and-verify recovery below applies
when attribution cannot release the token. `build-limits-status` reports it:

```text
capacity 2, held 2, UNHEALTHY, caching through sccache
drain fault kind: live_work
drain check failed; tokens retained: retained detached work: live sccache
service may retain detached requests; visible compiler roots=0; operator
accounting required
required recovery action: Run build-limits-recover to stop the managed sccache
service under the admission barrier, verify it is stopped and empty, and
release the retained tokens; tokens remain held until that verification
succeeds.
waiting 9.0s: cargo check in /home/owner/project
g1 server-drain (cached): cargo check in /home/owner/project, 42.0s
```

Each prefix is one rendered line; the fault and guidance lines are wrapped here
to fit the page. The guidance line describes the recovery transaction;
attribution can return the tokens earlier, without proving the cache empty. The
guidance line appears after eight consecutive failed drain checks, which is
when the supervisor decides the fault needs an operator rather than another
retry.

Elapsed time, idle CPU and a missing compiler process are never proof of
completion: the server may hold work that has not yet spawned a compiler. Only
the supervisor's own accounting releases a token. Attribution releases it
against the live server's visible work and proves nothing about an empty cache;
a recovery transaction releases it only after a verified stopped-and-empty
service. `build-limits-recover` performs that accounting as a transaction whose
calls are bounded and whose retries are delayed, not as a deadline. It writes
the restart barrier (`$XDG_RUNTIME_DIR/buildlimits/cache-recovery`), which the
managed cache unit's `ConditionPathExists=!` honours, so the cache cannot come
back before its work is accounted. It then stops the cache, waits until no
token still depends on the server's accounting, removes the barrier, and starts
the cache again.

Prerequisites: the supervisor must be running and reachable in `sccache` cache
mode, no compiler group may be running, and the systemd user manager transport
must be healthy. The command refuses to start under a running compiler, because
stopping the cache would interrupt it, and it refuses while the manager
transport is faulted, because a service whose state cannot be read must not be
stopped. A supervisor configured for `direct` cache mode manages no cache at
all, so it answers the request with `no-cache-recovery` instead of stopping and
starting a service it does not own; `build-limits-recover` reports that refusal
on standard error and exits 2.

```bash
build-limits-recover --wait --wait-timeout 300
```

Expected probe timing: `--wait` polls the status document every 2 s for up to
`--wait-timeout` seconds (300 s by default), and returns as soon as the
transaction reaches the idle phase. The supervisor advances the transaction one
step per tick. A step that fails is retried after 30 s, then 60 s, and so on in
30 s increments, capped at 120 s apart, and the eighth consecutive failure logs
the guidance for the phase it is stuck in. A cache that accepts its stop is
normally accounted for within the first couple of polls, because the drain
probe itself is what releases the tokens.

None of those numbers is a transaction deadline. A stop the manager keeps
refusing is retried for as long as the fault persists, and the accounting phase
waits for as long as the drain probe needs; after a transaction, only the drain
probe's verified stopped-and-empty state releases a token. What does end is the
restart: after eight consecutive failed attempts, the transaction goes idle
while the tokens stay released and reports the last fault, so `--wait` exits 1
rather than waiting further. Whether it leaves the restart barrier behind
depends on which step failed: a barrier that could not be removed is still in
place and keeps the cache down until the runtime directory is restored, while a
barrier that was removed and a start that was then refused leaves no barrier at
all. Either way the fault is reported and the exit status is 1. A `--wait` that
times out reports the phase it reached and exits 1; it never reports a recovery
nobody observed.

Exit status is fixed for scripting: `0` the transaction finished and no live
cache work retains a token, `1` the transaction is still running, was blocked,
or ended with a fault, and `2` the supervisor could not be asked, so the
transaction's state is unknown. The third case covers a supervisor that cannot
be reached to open the transaction *and* one that becomes unreachable while
`--wait` is polling it: an unobserved outcome is never reported as a completed
recovery, because the tokens may still be held.

Verify the outcome from the supervisor, not from elapsed time:

```bash
build-limits-status --json | jq '{held, drain_fault, drain_fault_kind, caching}'
```

Success is `drain_fault: null` and `drain_fault_kind: null`: the accounting
completed and no token is still retained. The tokens are back when `held` falls
to zero; after a transaction a token returns only once the drain probe verified
the stopped-and-empty snapshot. If `drain_fault_kind` is still `live_work`, the
service did not reach that snapshot and the tokens remain held. A waiting
request can take a released token as soon as accounting returns it, so `held`
may settle above zero by the time it is read; that is the queue moving again,
not a retained drain. `caching` is the scheduler's observed cache state rather
than a verdict on the restart: `true` shows the cache is back and composing,
while `false` only says the last reachability probe found no server. An
accepted start job can stay unreachable until a later probe, so read the
recovery fault or the unit's status before calling a start refused. Either way
a cache that stays down costs cache hits but not correctness.

Read the fault kind before choosing an action, because stopping or restarting
the cache is the right answer to only one of them:

| `drain_fault_kind`  | Meaning                                                     | Action                                                                                                |
| ------------------- | ----------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `live_work`         | A live cache may retain detached work                       | Run `build-limits-recover`; it stops the cache and proves it empty before releasing tokens.           |
| `stopped_populated` | The cache is stopped but its control group still holds work | Inspect the surviving processes and wait for them to exit; tokens stay held until the group is empty. |
| `manager`           | The cache's state could not be read at all                  | Restore the systemd user-manager transport and re-read the state. Do not stop or restart the cache.   |

Restart ordering matters in both directions. The barrier must exist before the
cache is stopped, and it must outlive the stop until accounting succeeds, so a
`systemctl --user restart buildlimits-sccache.service` issued in the middle of
a recovery cannot let the cache run with its work unaccounted: the unit's
condition skips the start while the barrier is present. After accounting the
command clears the barrier and starts the cache itself. If that start is
refused, admission has already released the tokens and compiles directly until
the cache returns; start it when convenient, and do not treat the refusal as an
unaccounted cache. Stopping sccache by hand does not release a token, and
neither does restarting the supervisor: only the supervisor's accounting does,
by attribution or through a recovery transaction.

A barrier that cannot be removed is a different fault, and a louder one. The
start would be accepted and then skipped by the unit's own condition, so
nothing is queued and the retry keeps the transaction in its restart phase
until the bounded attempt limit is reached. Accounting has already released the
tokens by then, so the host keeps compiling directly; the operator's task is to
restore the runtime directory the barrier lives in and re-run
`build-limits-recover`, not to start the cache by hand.

A supervisor that dies mid-transaction leaves the barrier behind. Its next
start attempts the same accounting; if that succeeds, it clears the barrier and
starts the cache, and if it fails, the barrier stays and the supervisor refuses
to open the pool, so no cache can run with unaccounted work. Should the barrier
survive an otherwise successful accounting — an unwritable runtime directory is
the usual reason — the start is abandoned and the reason is written to the
journal, because a start issued behind the barrier reaches a unit that will
skip it.

For the upgrade path, the `cache_recovery` and `recovery_marker` keys, and the
barrier the managed unit now honours, see the
[0.2.0 cache recovery migration note]( migration-0.2.0-build-limits-cache-recovery.md).

### Metrics

`build-limits-metrics` reads bounded journal history. Its default window is one
hour (`--since 1h`), and its default query cap is 10,000 records. The hard cap
is 100,000; a result that reaches the selected cap is marked truncated. For
example:

```bash
build-limits-metrics --since 1h --max-records 10000 --source all
build-limits-metrics --since 1d --source supervisor --json
journalctl --user BUILD_LIMITS_SCHEMA=1 -o json
```

Each query has a 30-second deadline and a combined output limit of 64 MiB.
Exceeding either limit reports a query failure rather than a partial report.

Choose `--source all`, `--source supervisor` or `--source adapter`. The command
prints a text summary by default and emits JSON with `--json`. Reports include
terminal request counts per minute, outcome and reason counts, nearest-rank
p50, p90, p99 and maximum wait and runtime, queue-depth sample mean and
maximum, maximum held tokens, cache-path counts and the direct-fallback ratio
among cacheable sccache admissions. They also summarize reachability and health
transitions, pool failures, supervisor starts, adapter outcomes and connection
attempts, and the first and last record times. A `links` section counts
admitted groups by serialized-link mode (`serialized` or `unserialized`) and
refused start-up lock probes by fault category; neither carries a path. An
empty readable window returns success with a warning; an unreadable journal
returns failure.

When the selected window contains pressure records or fields, the report adds
an optional `pressure` section. It shows the latest observed descriptor
retention and budget, lifetime descriptor and queue high-water values, listener
pause observations, drain progress and adapter busy retries. Retained
descriptors count request-owned sockets and received rights, not every open
process descriptor. The latest descriptor snapshot is taken at a metric event
boundary, not by a live scan. A `request_finished` record precedes request
cleanup and can still include that request's descriptors. A present zero budget
with `budget_known: false` is the effective fail-closed capacity; an absent
budget is unavailable (`null`). The high-water values are producer-lifetime
maxima; a window reports only the largest such value it observed, not a
window-specific maximum.

Pause durations are in seconds. `paused` records the initial zero elapsed time,
`resume_failed` records partial elapsed time, and `resumed` records the
completed duration. Only resumed observations contribute to completed-duration
statistics; failed-resume elapsed time is reported separately. Drain event
counts cover the selected window, while drain attempts, failures and recoveries
are cumulative per-operation snapshots; the report shows the largest observed
counter value instead of summing snapshots. Adapter busy retries are
self-reported and count fresh admission requests after a busy refusal,
separately from connection attempts. Trust, raw-record caps and journal-history
caveats remain unchanged.

The raw `journalctl` query includes records without applying the command's
trust filtering. Supervisor records are trusted only when journald supplies
`_SYSTEMD_USER_UNIT=buildlimits-supervisor.service`. Adapter records are
self-reported. Journal rate limits and retention can lose history. Adapter
records can be missing when an adapter runs outside the user manager and
journald does not keep a separate journal for each user.

For installation and upgrade guidance, see the
[0.2.0 build-limits metrics migration note](migration-0.2.0-build-limits-metrics.md).

#### Journal output

The supervisor no longer writes a journal line for each routine admission or
clean finish. The metric records already hold the wait, runtime, outcome and
cache path. Failed, signalled and unstartable compiles are still written.

To restore the routine lines, set `BUILD_LIMITS_ROUTINE_LINES=1` in a drop-in
for `buildlimits-supervisor.service`. A running supervisor keeps its old
environment, so run `systemctl --user daemon-reload` and then restart
`buildlimits-supervisor.service` at a quiet point, as for
[a capacity change](#change-the-capacity-or-disable). The lines then return at
debug priority.

Supervisor-wide counts are in a periodic `gauges` record. It carries the queue
depth, the token counts, the capacity and the descriptor budget. The supervisor
writes it at most every 30 seconds, sooner when a count moves by four or more,
and once just before it stops. The supervisor no longer writes `request_queued`.

For the design rationale, see the
[ADR 013 addendum](adrs/adr-0013-compile-admission-metrics.md#addendum-gauge-snapshots-replace-routine-journal-lines-2026-12-02).

### Change the capacity or disable

Change `build_limits_slots` and run `make site` only at a quiet point. Use
`build-limits-status` to confirm there are no held tokens, waiting requests or
running compiler groups, and keep builds quiescent throughout maintenance. The
host role stops active managed services in this order: sccache, then the
supervisor. Guildmaster replaces the pool only after no process holds the old
device. The role then starts previously active services in reverse order: the
supervisor first, followed by sccache. The supervisor's `Type=notify` readiness
transaction orders the cache start after `READY=1` and startup accounting; a
later explicit sccache start is idempotent. The explicit restore loop skips
initially inactive units, and the cache remains stopped in direct mode.
Restart-required admission-setting handlers separately refuse changes while
either service is active or unverified. A package upgrade follows the same
coordinated stop and restore order.

To disable, set `dev_env_build_limits_enabled: false` and run `make site`. The
play puts back the wrapper values it recorded and removes its environment
files. It leaves alone any value changed since the takeover. The supervisor
keeps running, so compilers that still have the old environment are not
stranded.

## Molecule Role Testing

`make test-podman` is the authoritative gate for the Rocky 10 Molecule role
scenarios, and `make molecule` is the aggregate entry point it wraps. Both
schedule the inventory declared by `MOLECULE_SCENARIO_TARGETS` in the
`Makefile` through `scripts/molecule_scenario_runner.py`, which admits at most
`MOLECULE_JOBS` scenarios at a time.

Both targets run Molecule and `ansible-galaxy` from the committed lock in
`tools/molecule` under `uv`, so Molecule itself needs no separate install. A
contributor still needs `uv`, one working OCI runtime, `rsync`, and a host
`python3`, which runs the toolchain report. The scenario scheduler and the two
profiling reports do not use the host `python3`: they run under
`uv run --no-project --python $(PYTHON_VERSION)`, Python 3.12 by default, which
uv provides if the host lacks it. Set `PYTHON_VERSION` to select another.
Setting `MOLECULE` or `ANSIBLE_GALAXY` substitutes a different command. The
Makefile auto-detects the runtime, preferring Podman and falling back to Docker.

Before Galaxy installation or container work, both entry points run a
compatibility smoke with the pytest and pytest-bdd pair locked in
`tools/molecule-bdd`, currently pytest 9.1.1 and pytest-bdd 9.0.0. If it fails,
the Molecule run stops before any scenarios start. To run the smoke on its own:

```bash
make test-bdd-compatibility
```

Trying a different pair means changing that project's lock rather than passing
versions to `make`. See the [developers' guide](developers-guide.md) for the
version-update procedure.

### Locked toolchain

Hosts and scripts that ran Molecule from a host install, or that pass the
retired `MOLECULE_PLUGINS_EXTRA`, should follow the
[locked toolchain migration note](migration-issue-286-locked-molecule-toolchain.md).

Two committed uv projects supply every tool these targets run:

- `tools/molecule` holds ansible-core 2.20.5, Molecule and the driver plugins.
  It serves the scenario runner and `ansible-galaxy`.
- `tools/molecule-bdd` holds ansible-core 2.18.6 and the pytest and pytest-bdd
  test set. It serves the BDD acceptance suite, `make test`, `make typecheck`
  and `make test-bdd-compatibility`.

Every entry point runs `uv run --locked --project <path>`. A manifest that has
drifted from its `uv.lock` therefore makes the run fail, with uv reporting that
the lockfile needs to be updated, instead of silently resolving new versions.
Fix a stale lock by following the update procedure in
[The Molecule toolchain](developers-guide.md#the-molecule-toolchain).
`make molecule-toolchain` materializes both projects and prints a fingerprint
summary of what was resolved.

These variables adjust the runners:

- `MOLECULE_DRIVER` selects `podman` or `docker`. The matching plugin extra is
  chosen automatically through `MOLECULE_TOOLCHAIN_EXTRA`; the two extras are
  mutually exclusive.
- `MOLECULE` and `ANSIBLE_GALAXY` default to the locked runners. Set either to
  use another command instead.

`make` refuses an unsupported driver, a `MOLECULE_TOOLCHAIN_EXTRA` that
disagrees with the driver, and the retired `MOLECULE_PLUGINS_EXTRA` while it
parses the Makefile, so the error appears even under `make -n`.

### Task profiling

Anyone who reads retained logs, or who adds a scenario, should follow the
[task profiling migration note](migration-issue-287-molecule-task-profiling.md).

Every scenario enables the `ansible.posix.profile_tasks` callback, so each
retained scenario log carries a duration line per task and a `TASKS RECAP`
table per play. Two targets turn the logs of a finished gate into a report:

- `make molecule-profile` prints the profiling summary: the run duration, each
  scenario's outcome and process time, and the slowest tasks. It also writes
  `profile.json` beside the logs.
- `make molecule-fingerprint` writes `environment-fingerprint.json` beside the
  logs: the executed tool and collection versions, runner shape, worker bound,
  scenario inventory and images that decide whether two runs compare.

Both read the log directory of the run they describe, so give them the same
`MOLECULE_INSTANCE_SUFFIX` as the gate. `MOLECULE_LOG_DIRECTORY` defaults to a
directory named after that suffix, and the Makefile's own default suffix
includes its process ID, so a later invocation without an explicit suffix reads
a directory no gate wrote:

```bash
export MOLECULE_INSTANCE_SUFFIX=local-profile-1
make test-podman
make molecule-profile molecule-fingerprint
```

That export-once form is the supported pattern: one value names the gate's logs
and the reports that read them. An explicit suffix may contain only letters,
digits, `.`, `_` and `-`, and may not be `.` or `..`; Make refuses any other
value before a recipe runs, with an error that names the variable. An empty
value is accepted. That check constrains characters, not length, so keep the
value short for a different reason: it names the log directory and each
worker's container, and a name longer than the filesystem allows cannot be
created. The worker suffixes the scheduler derives are capped at 40 characters;
a longer identity is truncated with an eight-hex-digit digest of the whole
value appended, which makes two distinct identities unlikely to collide, not
certain never to. The
[run-identity migration note](migration-issue-362-molecule-run-identity.md)
lists the refused forms and what to do instead.

Neither target changes the gate's result: each exits zero whatever it can read.
`make molecule-profile` names any file that exists but cannot be read, under
"Evidence that could not be read" in its summary and as a `warning:` line on
standard error. In CI, the Molecule workflow runs both after the gate, appends
the summary to the run page, and uploads the two JSON files with the logs.

Read the figures with three limits in mind:

- Scenarios run concurrently, up to `MOLECULE_JOBS` at once. The summary's
  "scheduled scenario work" is the sum of overlapping scenario times, not
  wall-clock or billed time; only the run duration says how long the gate took.
- A run that failed or was interrupted part-way still reports the tasks that
  finished, marks the scenario as truncated, and shows unmeasured figures as
  unavailable rather than zero.
- Each recap table lists at most 20 tasks per play, so the summary flags long
  plays as truncated; the per-task lines in the log are complete.

`make test-molecule-profiling` proves that the callback really produces timings
by running a disposable scenario against the localhost. It needs `uv` and the
`ansible.posix` collection but no container runtime. The
[developers’ guide](developers-guide.md#profiling-molecule-scenarios) explains
how to compare two runs and how large the run-to-run spread is.

### Dependencies

Collection dependencies are installed once, serially, before any scenario
starts. Both entry points handle this: `make molecule` depends on
`molecule-dependencies`, and `make test-podman` reaches it through that
dependency. Run the preflight directly only to populate
`~/.ansible/collections` without scheduling a scenario:

```bash
make molecule-dependencies
```

Installing serially is what keeps concurrent workers from racing to populate
`~/.ansible/collections` on a fresh host: by the time the scheduler admits its
first scenario, every worker finds the pinned versions already present and
writes nothing to the shared path.

### Worker count

`MOLECULE_JOBS` defaults to `max(2, min(10, nproc // 3))` — at least two
workers, one worker per complete group of three CPUs the host reports (integer
division), and never more than ten. A 24-CPU host therefore uses eight workers;
a 32-CPU host uses ten, and a four-CPU runner uses two. Override it per
invocation:

```bash
MOLECULE_JOBS=1 make test-podman   # serial, for diagnosis or a small runner
MOLECULE_JOBS=3 make test-podman   # explicit bound
```

The bounds are deliberate. Scenarios are I/O-heavy — image pulls, DNF
transactions, and container creation — so two workers keep a run overlapping
the waits even on a small host, while the cap of ten bounds load and memory on
a large one. CI sets its own default of four workers; the workflow dispatch
input can override that value for a sizing run.

`MOLECULE_JOBS` is the only supported concurrency control. A single private
`molecule-scenario-*` target is safe to run on its own when one scenario is
deliberately run during development, because it inherits the same instance
suffix and destroy target the scheduler uses. Do not run several of them at
once, do not add `make -j`, and do not overlap this gate with another
repository gate: the scheduler is what applies the ordering, cleanup, and
reporting guarantees below.

### Retained logs and progress

Each scenario writes its own log beneath `MOLECULE_LOG_DIRECTORY`, which
defaults to `/tmp/molecule-logs/<MOLECULE_INSTANCE_SUFFIX>/`. The suffix is
generated per invocation from the user, the branch, and the process id, so two
runs on one host do not collide. Point the directory at durable storage when
the evidence must outlive the run:

```bash
MOLECULE_LOG_DIRECTORY=/var/tmp/molecule-logs make test-podman
```

The scheduler also gives each scenario a private `MOLECULE_EPHEMERAL_DIRECTORY`
beneath `~/.ansible/tmp/dev-env-rocky-molecule-state/<scenario-suffix>`, so
generated inventories do not collide between linked worktrees. That variable
belongs to the scheduler: `make molecule` and `make test-podman` refuse a
command-line assignment, typed at the prompt or inherited through `MAKEFLAGS`,
at parse time and before any worker starts. Leave it unset. A scenario's test
and cleanup commands use the same directory, while separate runs receive
different suffixes.

The Makefile's uv-managed commands use `.uv-cache` and `.uv-tools` beneath the
repository root. Their absolute `UV_CACHE_DIR` and `UV_TOOL_DIR` values remain
anchored there when a scenario changes directories. Wrappers that run uv
directly should also resolve the repository root before setting these
variables; the recipes no longer use scenario-local relative storage paths.

Progress output is deliberately sparse: one `START` line and one terminal line
per scenario, followed by a summary in a stable order, so a parallel run stays
readable. A failing run appends the last 20 lines of the first failing
scenario's log, which is usually enough to name the cause without opening the
file.

Each lifecycle point also writes one bounded JSON diagnostic line to `stderr`.
Every line of a run carries the same `trace` identity, so records from
interleaved runs can be told apart, and a cleanup record names the scenario it
tears down as its `parent`. These lines never carry a log path, a command
argument, or log text, so they can be collected without exposing host detail.

### Failure and interruption

The first failing scenario stops new scenarios from being admitted; scenarios
already running are allowed to finish their normal Molecule lifecycle, because
that is the strongest cleanup guarantee available. `Ctrl-C` (`SIGINT`) or
`SIGTERM` is forwarded to every active process group, and a second signal
escalates to `SIGKILL`.

After a failed or interrupted scenario, the scheduler invokes that scenario's
exact private destroy target with the same instance suffix, and waits for it
before returning. Cleanup is bounded at ten minutes per scenario: a destroy
target that overruns that budget is killed and reported as a cleanup failure
rather than blocking the run. The run then exits with the first scenario
failure, or with `128 + signal` after an interruption.

### Fixture readiness and failure evidence

The `system` Rocky 10 scenario checks hostname service readiness through the
system bus before applying the real system role. It runs transient and static
`hostnamectl` status queries, each with a 10-second timeout and 2-second kill
grace. Four retries after the first attempt, with 2-second delays, give five
attempts per query. The role variables `molecule_support_hostname_timeout`,
`molecule_support_hostname_kill_after`, `molecule_support_hostname_retries`, and
`molecule_support_hostname_delay` control these bounds. On success, the verify
play checks that both trimmed hostname values equal `inventory_hostname`.

If readiness or the real system role fails, seven read-only system-bus
diagnostics are shown in Ansible task output; they are not written to the
admission JSON file described below. Each has a 3-second timeout, a 1-second
kill grace, and a 4,096-byte output cap applied before Ansible captures it.
These limits can be changed with
`molecule_support_system_bus_diagnostic_timeout`,
`molecule_support_system_bus_diagnostic_kill_after`, and
`molecule_support_system_bus_diagnostic_bytes`. The original system fixture
failure remains the final failure.

The admission Rocky 10 scenario has a separate rescue for the `linger` and
`cached-launch` failure stages. It captures 11 read-only diagnostics, including
commands run as both root and `builder`, then exports their results with the
original failure to
`$HOME/.cache/dev-env-rocky-molecule-diagnostics/<suffix>-<stage>.json` on the
controller. The directory is mode `0700` and each JSON file is mode `0600`.
Defaults are a 3-second command timeout, a 1-second kill grace, and an output
cap of 8,192 bytes. The caller can override these using
`admission_fixture_diagnostic_directory`, `admission_fixture_diagnostic_suffix`,
`admission_fixture_diagnostic_timeout`,
`admission_fixture_diagnostic_kill_after`, and
`admission_fixture_diagnostic_bytes`.

The diagnostic record requires a nonempty identity unique to that run. It
defaults to `MOLECULE_INSTANCE_SUFFIX`; a caller may instead set
`admission_fixture_diagnostic_suffix` to another unique identity. An explicit
empty override is rejected even when the environment variable is set. Make and
CI already provide unique instance suffixes. A direct Molecule invocation must
still follow the normal unique platform-suffix policy; the diagnostic override
only selects the report identity. The guard runs before the controller
directory or JSON file is created. If it fails, the guard error is reported as
secondary export evidence and the saved original fixture failure is still
raised. These diagnostics do not change production service policy or require
changes to the existing Make invocation.

### Migration note

Earlier releases ran every scenario in sequence, one after another. The
scheduler now runs up to `MOLECULE_JOBS` of them at a time, and the private
`molecule-scenario-*` targets are its internal interface rather than a
supported entry point. A wrapper that invoked those targets itself, or that
relied on scenarios finishing in inventory order, must call `make molecule` or
`make test-podman` instead and read the per-scenario logs for ordering. Set
`MOLECULE_JOBS=1` to restore the earlier sequential behaviour exactly.

See [migration-1.2.5-bounded-molecule-scheduling.md][migration-note] for the
full list of operator-visible changes.

[migration-note]: migration-1.2.5-bounded-molecule-scheduling.md
