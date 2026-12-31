# Migrating to 0.2.0: build-host memory policy

## What changes

Two provisioning changes reduce memory compaction stalls on build hosts.

The `system` role persists the transparent huge page (THP) defrag policy in
`/etc/tmpfiles.d/90-dev-env-thp.conf`. `systemd-tmpfiles-setup.service` writes
that entry to `/sys/kernel/mm/transparent_hugepage/defrag` at every boot, so
the mode survives a reboot instead of only a running session. The default is
`defer+madvise`; `system_thp_defrag_apply`, `true` by default, also writes the
mode to the running kernel when it differs. The role leaves the `enabled`
control alone. [ADR 015](adrs/adr-0015-build-host-memory-policy.md) records the
decision and the incident data behind it.

The `build_limits_user` role now enables `build_limits_serialize_mold_links` by
default, which adds `MOLD_JOBS=1` to the owner's managed environment. Every
admitted mold link for that owner then runs one at a time. The setting reaches
`~/.config/environment.d/60-build-limits.conf`, `~/.bashrc.d/60-build-limits`,
Claude's `env.MOLD_JOBS` and Codex's `shell_environment_policy.set.MOLD_JOBS`.

The build-limits supervisor gives every admitted compiler that sets
`MOLD_JOBS=1` the configured `mold_lock_dir` as its `XDG_RUNTIME_DIR`. That
directory defaults to the parent of the supervisor's runtime directory, which is
`/run/user/<uid>` for a user manager, so all of the owner's links take
`$mold_lock_dir/mold-lock`. Without it, an agent started from a cleaned
environment would link on a `/tmp` path and run alongside another link that
asks for serialization.

The `df12.buildlimits.admission` role can also bound the memory of the managed
sccache server. Every setting is unset by default, so this changes nothing
until an operator sets one; see "Bound the sccache server's memory" in the
[users' guide](users-guide.md#bound-the-sccache-servers-memory).

## Who is affected

- Managed hosts receive the THP drop-in on the next enabled provisioning run.
  Hosts that set `system_thp_defrag` keep their value.
- Owners with build limits enabled receive `MOLD_JOBS=1` in the managed
  environment and must restart launchers before the setting takes effect.
- Builds that reach their link step together now serialize that step, so
  wall-clock time rises for link-heavy work while peak memory falls.
- The shared lock covers links that carry `MOLD_JOBS=1` and lock in the same
  directory. Admitted links use the owner's `mold_lock_dir`, so a link outside
  admission contends with them only when it keeps `MOLD_JOBS=1` and the same
  `XDG_RUNTIME_DIR`. Links without `MOLD_JOBS=1`, with a different lock
  directory, or from another user are unaffected.

## Operator actions

### Remove hand-made settings before the first managed run

A hand-made THP or `MOLD_JOBS` setting conflicts with the managed one. Delete a
separate drop-in such as `~/.config/environment.d/61-mold-jobs.conf` before
provisioning: it would keep the variable set after the toggle is switched off.
A hand-added Claude or Codex entry is recorded as the earlier value and
restored when the role gives the setting back, rather than removed. Delete
hand-added `MOLD_JOBS` entries from those files, and delete any handwritten
`/etc/tmpfiles.d` entry that writes the THP control.

### Confirm `mold_lock_dir`

`mold_lock_dir` must be an absolute path, and the owner must be able to create
and lock `mold-lock` inside it. The default works for a standard user manager
on a managed host; change it only when the runtime directory is elsewhere, for
example on a host whose `XDG_RUNTIME_DIR` is not `/run/user/<uid>`. The
supervisor probes the lock the same way mold does and refuses to start, as for
any configuration fault, rather than admitting compilers whose links would
silently run unserialized. The journal line names the file and the remedy:

```text
cannot lock /run/user/1000/mold-lock: Permission denied, so mold could not \
serialize links; set mold_lock_dir
```

### Provision and restart what reads the environment

Run the site with build limits enabled. The playbook reloads the user manager
when `environment.d` changes, but running processes keep their environment.
Restart the agents and their launchers afterwards, including
`lody-daemon.service` for Lody-launched agents, and start a fresh shell.

### Verify the host changes

Confirm the defrag mode is still bracketed as active after a reboot:

```bash
cat /sys/kernel/mm/transparent_hugepage/defrag
# always defer [defer+madvise] madvise never
```

If another tool, such as a tuned profile, shows a different mode, it rewrote
the control after boot; record `tuned-adm active` and resolve the conflict
before relying on the drop-in.

Confirm the serialized setting reached the shell and the shared lock works:

```bash
printenv MOLD_JOBS
build-limits-status
ls -l "/run/user/$(id -u)/mold-lock"  # default mold_lock_dir
```

`MOLD_JOBS` should read `1` in a fresh shell. The third command uses the
default lock directory because the supervisor overrides `XDG_RUNTIME_DIR` for
admitted links; list the configured `mold_lock_dir` instead when it is not the
default. A missing `mold-lock` file there before its first admitted serialized
link is not a fault on its own; the startup probe creates it. These checks show
that the settings are present. They do not establish the issue's operational
acceptance criteria: post-reboot mode retention under load, comparative
workload measurements, and soft-lockup stack inspection remain outstanding, as
recorded in
[ADR 015](adrs/adr-0015-build-host-memory-policy.md#acceptance-evidence).

### Opt out or roll back

To link in parallel for one command, run it with `env -u MOLD_JOBS`, or with
`MOLD_JOBS` set to any value other than `1`, which mold ignores. To stop
serializing altogether, set `build_limits_serialize_mold_links: false` and run
`make site`; the play retires the managed value while admission stays enabled.
It removes `MOLD_JOBS` from `~/.config/environment.d/60-build-limits.conf` and
`~/.bashrc.d/60-build-limits`, and restores a recorded earlier Claude or Codex
value, removing it only where none was recorded. Disabling admission does the
same with the rest of the managed environment. Detaching from admission alone
is not a rollback: a link that keeps `MOLD_JOBS=1` links under whichever
`XDG_RUNTIME_DIR` its caller has.

To roll back THP, set `system_thp_defrag: madvise`, the kernel default, keep
`system_thp_defrag_apply: true`, its default, and rerun the playbook; it
rewrites the drop-in and applies the mode at once. With
`system_thp_defrag_apply: false` the run rewrites only the drop-in, and the
running kernel keeps its mode until the next boot. Deleting the drop-in alone
does not roll back, because the next playbook run re-creates it. To take the
setting out of the role's hands on one host, delete
`/etc/tmpfiles.d/90-dev-env-thp.conf`, write the mode by hand with
`echo madvise | sudo tee /sys/kernel/mm/transparent_hugepage/defrag`, and keep
the host out of later `system` role runs.

## Capacity limits

Serializing links bounds a link's fan-out; it does not account for that fan-out
in the compile-slot arithmetic. A waiting mold runs as a descendant of the
admitted `rustc`, so it holds that compiler group's slot while it waits, and
slots stay occupied until the queue drains. A project that wants fewer threads
per link can also opt in through its own Cargo configuration, for example
`rustflags = ["-C", "link-arg=-Wl,--thread-count=8"]`.

## Further reading

- [Concurrent build limits](users-guide.md#concurrent-build-limits)
- [ADR 015: Build-host memory policy](adrs/adr-0015-build-host-memory-policy.md)
- site issue 328
