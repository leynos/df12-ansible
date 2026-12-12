# Migrating CodeGraph to a dedicated user

Site issue 331 moves the resident CodeGraph engine from the owner's user service
`codegraph-daemon.service` to the system unit `codegraph-engine.service`,
which runs as the dedicated `codegraph` user. Linux charges inotify watches to
a user identifier, so an engine that exhausts its quota no longer disables
inotify for the owner's user manager, build-limits scopes or agent sessions.

The engine reads the Lody data directory through a shared `lody` group. The
data moves to a group-shared storage root that the site chooses (for example
`/srv/lody`), which the role bind-mounts back onto `~/.lody`. Every
agent-visible path stays the same, so no worktree needs `git worktree repair`.

[ADR 016](adrs/adr-0016-codegraph-dedicated-user.md) records the decision. The
[users' guide](users-guide.md#codegraph-mcp) describes the resulting behaviour.

## Before the transition run

Provide the storage root's parent, for example `/srv`. A separate filesystem is
preferable, because it also bounds how much disk space Lody can use. It must
support POSIX access control lists (ACLs); XFS and ext4 do by default on Rocky
Linux 10. The role creates a probe file on the parent and refuses to continue,
naming the filesystem, if it cannot carry the ACL the engine needs.

The role refuses to touch a populated `~/.lody` unless the run opts in. Set the
opt-in for one host in its `host_vars`:

```yaml
agent_tools_lody_storage_migrate: true
```

The run then stops `lody-daemon.service`, so every Lody session on that host is
interrupted. Schedule it accordingly.

### Measure the existing engine's memory first

When this guide was written the new unit imposed `MemoryHigh=8G` and
`MemoryMax=12G`, chosen rather than measured against a production index. The
throttle has since been removed by site issue 426: the current unit sets
`MemoryMax=32G` and `MemorySwapMax=0`, and no `MemoryHigh`. Measure the engine
you are retiring before you migrate, because a ceiling below its working set is
an out-of-memory kill, and adjust `MemoryMax` rather than reviving the throttle.

The former unit usually carries no memory bound, so its own cgroup reports the
true figure. Read the resident process's peak and the cgroup's current charge:

```shell
pid=$(systemctl --user show -p MainPID --value codegraph-daemon.service)
awk '/^VmHWM:/{printf "peak RSS %.1f GiB\n", $2/1048576}' "/proc/$pid/status"
cat "/sys/fs/cgroup$(awk -F: '$1=="0"{print $3}' "/proc/$pid/cgroup")/memory.current"
```

Compare the larger figure against the defaults and raise the variables in
inventory when the index outgrew them:

> **Historical.** The `24G`/`32G` example below belonged to the original
> migration, when the role still set a `MemoryHigh` throttle. Issue #426
> removed that throttle: a `MemoryHigh` below a fully resident working set
> wedges the engine instead of bounding it. Raise `MemoryMax` instead, and
> follow the
> [issue #426 migration guide](migration-issue-426-codegraph-engine-memory-ceiling.md).

```yaml
# Historical: issue #426 removed the throttle, so this line stays disabled.
# agent_tools_codegraph_daemon_memory_high: 24G
agent_tools_codegraph_daemon_memory_max: 32G
```

The engine's resident set is anonymous memory, not page cache, so a hard
`MemoryMax` reclaims nothing: it kills the engine when the working set crosses
it. That kill is now the intended bounded failure, and `Restart=always`
attempts to bring the engine back. The attempt is not a guarantee: repeated OOM
exits can reach `StartLimitBurst=5` within `StartLimitIntervalSec=300`, which
blocks further starts and can leave the engine down, so the ceiling must be
sized for the real working set. The exclusions in
`agent_tools_codegraph_daemon_exclude_dirs` shrink the index, and the engine
indexes at most `--max-files` (5000) files per workspace by default, so a
smaller figure than the retired engine's is not automatically wrong. It remains
a prediction about a different index. If you cannot measure the retired engine,
set `agent_tools_codegraph_daemon_memory_max: ''` explicitly to omit the
directive until you have measured the new one; the default is `32G`, so an
empty value must be requested. An empty ceiling removes the only bound the
memory policy relies on, so the engine can then consume the host's memory. The
throughput and responsiveness bounds in
[the users' guide](users-guide.md#codegraph-daemon-cpu-limits) are what the
role claims to guarantee.

After the transition, the same measurement under a representative workload
tells you whether the figures hold. `memory.events` counts the pressure the
engine actually met:

```shell
cat /sys/fs/cgroup/system.slice/codegraph-engine.service/memory.events
```

A non-zero `oom_kill` means the ceiling is too low for that workload.

## Transition run

Run the site playbook:

```shell
make site
```

Under the opt-in, the role:

1. creates the `lody` group and the `codegraph` system user, and adds the
   owner to `lody`;
2. stops `lody-daemon.service` and the retired `codegraph-daemon.service` — the
   old engine indexes Lody worktrees, so it would otherwise count as a live
   writer — confirms Lody is inactive, and refuses to continue while any other
   process still works inside `~/.lody`;
3. creates the storage root owned by the owner with the `lody` group, then
   copies `~/.lody` into it **as the owner** with
   `rsync --archive --hard-links --acls --xattrs`, preserving the hard links
   that worktrees share with their `bare.git` repositories. Running the copy as
   the owner means root never reads whatever the owner points `~/.lody` at: a
   symlink there is refused with `[lody-storage-not-a-directory]` before
   anything is stopped or copied — on every plan, not only a migration — and a
   file the owner cannot read makes `rsync` exit non-zero rather than skip it
   silently;
4. restores the storage root's own `owner:lody` `0700` after the copy, because
   `--archive` carries the source root's attributes onto the destination root
   and would otherwise leave the shared root at the owner's `0775`, world
   readable; the `repos` child receives `owner:lody` `2750` for CodeGraph;
5. gives the copy to the owner, gives it the `lody` group, sets setgid on its
   directories so new entries inherit that group, grants the group read access
   across the copy, renames the original to `~/.lody-pre-migration`, and
   bind-mounts the storage root on `~/.lody`;
6. compares the mounted data with the pre-migration copy using
   `rsync --dry-run --itemize-changes --checksum --delete`, runs
   `git worktree list` in every `bare.git`, and deletes the pre-migration copy
   only after both checks pass. The comparison reads content rather than size
   and modification time, and it reports an entry the source no longer holds,
   so a writer that finished between the two process scans cannot pass
   unnoticed;
7. restarts the owner's `user@<uid>.service` once if the user manager does
   not yet carry the `lody` group, which restarts every user service, including
   compile admission. This happens only on the migrating run itself, and only
   when compile admission last read quiet: the role runs
   `~/.local/bin/build-limits-status --json` as the owner and requires no held
   token, no waiting request, and no group running, draining or in
   server-drain. That probe is a snapshot taken in the same process that issues
   the stop, not a lock: `build-limits` has no operation that refuses a new
   admission, so a build submitted after the probe returns is still killed. The
   quiet window is the operator's to arrange by withholding builds during the
   run. A busy supervisor makes the run refuse with
   `[lody-storage-manager-refresh-required]` rather than interrupt a build; the
   same refusal covers any non-migrating run. The restart itself is bounded by
   `timeout 300`, because the supervisor's stop is unbounded. That bound covers
   the `systemctl` client only: when it fires, the task reports that systemd
   continues the queued restart job and lists it, so wait for that job rather
   than restarting the manager again. The migration has already finished when
   this refusal fires, so running it again does not help: the next run finds
   `~/.lody` already mounted and never reaches the migrating branch. Let the
   build drain, restart the manager manually, and converge again;
8. stops, disables and removes the old `codegraph-daemon.service` user unit
   in the owner's play;
9. stages the engine in `/opt/codegraph/bin` and starts
   `codegraph-engine.service`.

Remove the opt-in once the run succeeds. Later runs find `~/.lody` already
mounted from the storage root and leave it alone.

### When the run refuses

Each refusal names its category. Refusals raised before the copy change nothing
below the storage parent; refusals raised after the mount leave the
pre-migration copy in place:

- `[lody-storage-migration-required]`: `~/.lody` holds data and is not the
  storage root's mount. Set the opt-in for this host and run again.
- `[lody-storage-not-a-directory]`: `~/.lody` is a symlink. Every plan acts on
  that path as root and several of them follow a link: `find` reports the
  target's entries, so an empty root-owned target reads as an empty mount
  point, and `ansible.builtin.file` would re-mode the target `owner:lody` and
  `0700` before the bind mount landed there. A migration is worse still —
  `rsync` follows a link named as its source, so copying through it would take
  whatever the link names, another account's home for instance, and then give
  that copy to the owner. Replace the link with the directory it should be, or
  restore the real tree, and run again. The mount-point task also sets
  `follow: false`, so a link planted between the check and that task is
  reported rather than acted on.
- `[lody-storage-root-occupied]`: the storage root already holds data, but
  `~/.lody` is not mounted from it. The role cannot tell which copy is current.
  Compare the two, keep the current one, and remove the other before running
  again.
- `[lody-storage-parent-unmounted]`: the storage parent has an `/etc/fstab`
  entry but is not a mount point, so the filesystem that holds the storage root
  did not mount. Creating the storage root now would write it to the root
  filesystem, where mounting the real filesystem later would hide it. Mount the
  parent, then run again.
- `[lody-storage-root-missing]`: this host already has an `/etc/fstab` bind
  entry for `~/.lody`, but the storage root is absent or empty and so is
  `~/.lody`. Either the filesystem holding the parent is not mounted, or the
  storage root was removed. Restore it, or accept a fresh start by removing the
  bind entry, then run again. The role never provisions a new root on this
  shape, because doing so would bind an empty tree over the owner's Lody
  directory and hide whatever the real root still holds.
- `[lody-storage-in-use]`: a process other than the Lody daemon, typically an
  agent session in tmux or an SSH session, still has its working directory or
  an open file inside `~/.lody` (or, later, inside `~/.lody-pre-migration`).
  Its writes after the copy would be lost when the pre-migration copy is
  removed. The message lists the process identifiers; end those sessions and
  run again. The check is repeated on the pre-migration copy just before it is
  compared with the migrated data, so nothing can write to it unseen before it
  is deleted. If that second check refuses, the storage root is already mounted
  and `~/.lody-pre-migration` remains, so the next run stops with
  `[lody-storage-stale-aside]`: compare the two trees by hand, as that entry
  describes, before removing the copy.
- `[lody-storage-foreign-mount]`: `~/.lody` is a mount point, but not of the
  storage root. The role cannot move a mount point aside or safely mount over
  it. Unmount it, or reconcile its data with the storage root by hand.
- `[lody-storage-stale-aside]`: `~/.lody-pre-migration` exists, so an earlier
  migration stopped before it finished. Every run refuses while it exists,
  including one that finds `~/.lody` already mounted, because that migration
  was never verified. Compare the copy with the storage root, keep the
  authoritative one, and remove the other.
- `[lody-storage-migration-mismatch]` or
  `[lody-storage-worktree-unreadable]`: the migrated data failed verification.
  The pre-migration copy is kept. Inspect the reported path before retrying.
- `[lody-storage-acl-unsupported]`: the storage root's parent cannot carry
  POSIX ACLs. Provide an ACL-capable filesystem.
- `[lody-storage-owner-not-in-group]`: `owner_user` is not a member of the
  `lody` group. The migration sets every copied directory's setgid bit with a
  pass that runs as the owner, so a path swapped for a symlink during its walk
  can only redirect the change to an inode the owner already controls. The
  kernel drops a setgid bit silently for a caller outside the group, so the run
  refuses rather than leave a tree that passes nothing on. Add the account to
  the group and start a new session, then run again.
- `[lody-storage-manager-refresh-required]`: `user@<uid>.service` is running
  without the `lody` group, and this run may not restart it. Two shapes produce
  it: a run that is not migrating, because restarting the user manager stops
  every user service and the migration is the only point at which the role has
  already stopped Lody; and a migrating run whose
  `~/.local/bin/build-limits-status --json` reports a held token, a waiting
  request, or a group running, draining or in server-drain. The second shape is
  reached only after the migration has finished, so converging again cannot
  perform the restart: the rerun finds `~/.lody` already mounted and skips the
  migrating branch. Let compile admission drain, restart the manager manually,
  then converge again:

  ```bash
  systemctl restart user@<uid>.service
  ```

  A host that runs no compile admission can set
  `agent_tools_lody_owner_manager_refresh: false` to take the unverified
  restart instead. Do not set it on a host that compiles code.

A run that fails after writing the bind entry but before mounting is resumed by
running again. The recorded entry and the populated storage root identify the
state, and the role mounts the existing root rather than refusing; there is
only one copy, so nothing needs reconciling.

## After the transition run

### Restart agent sessions

A process gains a supplementary group only when its session starts. Restart
every Codex, Claude Code, Cursor, goose, Factory Droid, CodeWhale and mcp CLI
session, so each new CodeGraph client runs with the `lody` group. A client
still running without it fails with `[codegraph-mcp-daemon-unavailable]` and a
message naming the missing group membership.

Confirm the session has the group, and that the engine runs as `codegraph`:

```shell
id -nG | tr ' ' '\n' | grep -Fx lody
systemctl show -p User,ActiveState codegraph-engine.service
ls -ld /run/codegraph /run/codegraph/cg-engine.sock
```

The runtime directory must be owned `codegraph:lody`, and the socket must be
owned by `codegraph`.

### Stray owner engines

If an owner process still runs an engine with `--serve`, the run fails with
`[codegraph-engine-stray-owner-process]` and lists each process. The role never
kills a process. Such an engine draws on the owner's inotify quota, and an
agent may still be using it, so inspect each listed PID before signalling it:

```shell
readlink -f "/proc/$pid/exe"
tr '\0' ' ' < "/proc/$pid/cmdline"
cat "/proc/$pid/cgroup"
```

Immediately before signalling a candidate, read its executable, command line
and cgroup again. If it has exited, or any of them changed, stop and inspect
the new process. Otherwise terminate only that verified PID:

```shell
kill -TERM "$pid"
```

Do not use `pkill`, kill the Lody process tree, or terminate other agent
processes. Run the playbook again once no stray engine remains.

### Check the worktrees

Every bare repository must list its worktrees at their original paths:

```shell
for repository in ~/.lody/repos/*/bare.git; do
  git -C "$repository" worktree list
done
```

`lody-daemon.service` now refuses to start while `~/.lody` is not a mount
point. Confirm that the guard is loaded and the service is running:

```shell
findmnt --mountpoint ~/.lody
systemctl --user show -p ActiveState,DropInPaths lody-daemon.service
```

### Check CodeGraph from both agents

From a Claude Code session and from a Codex session, each in a Lody worktree,
run a CodeGraph query such as a symbol search. The paths in each result must
match the paths the agent sees, beneath `~/.lody/repos/`. A workspace outside
that tree is refused with `[codegraph-mcp-outside-lody-tree]`, and a worktree
the `lody` group cannot read is refused with
`[codegraph-mcp-workspace-unreadable]`.

## Rolling back

Set `agent_tools_manage_codegraph_daemon: false` to stop and disable
`codegraph-engine.service`. The role keeps the staged engine in place for
whichever supervisor takes over.

Setting `agent_tools_lody_shared_storage_enabled: false` removes the Lody mount
guard but does not unmount or move data: the role never moves Lody data without
an explicit opt-in. To move the data back under the owner's home, stop
`lody-daemon.service`, copy the storage root into a new directory with
`rsync --archive --hard-links --acls --xattrs`, unmount `~/.lody`, remove its
bind entry from `/etc/fstab`, and move the copy into place.
