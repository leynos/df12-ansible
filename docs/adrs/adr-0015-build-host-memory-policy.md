# ADR 015: Build-host memory policy: THP defrag, mold link concurrency and swap

## Status

Accepted on 2026-10-24 for site issue 328, and extended on 2026-11-30 for site
issue 427 by the [swap addendum](#addendum-lowering-vmswappiness--2026-11-30).
The acceptance evidence below is incomplete until an operator records the
post-reboot and load figures.

## Context

On 23 October 2026, the reference host (24 CPUs, 125 GiB RAM, Rocky Linux 10,
kernel `6.12.0-211.62.1.el10_2`) logged bursts of
`watchdog: BUG: soft lockup - CPU#N stuck for 22-26s!` across up to 16 CPUs at
once. Most named `ld.mold`; load average peaked near 340, and
`build-limits-status` timed out during the bursts.

The evidence points to synchronous huge-page compaction triggered by mold,
although the lockup stack traces that would confirm it are still unread:

- Transparent huge pages (THP) ran with `enabled=[always]` and
  `defrag=[madvise]`. Under `madvise`, a fault in a region flagged
  `MADV_HUGEPAGE` enters direct reclaim and compaction synchronously.
- Every sampled `ld.mold` (5 of 5, mold 2.40.4-1.el10_1) had an `hg`
  (`MADV_HUGEPAGE`) region in `/proc/PID/smaps`; no sampled `rustc` did.
- mold uses one thread per core, up to 32. Five concurrent links held 176
  threads, and compile admission allowed four compiles, each of which may start
  a full-width link.
- Memory was fragmented: about 47 GiB `MemFree`, but only 14 free order-9
  blocks in zone Normal. The 3 GiB of swap was full.

Writing `defer+madvise` to `/sys/kernel/mm/transparent_hugepage/defrag` at
about 23:55 CEST changed these `/proc/vmstat` rates, each measured over 10
seconds:

| Counter                   | Before       | After     |
| ------------------------- | ------------ | --------- |
| `compact_stall`           | 356/s        | 22/s      |
| `compact_fail`            | 347/s        | 19/s      |
| `compact_migrate_scanned` | 31,835,851/s | 555,446/s |
| `allocstall_movable`      | 146/s        | 9/s       |

_Table 1: Compaction rates before and after the runtime defrag change._

Load fell from about 340 to about 72 within five minutes. The runtime write
does not survive a reboot. The lockup stack traces have not yet been read,
because `kernel.dmesg_restrict = 1` and the investigating account has no root
access; see [Acceptance evidence](#acceptance-evidence).

## Decision

### Persist `defrag=defer+madvise` with tmpfiles.d

The `system` role writes `/etc/tmpfiles.d/90-dev-env-thp.conf`, holding one
line:

```text
w /sys/kernel/mm/transparent_hugepage/defrag - - - - defer+madvise
```

`systemd-tmpfiles-setup.service` applies `w` entries early in every boot. When
`system_thp_defrag_apply` is true, provisioning also reads the control's
bracketed mode and, only when it differs, runs
`systemd-tmpfiles --create /etc/tmpfiles.d/90-dev-env-thp.conf`, so the running
kernel and the next boot use the same file. A kernel built without THP has no
control: `w` skips a missing path, and the role skips live application.
`system_thp_defrag` accepts the kernel's five modes and defaults to
`defer+madvise`.

The alternatives were rejected:

- **tuned.** The tuned `vm` plugin can set `transparent_hugepage.defrag`, but
  tuned is not installed on the reference host and nothing in this repository
  manages it. Adopting it would mean installing a daemon and owning a custom
  profile that includes whichever profile the host would otherwise select, a
  much larger change than one sysfs value.
- **Kernel command line.** The Linux 6.12 THP guide documents
  `transparent_hugepage=` for the `enabled` control and `thp_anon=` for
  per-size policy. It documents no boot parameter for `defrag`, so
  `transparent_hugepage_defrag=` is not a portable option on this kernel.
  Editing the boot entry would also need a reboot to apply.
- **A custom oneshot unit.** It would duplicate what tmpfiles.d already does at
  the right point in boot, with more files to own and order.

### Choose `defer+madvise` over `defer` and `never`

Per the
[kernel THP guide](https://www.kernel.org/doc/html/v6.12/admin-guide/mm/transhuge.html),
`madvise` and `defer+madvise` both compact directly for `MADV_HUGEPAGE`
regions. They differ for everyone else: `defer+madvise` wakes kswapd and
kcompactd so huge pages become available in the background, whereas `madvise`
does nothing for other regions. Linux 6.12 does not limit that direct
compaction to times when kswapd and kcompactd fall behind: madvised faults
still compact synchronously under both modes.

The proposed explanation for the measured drop is a hypothesis, not a
demonstrated cause. With `enabled=always`, ordinary faults across the host now
keep background compaction working, so mold's direct attempts may find order-9
blocks more often and fail less. The stack traces and the post-reboot load
measurement below are what can confirm or refute it.

`defer` would stop direct compaction even for madvised regions, and `never`
would stop all fault-time defragmentation. Both give up huge pages that
applications explicitly asked for, and the incident does not show
`defer+madvise` to be insufficient. If lockups recur, measure `defer` next,
with the method below, before considering `never` or a change to `enabled`.

`enabled=always` stays as it is. The evidence implicates synchronous
compaction, not huge pages as such, and `rustc` and other large processes
benefit from them. Changing `enabled` needs its own measurements.

### Serialize mold links with `MOLD_JOBS=1`

The `build_limits_user` role adds `MOLD_JOBS=1` to the owner's managed
environment while compile admission is enabled and
`build_limits_serialize_mold_links` is true, the default. mold
[documents](https://github.com/rui314/mold/blob/main/docs/mold.md) that with
`MOLD_JOBS=1` only one mold process runs at a time, so a later link waits for
the active one. Each link keeps its own thread count, and any value other than
`1` is silently ignored.

Tracing `/proc/<pid>/environ` on the reference host on 24 October 2026 showed
where agents get their build environment:

| Launcher                               | Startup environment from                             | Tool shells also get                |
| -------------------------------------- | ---------------------------------------------------- | ----------------------------------- |
| Lody-launched Claude Code              | `~/.config/environment.d`, through the user manager  | `settings.json` `env`               |
| Lody-launched Codex                    | `~/.config/environment.d`, through the user manager  | `shell_environment_policy.set` only |
| Either agent from tmux or an SSH login | `~/.bashrc.d/60-build-limits` and tmux's environment | as above                            |

_Table 2: How each launcher's processes receive the managed environment._

The handover's `~/.config/environment.d/60-build-limits.conf` and
`~/.bashrc.d/60-build-limits` renders therefore carry `MOLD_JOBS`, as they
already carry `RUSTC_WRAPPER` and `BUILD_LIMITS_HEARTBEAT_SECS`. Between them
they reach the user manager and its services, Lody and both agents included,
and login shells, tmux and SSH sessions, which do not read `environment.d`. The
role also sets Claude's `env.MOLD_JOBS` and Codex's
`shell_environment_policy.set.MOLD_JOBS`, which reach each agent's tool shells
even when the agent starts with a cleaned environment. Codex CLI 0.153.4 does
not apply its top-level `env` table to tool shells, so `env.MOLD_JOBS` there
would be inert. The same was true of the compile-admission wrapper keys until
they moved to `shell_environment_policy.set`; every Codex key this role manages
now lives there. The
[Codex configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
documents `set` values as injected after exclusions, although an include
filter can still remove them, and `inherit` as `all`, `core` or `none`. It does
not state the default, so this decision assumes none. A narrower inheritance
can drop `XDG_RUNTIME_DIR`, which the supervisor's lock normalization below
makes harmless to serialization.

The user manager reads `environment.d` only when it reloads, and passes the
result only to processes it starts afterwards. The handover therefore runs
`systemctl --user daemon-reload` whenever it writes or removes an
`environment_d` file. Launchers still need a restart: Lody-launched agents
inherit the change only after `lody-daemon.service` restarts.

The alternative was a global thread cap, `-C link-arg=-Wl,--thread-count=N`, in
`RUSTFLAGS` or Cargo's global configuration. It was rejected because
`RUSTFLAGS` replaces, rather than merges with, a project's own
`build.rustflags`, and because the link argument reaches every linker, not only
mold. A project that wants a cap can still opt in through its own Cargo
configuration.

A global Cargo `[env]` entry could also carry `MOLD_JOBS` to the linkers of
clients that inherit none of the managed environments. It is deferred: the
handover's environment targets already reach every agent launcher, user service
and interactive shell, and keeping Cargo's configuration to the two wrapper
keys leaves one owner for each mechanism.

`MOLD_JOBS` serializes links only among processes that share the variable and
its lock file.
[mold 2.40.4](https://github.com/rui314/mold/blob/v2.40.4/src/jobs-unix.cc)
locks `$XDG_RUNTIME_DIR/mold-lock` when that variable is set and
`/tmp/mold-lock-<user>` when it is not, and links without any lock when it
cannot open or lock the file. Two of the owner's compilers could therefore link
concurrently despite `MOLD_JOBS=1`, if one inherited no `XDG_RUNTIME_DIR`, as
agent subprocesses with a cleaned environment can, or another value.

The admission supervisor closes that gap, because every admitted compiler, and
so every Rust link, starts from an environment it composes. For a compiler
whose environment sets `MOLD_JOBS=1`, it sets `XDG_RUNTIME_DIR` to its own
`mold_lock_dir`: the owner's runtime directory, which also holds the
supervisor's sockets. It does so on cached and direct launches alike, and
leaves every other environment untouched. It refuses to start, with the exit
status 2 of a configuration fault, when it cannot open and lock `mold-lock`
there the way mold does, whether the directory is missing or read-only or the
lock is a read-only file, a dangling symlink or anything but a regular file,
since mold would then link unserialized without saying so. The probe opens the
lock without blocking, so a FIFO in its place fails start-up instead of hanging
it. A lock that another link holds still counts as usable, and `mold_lock_dir`
must be absolute, so that the probe and every compiler resolve it alike. The
default is the directory that holds the supervisor's own sockets, so only a
mistaken `mold_lock_dir` setting can trip this. A test links real programs with
mold from callers with no, the same and another `XDG_RUNTIME_DIR` while it
holds the lock itself, and checks that every one waits.

The scope remains one user's admitted Rust links. Another user's builds, a link
run outside admission, a build started from an environment that does not
inherit the setting, or a process that unsets it can still link concurrently. A
caller that relies on its own `XDG_RUNTIME_DIR` inside `rustc` or the linker
gets the owner's instead while `MOLD_JOBS=1` is set; `env -u MOLD_JOBS` opts
such a build out.

### Admission behaviour

mold runs as a descendant of the admitted `rustc` that links the crate, so a
waiting mold holds that compiler group's slot. No circular wait is possible:
mold never requests admission, so the active link always runs to completion and
releases the lock, whether or not it holds a slot itself. The cost is
throughput. When several compiles reach their link step together, their slots
stay held while the links run one at a time, so fewer slots are available to
other compiles until the queue drains. The slots still do not account for a
link's full-CPU fan-out; this decision bounds that fan-out to one link at a
time instead.

## Consequences

- A reboot keeps `defer+madvise`, and provisioning repairs drift immediately.
  Molecule cannot write the shared host sysfs from a rootless container, so the
  scenario sets `system_thp_defrag_apply: false` and verifies the drop-in only.
- A tuned profile, or any other agent, that writes `defrag` after
  `systemd-tmpfiles-setup.service` would override the drop-in. The post-reboot
  check, `cat /sys/kernel/mm/transparent_hugepage/defrag`, detects this; record
  `tuned-adm active` alongside it where tuned is installed.
- Roll back THP by setting `system_thp_defrag: madvise` and rerunning the
  playbook. Removing the drop-in alone is not enough, because the next playbook
  run re-creates it; to leave the role's management altogether, remove the
  drop-in and write `madvise` to the control by hand.
- Hand-made interim settings must go before the first managed run. On
  the reference host, `~/.config/environment.d/61-mold-jobs.conf` and
  `~/.bashrc.d/61-mold-jobs` would keep `MOLD_JOBS=1` after the toggle is
  switched off. A hand-added Claude `env.MOLD_JOBS` or Codex
  `shell_environment_policy.set.MOLD_JOBS` would be recorded as the prior value
  and restored on give-back, and a Codex `[env]` `MOLD_JOBS` is inert. Delete
  all of them, then run the playbook.
- Disabling compile admission removes `MOLD_JOBS` with the rest of the managed
  environment. Setting `build_limits_serialize_mold_links: false` removes it
  while admission stays enabled. For one command,
  `env -u MOLD_JOBS cargo build` or any value other than `1` lifts the
  serialization. Running launchers keep their environment until restarted.

## Memory headroom assessment

These are assessments for follow-up work; this decision implements none of them.

- **zram.** Compressed swap in memory would give the host somewhere to put cold
  anonymous pages when the 3 GiB of disk swap fills, as it did during the
  incident. It costs CPU at the moment the host is busiest, and it does not
  relieve fragmentation directly. Worth trialling with `zram-generator` and a
  size of about 8-16 GiB, while measuring `pswpout` and compaction rates.
- **Larger swap.** More disk swap is cheap and lowers the chance of direct
  reclaim stalls when anonymous memory spikes. It would not have prevented the
  compaction storm on its own, since `MemFree` was about 47 GiB.
- **`vm.compaction_proactiveness`.** The default of `20` lets the kernel
  compact in the background towards a fragmentation score. Raising it, for
  example to `40`, could keep more order-9 blocks free under sustained build
  load at the cost of more background CPU. Measure `/proc/buddyinfo` and
  `compact_stall` before and after.
- **`vm.watermark_scale_factor`.** Raising it from the default `10` to, say,
  `100` to `200` wakes kswapd earlier and keeps more free memory in reserve,
  which reduces direct reclaim. It also reduces usable page cache.

Any of these would follow the `system` role's sysctl pattern and need its own
measurements under the method below.

## Acceptance evidence

### Method

1. Before closing the issue, run `sudo dmesg | grep -A40 'soft lockup'` and
   confirm that the traces sit in `compact_zone`, `isolate_migratepages` or
   zone or LRU spinlocks.
2. Provision and reboot the host. Confirm
   `cat /sys/kernel/mm/transparent_hugepage/defrag` shows `[defer+madvise]` and
   `enabled` shows `[always]`, and record `tuned-adm active` if tuned is
   installed.
3. Restart the agent launchers, including `lody-daemon.service`, after the
   playbook has reloaded the user manager. Inspect `/proc/<pid>/environ` of a
   live `ld.mold` in one cached build and one direct build, and confirm
   `MOLD_JOBS=1` in both.
4. Run four concurrent release builds of a mold-linked workspace, each with its
   own target directory, once with `MOLD_JOBS` unset and once with
   `MOLD_JOBS=1`. For each run, record link wall time, peak load sampled every
   second from `/proc/loadavg`, `compact_stall` and `compact_fail` rates over
   10-second `/proc/vmstat` windows, and the output of
   `journalctl -k -g 'soft lockup'`.

### Results

Pending. The operator records the figures here and on issue #328.

## Addendum: lowering vm.swappiness — 2026-11-30

This addendum extends the accepted policy to anonymous-page reclaim, for site
issue 427. It follows the same sysctl pattern as the inotify allowance and does
not change the THP decision above.

### Swap observation

On 19 November 2026, the reference host held 128 GB of RAM and a 4 GB swap
partition on `/dev/md0`. Swap was 95% used, 3.8 of 4 GB, while about 80 GB of
memory was available. With the kernel default `vm.swappiness=60`, the kernel
moves idle anonymous memory to swap even when free memory is ample.

Most of that memory belonged to idle language servers and tooling, which
tolerate the latency. The resident CodeGraph engine did not: about 700 MB of it
was swapped while the service ran below its `MemoryHigh` limit, and every
attached agent pays that paging cost in request latency; see site issue 420 and
the 0.21.0 upgrade in site PR 425. A nearly full swap device also leaves no
headroom for genuine memory pressure.

### Swap decision

The `system` role persists `vm.swappiness` in its own drop-in,
`/etc/sysctl.d/90-dev-env-swappiness.conf`, and applies it during provisioning
through the existing `ansible.posix.sysctl` pattern. The default is `10`, and
`system_vm_swappiness` accepts the kernel's `0`–`200` range. A separate
`system_vm_swappiness_apply` flag decides live application, so a rootless
Molecule container can verify the file without changing the host: the setting
is not namespaced, and a container write would affect every process on the
machine. A task-level assertion rejects any value that is not an integer in
range before the first write, because argument-spec type validation converts a
string for its own check and would otherwise let `-e system_vm_swappiness=20`
through.

`10` is a policy hint, not a bound. The kernel documents swappiness as the
rough relative IO cost of paging to swap against paging file-backed pages, with
`100` treating them as equally costly, and at `0` it does not initiate swap
until a zone's free and file-backed pages fall below the high watermark. The
value therefore says nothing about how much of one process may be resident, and
a low setting makes the kernel reclaim page cache instead. The per-service swap
bound for the CodeGraph engine is deliberately out of scope here and tracked in
site issue 426.

### Alternatives

- **Enlarge swap.** Considered and deferred. More swap would lower the chance
  of direct reclaim stalls when anonymous memory spikes, but it would also let
  a throttled engine stay in a paging state longer instead of fixing the
  behaviour that pages it out. This matches the larger-swap assessment above.
- **A tuned profile.** tuned is not installed on the reference host, and nothing
  in this repository manages it; adopting it would mean owning a custom
  profile, as the THP decision above already noted.
- **A per-service bound only.** A `MemoryMax` or `MemorySwapMax` on
  `codegraph-engine.service` bounds that one process but leaves every other
  resident tool exposed to the same policy. The two are complementary, not
  alternatives.

### Swap consequences

- Provisioning and every reboot keep `vm.swappiness` at `10` unless an operator
  overrides it. `sysctl.d` sorts every file by name across `/etc`, `/run`,
  `/usr/local/lib` and `/usr/lib`, and the lexicographically latest entry wins,
  so a later file or a tuned profile with a `[sysctl]` stanza can replace the
  value; the users' guide's post-reboot check detects it, and
  `tuned-adm active` should be recorded alongside.
- Lowering swappiness does not return already-swapped pages. Emptying swap is
  an operator action, taken only when memory is genuinely available.
- Roll back by setting `system_vm_swappiness: 60` and rerunning the playbook.
  Deleting the drop-in alone is not enough, because the next run re-creates it.
- The rootless scenario verifies the drop-in and a group override, not live
  application or a reboot; those remain operator checks, as for the inotify
  allowance.
