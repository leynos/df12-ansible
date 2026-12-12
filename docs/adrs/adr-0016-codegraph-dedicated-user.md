# ADR 016: Run the CodeGraph engine as a dedicated user

## Status

Accepted on 2026-10-26. This supersedes the dedicated-user rejection in
[ADR 008](adr-0008-codegraph-resident-daemon.md) and retires the user-scoped
`codegraph-daemon.service` that ADR 008 introduced.

Amended by ADR-0017 (2026-11-14):
[private catalogue decision](adr-0017-codegraph-private-lody-catalogue.md).

## Context

Linux accounts inotify watches and instances per user identifier (UID). No
per-process, per-cgroup or per-systemd-unit limit exists, so every engine
process an owner starts draws on the same quota as that owner's shells,
editors, containers and agent sessions. ADR 008 recorded an engine holding
293,425 watches, about 29% of the host's `fs.inotify.max_user_watches`, and 120
of 128 `fs.inotify.max_user_instances`. When an owner reaches the watch limit,
every process under that UID loses inotify, including the tooling that agents
depend on to notice file changes. The instances allowance is now persisted by
the host role, but the watches quota is deliberately left at the host default,
so the exposure remains.

The CodeGraph engine is the largest inotify consumer on the host and its work
is advisory: when it stops seeing file changes its index goes stale. The rest
of the owner's session is not advisory. Separating the engine's UID therefore
turns the worst case from "the host's agent stack stalls" into "CodeGraph stops
noticing changes".

Three constraints shape the change.

- The engine must read the Lody data directory, which holds the bare
  repositories and linked worktrees that agents are told to work in. Results
  returned to an agent must name the same paths the agent uses, so the data
  directory cannot move to a second path visible only to the engine.
- The engine must not be able to write that data. It indexes repositories; Git
  and the agent own every write.
- The owner and the engine need a shared rendezvous for a Unix socket without
  making it world-accessible.

## Decision

Run the resident engine as a dedicated system user `codegraph` whose primary
group is `codegraph` and whose home is `/var/lib/codegraph` with mode `0700`
and shell `/sbin/nologin`. The engine's watches are then charged to
`codegraph`, and exhausting that UID's `fs.inotify.max_user_watches` leaves the
owner's user manager, scopes and sessions responsive.

Introduce a system group `lody` as the shared rendezvous. Add it to the owner's
supplementary groups through `user_supplementary_groups`, and give the engine
`Group=lody` with `UMask=0007`. The group carries two independent grants: read
access to the Lody data directory, and access to the engine socket. Neither
grant requires a world-accessible path.

Keep the data directory at `~/.lody` for the owner by bind-mounting a shared
storage root onto it. Provision the storage root (for example `/srv/lody`) owned
`owner:lody` with mode `2750` and the access and default ACL `g:lody:rX`, then
write an `/etc/fstab` bind entry from that root to `{{ owner_home }}/.lody` with
`x-systemd.requires-mounts-for=` the storage root's parent. The alternative,
`LODY_DATA_DIR`, is a supported upstream setting and remains usable for an
unmanaged deployment, but it would change the path every agent, worktree and
MCP configuration names, and it would not give the engine read access on its
own. Grant nothing on the owner's home directory. The engine reaches the tree
through its own mount namespace instead, where the unit binds the storage root
read-only onto `{{ owner_home }}/.lody`. A traverse-only ACL on the home would
not be private: the home's `0700` mode is what hides the world-readable files
beneath it, so granting search would let the engine's UID open `~/.gitconfig`,
`~/.config/*` and any permissively-moded history or credential file by name.
The bind keeps the path every agent already uses while leaving the host home
`0700`.

Index Lody worktrees only. Require every resolved workspace root to sit beneath
`<owner_home>/.lody/repos/`, because that is the tree the role provisions with
group read, and because the managed launcher already refuses anything that is
not a checked-out Git worktree. Indexing the owner's project tree is out of
scope: it would hand the engine read access to unrelated private material for
no inotify benefit.

Write the engine unit as `/etc/systemd/system/codegraph-engine.service` with
`RuntimeDirectory=codegraph` and `RuntimeDirectoryMode=0750`, so the socket
lives at `/run/codegraph/cg-engine.sock` in a directory owned `codegraph:lody`.
Install the executable in `/opt/codegraph/bin` as `root:root` mode `0755`, and
render an `.engine-version` marker beside it from the pinned version so the
managed launcher can verify the version at the installed path. Stage the engine
because the owner's Bun tree is unreadable to another UID and because a stable
root-owned path gives the role one place to verify a version and a SHA-256. The
SHA-256 of each architecture's binary is pinned from the upstream release's
published checksum, which also proves the version.

The owner's package is writable by every process running as the owner, at any
moment, so nothing read from it is trusted between two tasks. The role refuses
a package binary that is not a regular file, so a planted symlink is never read
as root; copies the binary into a root-only staging directory
(`/opt/codegraph/staging`, mode `0700`) and verifies the checksum there; and
installs only that verified copy, which no other user can change. The marker is
rendered, never copied. A copy that fails verification is removed from staging,
and the installed engine is left alone. The probes that execute the installed
binary run as `codegraph`, never as root. Root never writes inside either home.
It reads inside the owner's home only to copy the package binary into root-only
staging, and it keeps only a copy that matches the pinned checksum: a final
path component that is a link is refused, and a copy that is skipped leaves the
staged path absent, so the checksum gate fails the run. The engine's state
directory is created as `codegraph`, and the embedding cache is seeded by a
`tar` pipe that reads with the owner's privileges and unpacks with the
engine's, so a symlink planted on either side reaches nothing its own UID could
not already reach.

Confine the engine with `NoNewPrivileges=yes`, `ProtectSystem=strict`,
`ProtectHome=tmpfs`,
`BindReadOnlyPaths={{ agent_tools_lody_shared_storage_root }}:{{ owner_home }}/.lody`,
`ReadWritePaths=/var/lib/codegraph` and `PrivateTmp=yes`. The tmpfs hides
every home directory from the engine and the bind puts back only the Lody tree,
at the path the agents use. Without shared storage there is no tree to bind, so
the unit falls back to `ProtectHome=read-only`. The engine's own state lives
under `/var/lib/codegraph`, outside the hidden tree. A root-owned
`/etc/codegraph/gitconfig`, passed to the engine through `GIT_CONFIG_GLOBAL`,
carries `safe.directory = {{ owner_home }}/.lody/repos/*` so it can read
repositories owned by the owner; it sits outside the engine's writable home so
the engine cannot redirect the root write that renders it.

Bound the engine's memory with `MemoryHigh` (default `8G`) and `MemoryMax`
(default `12G`) in a
`/etc/systemd/system/codegraph-engine.service.d/resources.conf` drop-in. An
empty value omits its directive. These defaults are a chosen bound, not a
measured one. The engine's resident set is anonymous memory, so `MemoryMax`
reclaims nothing and kills the engine when the working set crosses it; a
ceiling below the index's working set is an out-of-memory kill rather than a
throttle. The
[migration guide](../migration-issue-331-codegraph-dedicated-user.md#measure-the-existing-engines-memory-first)
tells the operator to measure the engine being retired first and to raise both
values, or to omit `MemoryMax`, when that figure is larger. Bound restart
thrash with a fixed `StartLimitIntervalSec=` and `StartLimitBurst=`, so an
engine that exits at its own watch limit cannot spin forever. Whether the
engine degrades or exits at the limit is not verified; the start limit makes
either outcome bounded.

Verify socket connections against the engine UID rather than the caller's. The
managed launcher resolves `codegraph` through `pwd.getpwnam`, requires that UID
to own both `/run/codegraph` and `cg-engine.sock`, requires the directory's
group to be `lody`, and compares `SO_PEERCRED` with the engine UID. A caller
who is not in `lody` receives `EACCES`; the launcher confirms the session is
really outside the group, then reports the missing group membership and the
need for a new login session rather than retrying. `EACCES` alone cannot
identify the cause, because SELinux reports a denied `search` or `connectto`
with the same errno, so a session that already holds the group keeps the
generic diagnostic instead of advice a new session cannot satisfy.

Refuse a workspace the engine could not read. Before connecting, the launcher
requires the workspace root to carry the shared group with group read and
search, and requires the shared group and group search on every directory
between the storage root and that root. Without the prefix check, a restrictive
`repos/<project>` directory with a tightened ACL mask would pass on the root
alone and the engine would index an empty tree; a directory that kept a foreign
group with mode `0750` would pass a group-search test alone, because its group
bits belong to that other group and the engine's group falls through to the
empty "other" bits. Both checks read `stat`'s group bits, which report the ACL
mask when one is set.

Retire the user-scoped unit. When the old `codegraph-daemon.service` exists
under `~/.config/systemd/user`, stop and disable it, remove the unit and its
drop-in directory, and reload the user manager. The retirement entry point is
imported after the storage one, but the retired engine indexes Lody worktrees
and so holds a working directory and open descriptors under `~/.lody`. The
migration therefore stops that unit itself, beside `lody-daemon.service` and
through the same owner environment, before it scans the tree for live writers;
otherwise the scan would refuse and name a PID that the role cannot yet end
through any listed procedure. Only the stop happens early: the unit file is
removed by the retirement entry point as before. Detect any surviving owner
process that runs the engine with `--serve` and fail with the process
identifiers, pointing at the per-PID inspection procedure in the migration
guide; never kill it. When management is disabled, stop and disable the system
unit and keep the staged artefacts.

Guard the Lody service on the mount. Render a role-owned user drop-in with
`RequiresMountsFor=%h/.lody` and `AssertPathIsMountPoint=%h/.lody` while shared
storage is enabled, and remove it when shared storage is disabled, so
`lody-daemon.service` refuses to start if the bind mount is absent. Both
directives are evaluated at start time only, so the drop-in also carries
`BindsTo=` and `After=` on the mount unit to stop a running daemon when the
mount goes away. The unit name is derived with
`systemd-escape --path --suffix=mount`, because a dependency directive does not
expand the `%h` specifier.

Migrate fail-closed. Skip the migration when `~/.lody` is already the storage
root's mount point. Create the mount point and mount when `~/.lody` is absent
or empty. Refuse before creating anything below the storage parent when that
parent has an `/etc/fstab` entry but is not a mount point, and refuse a host
whose recorded bind entry has outlived both the storage root and the data at
the mount point: provisioning either shape would bind a fresh empty tree over
the owner's Lody directory and hide the real data on a filesystem that is not
mounted. Mount the existing root, rather than refusing, when the bind entry is
recorded and only the mount is missing; that combination identifies a run that
failed after writing the entry. Fail with a diagnostic naming the migration
guide when `~/.lody` holds data, is not mounted, and
`agent_tools_lody_storage_migrate` is false; fail the same way when the storage
root is non-empty and `~/.lody` is not mounted. Under the opt-in, stop
`lody-daemon.service`, verify it is inactive, refuse with
`[lody-storage-in-use]` while any other process has its working directory or an
open file in the tree, provision the storage root with the owner's ownership
and mode `2750`, copy with `rsync --archive --hard-links --acls --xattrs` **as
the owner**, reassert that ownership and mode on the root itself, apply the ACL
recursively once, rename the old directory aside, and mount. The reassertion is
needed because `--archive` carries the source *root's* attributes onto the
destination root: an owner tree created with umask 002 leaves the root at
`0775`, and the `g-w` and `g+s` passes each change one bit class, so neither
restores the `other` bits the copy widened. Without it the storage root is
published world-readable and the next run reports it as changed. Verify with
`rsync --dry-run --itemize-changes --checksum --delete` against the aside copy
and with `git worktree list` in every managed `bare.git`, and delete the aside
copy only after both pass. The two extra flags are what make the comparison
exhaustive: the default size-and-modification-time check passes two different
files of equal length whose timestamps agree, and without `--delete` an entry
the source lost is reported only when its parent directory's timestamp exposes
it, so a writer that adds and removes a file within one timestamp tick leaves
no trace. Both shapes are reachable from a short-lived writer that starts after
the second in-use scan, and a wrong pass deletes the only other copy. A second
in-use check on the aside copy runs *before* the comparison: a writer still
running is refused, and one that already exited wrote before the comparison,
which therefore sees its writes; new sessions reach the mounted root rather
than the renamed copy. Stopping the daemon alone is not enough: agent sessions
in tmux or SSH session scopes work in `~/.lody`, and their writes after the
copy would otherwise be lost with the aside copy. Every run, whatever its plan,
refuses while an aside copy exists, so a run that failed after mounting cannot
be accepted as `already-mounted` unverified. Restart `user@<uid>.service` once
if the owner's manager lacks the `lody` group identifier, but only on a run
that is actually migrating, when the role has already stopped Lody, and only
when compile admission last read quiet: the restart stops every user service,
including the build-limits supervisor and the managed sccache server, a
leftover opt-in on a later run is not enough, and
[ADR 011](adr-0011-sccache-under-compile-admission.md) requires a quiet,
accounted drain before that supervisor is stopped. Quiet means the counts are
zero, not that the supervisor calls itself healthy: probe
`build-limits-status --json` as the owner, because the status socket is
owner-only and its path follows the caller's UID, and accept the restart only
when no group holds a token, the waiting-request list is empty, and no group is
running, draining or in server-drain. A document that omits any of those counts
is refused, so an older supervisor is never trusted, and an unreachable one
reads as a refusal rather than as quiet. Repeat the count check *inside* the
process that issues the restart, not only in the task that reports the plan:
ADR 011 requires the second check immediately before the stop, and Ansible's
probe, `set_fact` evaluation and task dispatch each take seconds, in which a
waiting request can be granted a token that the restart would then kill. The
installed command `lody_manager_refresh.py` is that boundary. It spawns the
owner's probe as a separate process, hands the probe's document unparsed to the
installed guard as `python3 -I <guard>`, and starts the bounded `systemctl` all
in one process, so no Ansible task dispatch or import path on the host can
separate the decision from the stop.

Closing that gap is not the same as closing the window. `build_limits` exposes
no operation that refuses a new admission, so nothing in this repository can
hold the pool shut between the probe and the stop: a request that arrives after
the in-process probe returns is still admitted, and the restart still kills it.
The probe is therefore a snapshot, and the quiet window is external — an
operator withholding builds during the run — rather than a property the command
establishes. This is recorded so a later reader does not mistake the trimmed
gap for exclusion; an admission-side pause would be a `build_limits` change,
not a role change.

The command's exit status is the role's contract, and the role fails on
anything else: `0` restarted (or the host opted out of the guarded restart),
`3` admission refused and nothing was restarted, `124` still stopping at the
bound. Bound the restart with `timeout 300`, because the supervisor's stop is
unbounded. The bound covers the `systemctl` client, not the job: a restart
still running at the bound is reported with the pending `user@<uid>.service`
job and fails the run, so an operator does not issue a second restart over it
while systemd is still stopping every user service. On any other run, and on a
migrating run whose admission is not quiet, refuse with
`[lody-storage-manager-refresh-required]` and leave the restart to the operator
in a quiet build window. A host that runs no compile admission sets
`agent_tools_lody_owner_manager_refresh: false` and takes the unverified
restart, which is safe only because it has no admission to interrupt. Skip
every mutation in check mode; the probe still runs there, so the plan reports
whether a real run would restart.

## Consequences

- Positive: the engine's inotify use is charged to `codegraph`, so exhausting
  its quota no longer disables inotify for the owner's agent stack, user
  manager or transient scopes.
- Positive: the engine has read-only access to Lody worktrees, so an indexing
  bug cannot corrupt a repository or a worktree's Git metadata.
- Positive: agent-visible paths do not change, and `git worktree list` output is
  unchanged after migration, so no `git worktree repair` is required.
- Positive: a root-owned staged engine is verifiable by version and SHA-256 and
  survives package updates without the unit pointing into a user's home.
- Neutral: the owner must be in the `lody` group. User services gain it when
  `user@<uid>.service` restarts, which the migration does once inside the
  opt-in window and only when compile admission last read quiet. That reading
  is a snapshot rather than a lock, so the operator withholds builds across the
  restart; login, tmux, SSH and agent sessions gain the group only when a new
  session starts.
- Neutral: the engine's home is `/var/lib/codegraph`, so its embedding cache and
  graph databases are no longer visible under the owner's `~/.codegraph`. The
  role seeds the fastembed cache once from the owner's copy; the owner's old
  state is left in place.
- Negative: an explicit `0600` file under the storage root stays unreadable by
  the engine, because a default ACL's mask cannot widen permissions on a file
  that names its own mode. Such a file is invisible to indexing until its mode
  is corrected; the role does not rewrite content permissions.
- Negative: the read-only bind means neither the engine nor a Git command it
  runs can create an index lock inside the Lody tree. A repository that needs a
  write during a read fails rather than silently repairing itself; the engine
  must treat its copy as read-only.
- Negative: the bind exists only inside the unit's namespace, so an operator
  inspecting the host's `~/.lody` sees the owner's view, not the engine's. The
  Molecule scenario reads `/proc/<MainPID>/mountinfo` for that reason.
- Negative: the storage root must be its own mount point, or at least a
  directory whose parent is mounted, for `x-systemd.requires-mounts-for=` to
  order the bind after it. The role probes ACL support on the storage root's
  parent and fails naming the filesystem when it cannot honour the contract.
- Negative: one more system UID and group, one more `/etc/fstab` entry, and one
  more root-owned staging directory to keep current when the package moves.

## Implementation notes

These refinements were made while implementing the decision and do not change
it.

- The memory gate accepts a supported subset of systemd's size grammar: a byte
  count with an optional single-letter `K`, `M`, `G` or `T` suffix, a whole
  percentage from 1% to 100%, or `infinity`. systemd's `parse_size` takes only
  single-letter suffixes, so `512MiB` and `8GB` would be dropped with a journal
  warning and leave the engine unbounded; the role refuses them instead. A
  value that parses to zero bytes is refused for the same reason. The accepted
  forms live in `agent_tools_codegraph_engine_memory_size_forms`.
- "Already migrated" is decided by device and inode, not by path. `findmnt`
  reports a bind mount's `FSROOT` relative to its own filesystem, so a bind of
  `/srv/lody` reads `/lody` when `/srv` is a separate filesystem. The role
  therefore requires `~/.lody` to be a mount point whose device and inode equal
  the storage root's, both when planning and after mounting.
- The managed launcher reads the owner's home from the password database rather
  than from `HOME`, so a caller cannot make a scratch directory look like the
  Lody tree. It also requires the unit's `User=` to be `codegraph`, so a
  drop-in that moved the engine back onto another UID is refused even while an
  older process still owns the socket.
- Every recursive pass over the copied tree runs as the owner, and the tree is
  given to that owner first. `rsync --archive` copies the source root's
  ownership, so on the normal path the `chown` is a no-op; it exists so the
  passes that follow can refuse, rather than silently absorb, an entry some
  other process created between the copy and the pass. `chgrp`, the setgid
  `find`, the group-write `chmod` and all three `ansible.posix.acl` passes
  therefore run under the owner's UID, so a path swapped for a symlink mid-walk
  can only redirect the change to an inode the owner already controls. The
  ownership pass itself is the one recursive task that must run as root,
  because only root can make that assignment.
- The migration copy runs under the owner's UID, not root's. The owner controls
  `~/.lody`, and `rsync` with a trailing slash on its source follows a symlink
  placed there, so a root-run copy would read whatever that link names and the
  ownership pass would then give the copy to the owner. The identity read does
  not follow the mount point, and a link is refused with
  `[lody-storage-not-a-directory]` *on every plan* before the first mutation.
  It is not scoped to a migration: root acts on that path whatever the plan,
  and two of the other actions follow a link — `find` reports the target's
  entries, so an empty root-owned target reads as `mount-empty`, and
  `ansible.builtin.file` would re-mode that target `owner:lody` `2750`, after
  which the owner can write there and the bind mount repeats it on every boot.
  The mount-point task therefore also sets `follow: false`, so a link planted
  between the check and that task is reported rather than followed. The refusal
  sits ahead of the Lody stop and the in-use scan, because the outcome is
  already known and a run that stopped Lody only to refuse would interrupt
  every session and then blame the link target's processes with
  `[lody-storage-in-use]`. As the owner, the copy can only take files the owner
  already reads, and `rsync` exits non-zero on one it cannot open rather than
  skipping it. The storage root is therefore created with the owner's ownership
  before the copy: `--archive` reproduces the source root's ownership on the
  destination root, which a non-root receiver can set only on a directory it
  owns. Every other plan provisions the root exactly as before, because the
  operator owns an existing root there.
- The recursive ACL passes also set `follow: false`, which makes the module
  pass `--physical` to `setfacl`. Without it the module follows symlinks, and
  `setfacl --recursive` writes the command-line path with a path-based
  `setxattr`; a storage root swapped for a link after the copy would then grant
  the engine read access to whatever that link names. With it, `setfacl` opens
  the root with `O_NOFOLLOW`, reaches each descendant through a directory
  descriptor, applies the ACL with `lsetxattr` on
  `/proc/self/fd/<dirfd>/<name>`, and refuses a symlink named as the path.
  Symlinks *inside* the tree, which a real Lody tree is full of (every
  `node_modules/.bin` entry is one), are skipped in silence: their targets keep
  whatever ACL they already had. The three non-recursive root-level ACL passes
  keep the default, because there is no walk to redirect: they name the root
  the role itself created.
- Every task that drops to another UID through `runuser` also sets
  `chdir: /`. The module starts its child in the play's working directory,
  which over SSH is the root account's home: `0550 root:root` on Rocky Linux,
  and therefore unsearchable by the account the task drops to. Most commands
  never look at where they started, so they cope; GNU `find` does not. It saves
  the starting directory and returns to it before each `-exec`, so it fails with
  `Failed to change directory` and the command never runs. On the migration
  that failure lands after the storage root has been filled and before the
  original is moved aside, which leaves two copies for the operator to
  reconcile by hand. The guard is applied to every `runuser` task rather than
  only to `find`, because which commands care is an implementation detail of
  each one. `/` is searchable by every account, and no task here reads a
  relative path.
- A migrated tree is given the `lody` group recursively, and its directories
  the setgid bit, before the ACL is applied. `rsync --archive` keeps the
  owner's group, and the storage root's setgid bit only reaches entries created
  after the mount, so without this every migrated worktree, and every worktree
  Lody later creates inside a copied project directory, would carry the owner's
  group and the launcher would refuse it.
- The shared group never gains write. The engine is a member of `lody`, so
  group write anywhere under the storage root would be engine write, which the
  decision forbids. The storage root and mount point use mode `2750`, the
  migration removes group write from the copied tree as the owner after the
  `chgrp` (owners with a private group commonly use umask `002`), and the
  owning-group entry of the default ACL is pinned to `r-X`. That entry is
  seeded from each directory's mode when the first default entry is added, and
  with setgid the owning group is `lody`, so without the pin a directory copied
  with group write would hand engine write to everything created in it later.
  The owner keeps write access through the owner bits.
- The `lody` group is created whether or not the role manages the engine,
  because the shared storage and the owner's supplementary groups need it. Only
  the `codegraph` account follows `agent_tools_manage_codegraph_daemon`.

## Addendum: diagnostic access and memory readings (2026-11-13)

The dedicated engine runs under a system account, so the owner cannot read its
system journal by default. The managed `sysdoctor` diagnostic needs recent
indexing evidence without general access to system journals or service control.
The engine role therefore installs a root-owned, mode-`0440`
`/etc/sudoers.d/sysdoctor-codegraph` rule. It permits only the owner to run the
fixed, passwordless, `NOSETENV` command for `codegraph-engine.service`: the
last 30 JSON journal records from five minutes. The exact arguments prevent
broader journal reads, and the grant provides no `systemctl` permission. The
role removes the rule when engine management is handed off, so an unmanaged
engine does not retain a managed diagnostic privilege.

The same diagnostic reports Lody's live WebAssembly memory from the process
address-space map because event-loop journal readings appear only when Lody
lags and can be stale. It recognizes an 8 GiB writable-plus-guard reservation
and the observed 10 GiB span when adjacent inaccessible reservations coalesce.
The largest measured accessible memory triggers a warning at 3584 MiB, ahead of
the 4 GiB limit. When no recognized reservation size is available, including an
unreadable map, the diagnostic displays the latest journal's
`external - arrayBuffers` value and the peak among available readings as
explicitly labelled non-ArrayBuffer external proxies. The peak proxy drives the
fallback warning. These proxies can include other memory, so neither becomes a
measured WASM size. The distinction between an unreadable map and a readable
map without a matching reservation is tracked separately in site issue 395.

The diagnostic keeps private helpers within `sysdoctor` for each systemd
manager's independent query, map parsing and reservation recognition,
memory-row rendering from supplied readings and clock time, and journal-message
recognition. They isolate those local rules and manager failures for focused
tests; they are not reusable Ansible interfaces or a shared diagnostic
framework.

The [users' guide](../users-guide.md) explains the displayed readings. The
[developers' guide](../developers-guide.md) describes the journal policy and
tests.

## Related documents

- [ADR 008](adr-0008-codegraph-resident-daemon.md) and its addenda for the
  resident-daemon, resource-limit and managed-launcher decisions this ADR
  supersedes in part.
- [Migration guide](../migration-issue-331-codegraph-dedicated-user.md) for the
  operator procedure and per-PID recovery steps.

## Amendments

- On 2026-11-14, [ADR 017](adr-0017-codegraph-private-lody-catalogue.md)
  superseded this record's `2750` shared-storage-root mode and read-only bind
  of the whole Lody tree. Lody's catalogue writer chmods the root to `0700`;
  the revised design keeps it private and binds only `repos` into the engine's
  namespace. ADR 017 also replaces the catalogue-root pre-connect search
  assumption with an authenticated running-peer namespace check and moves
  creation of a missing repository anchor after migration verification. The
  dedicated UID, original owner paths and rollback safety remain in force.
- On 2026-11-30,
  site issue 426 replaced this record's memory policy. `MemoryHigh` is no
  longer set by default: `MemoryHigh=` puts allocating tasks under reclaim
  pressure, and CodeGraph became unresponsive when its predominantly anonymous
  working set could not be reclaimed once host swap was full. It stayed alive,
  so `Restart=always` never fired; the kernel can exceed `MemoryHigh=`, and the
  indefinite stall was the observed CodeGraph failure under this workload, not
  a universal property of the control. The drop-in now carries a hard
  `MemoryMax=32G`, at which the kernel reclaims what it can and OOM-kills the
  engine if usage cannot be brought under the limit; `Restart=always` then
  attempts a restart, which the unit's start-rate limit can block, leaving the
  engine down. A `MemorySwapMax=` control defaults to `0`. The swap directive
  takes the same byte-count and `infinity` forms as the other two plus a literal
  `0`, but it excludes percentages, which systemd scales against physical
  memory rather than swap; systemd honours the literal zero for swap, and drops
  a zero limit for `MemoryHigh=` and `MemoryMax=` as out of range. The
  [migration guide](../migration-issue-426-codegraph-engine-memory-ceiling.md)
  carries the operator procedure, and the
  [users' guide](../users-guide.md#codegraph-daemon-cpu-limits) describes the
  resulting behaviour. [ADR 008](adr-0008-codegraph-resident-daemon.md) records
  the evidence and the decision in full.
- On 2026-12-12, ExecPlan `EP-M6b` moved the `sysdoctor` diagnostic out of this
  repository into [leynos/sysdoctor](https://github.com/leynos/sysdoctor),
  which the `lody_diagnostics` role installs at a pinned commit
  ([ADR 0025](adr-0025-public-upstream-private-consumer-split.md)). The
  sudoers rule above, its exact argument match and its revocation on hand-off
  are unchanged and remain this repository's; the private helpers named in the
  addendum now live in the tool's repository, and
  `tests/test_agent_tools_codegraph_journal_policy.py` pins the rule to the
  command the tool documents.
