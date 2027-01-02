# df12.buildlimits.admission

Install the [buildlimits](https://github.com/leynos/buildlimits) compiler
adapters for one owner and run that owner's admission supervisor and managed
sccache server as systemd user services. Run the role as the owner, after
`df12.buildlimits.guildmaster` has made the owner a member of the device group.

## What it does

1. Installs the `buildlimits` distribution from its own repository, at the one
   commit named by `admission_package_rev`, as a uv tool on Python 3.14. uv
   fetches and builds that commit on the managed host, so the managed host needs
   `git` and network access to GitHub and nothing is staged from the
   controller. The install is
   `uv tool install --python 3.14 --reinstall
   --force "buildlimits @ git+<repository>@<commit>"`.
   It provides `build-limits-rustc`, `build-limits-rustdoc`,
   `build-limits-supervisor`, `build-limits-status`, `build-limits-recover`,
   `build-limits-metrics` and `build-limits-outcome-archive` in `~/.local/bin`.
   It runs only when the tool environment's receipt does not already record
   that commit and interpreter, or a console script is missing or broken, so a
   second run changes nothing. `--force` is what lets the new tool take over
   the links that the earlier vendored package left behind.
2. Writes `~/.config/buildlimits/supervisor.toml` and five user units:
   `buildlimits.slice`, `buildlimits-supervisor.service`,
   `buildlimits-sccache.service`, `buildlimits-outcome-archive.service` and
   `buildlimits-outcome-archive.timer`. The units satisfy the contract that the
   package documents for its graceful restart (see [Units](#units)). Compiler
   scopes run under `buildlimits-compilers.slice`, inside `buildlimits.slice`.
   The supervisor unit sets both `LimitNOFILE` values from
   `admission_nofile_limit`; the sccache unit keeps its inherited limits. The
   archive timer is installed disabled and is enabled only by
   `admission_cache_outcomes_archive_enabled`. When any of
   `admission_sccache_memory_high`, `admission_sccache_memory_max`,
   `admission_sccache_memory_swap_max` or `admission_sccache_oom_policy` is set
   (all are unset by default), it writes a drop-in for the sccache server and
   applies it without a restart; the first two limit its memory, the third its
   swap, and the OOM policy alone limits nothing. With all four unset it
   removes only a drop-in it wrote, and with no such drop-in it does nothing.
   systemd 258 and later write the memory limits to the running unit at a
   manager reload; systemd 257 only reports them, so the role then writes them
   with `df12.buildlimits.user_unit_memory`. Only an activating run writes or
   removes the drop-in, and a failed application withdraws it, so no later
   reload applies a limit that was not checked. A withdrawal empties the
   drop-in, makes the kernel follow and removes the file last, and the next
   activating run finishes an interrupted one. Before its first reload of the
   user manager, the role checks that the server fits a limit still waiting to
   be loaded. A requested value that another setting overrides fails the run.
   `MemoryHigh` throttles every cache-miss compile the server holds;
   `MemoryMax` kills, and the OOM policy decides what goes with the victim. In
   trials with admitted compiles and sccache 0.14.0, `stop` restarted the
   server in all five runs, and both compiles ran again locally, outside the
   bound. `continue` kept the server in all ten runs, but in two of them the
   harmless compile was killed along with the oversized one. See the users'
   guide, "Bound the sccache server's memory". A server OOM kill shows in
   `journalctl --user -u buildlimits-sccache.service`; no metric reports it yet
   ([leynos/buildlimits#192](https://github.com/leynos/buildlimits/issues/192)).
3. When activating, enables the managed sccache unit in `sccache` mode and
   starts the notifying supervisor. The supervisor accounts for any previous
   cache work before opening its pool and listener; systemd starts sccache only
   after the supervisor sends `READY=1`. Activation then verifies that the
   supervisor holds the device group, reports healthy status in the configured
   cache mode, and has the requested soft and hard open-file limits.
4. When activating, retires the earlier vendored package: its `build-limits`
   tool environment and the source tree it staged under
   `~/.local/src/build-limits`. This runs last, and only once no supervisor
   restart is pending, because an older supervisor still running from that
   environment would lose imports as it was deleted. Health checks cannot show
   which code a process runs, and a restart handler is lost when activation is
   deferred or a run is interrupted, so a run that is about to change the
   package, the configuration or a unit first writes a marker
   (`admission_restart_marker`, `~/.local/state/buildlimits/restart-pending`)
   and only a successful restart removes it. The next activating run reloads
   the user manager, because `systemctl restart` does not reread a unit changed
   by an earlier run, and restarts the supervisor gracefully while the marker
   exists, even when nothing else changed, and fails before retiring anything
   if it still does. The environment is removed as a directory and never with
   uv's own tool removal, which would delete the console-script links by the
   paths in the old receipt: six of the new package's seven scripts. With
   `admission_activate: false` the retirement is skipped, so the old
   environment stays until a run that activates.

Before it installs anything, the role checks the user manager's credentials. It
waits, within a bounded retry budget, for the manager's bus to answer, then
reads the manager's `/proc/MainPID/status` and refuses a manager that does not
hold `admission_device_group` (the filesystem GID or a supplementary group
counts; the effective GID alone does not authorize a file access). The refusal
names the automatic recovery in `df12.buildlimits.guildmaster` and, for a
standalone caller, the manual restart of `user@UID.service`. A manager that was
already running before the owner joined the group cannot pass its old
credentials to the supervisor, so this check stops the run before any unit is
installed.

Before activation, the role checks that the user manager's hard open-file limit
and the kernel's `fs.nr_open` permit the requested value. It fails with the
limiting value when systemd cannot grant it. `admission_nofile_limit` defaults
to `524288` and accepts integers from `4096` upwards. The unit requests the
same soft and hard limit, subject to systemd's user-manager ceiling and
`fs.nr_open`. The default matches the observed caller and user-manager hard
limit of `524288`. The supervisor's hard limit must accommodate caller soft
limits, or those requests are refused. Increasing the default soft limit grants
launch headroom while retaining the hard limit available to existing callers.

## Readiness and troubleshooting

Activation polls `build-limits-status --json` after starting the supervisor.
Transient startup errors can recover during the bounded wait; the defaults are
15 retries, two seconds apart. If the command still returns non-zero, the
readiness task fails and reports its command attempts, final return code,
stdout, stderr, the supervisor's systemd properties and the last 50 journal
lines. The role does not continue to process or credential checks after that
failure.

After a successful query, verification distinguishes malformed JSON, missing
`healthy` or `cache_mode` fields, unhealthy status and an unexpected cache
mode. It then checks service state and the running PID before inspecting
`/proc/PID/limits` or credentials. A stopped, restarting or vanished supervisor
receives a service-state diagnosis with its properties and journal command.
Only a running supervisor whose credentials omit `admission_device_group`
receives the device-group membership diagnosis.

If reading `/proc/PID/status` fails, the error includes the read failure,
refreshed service properties and journal tail. Use them to distinguish an
exited supervisor from a credential-file access problem.

For an exhausted status query, inspect the included service properties and
journal tail, then use `systemctl --user status` and
`journalctl --user --unit buildlimits-supervisor.service` for current detail.
For a running process that lacks the device group, group membership reaches a
process only when it starts. Running the privileged `guildmaster` role recovers
this automatically: it restarts a stale manager once, after draining the
configured user units and proving a new manager holds the group. A standalone
caller that runs this role alone must restart the owner's `user@<uid>.service`
at a quiet point, or reboot, and rerun provisioning; restarting the supervisor
alone does not help.

In `sccache` mode, the restart barrier waits for compiler work to drain, stops
the managed cache and verifies that it is stopped and empty before the
supervisor becomes ready. Systemd then starts the cache behind that readiness.
A live sccache PID alone is not a refusal; missing or malformed manager state
is not proof of an empty cache. Startup exits with status 2 if writing the
barrier, stopping the cache, completing the stop within its timeout, proving
the stopped-and-empty state, or querying the manager or cgroup fails before the
status socket opens. `RestartPreventExitStatus=2` leaves that failure down for
operator action. Inspect the user-unit status and journal, restore manager
connectivity if needed, and coordinate a quiet stop of the owned cache when the
failed barrier requires it. Leave it stopped until the supervisor verifies the
empty service and completes its drain. `TimeoutStopSec=infinity` keeps systemd
from forcing the supervisor down while cached work is unaccounted.

A changed package, configuration, supervisor unit or cache unit restarts the
supervisor through one handler that runs
`systemctl --user restart buildlimits-supervisor.service`. From the pinned
release that restart is graceful: the stopping supervisor terminates nothing,
running compiler groups finish, waiting builds stay queued and retry, and the
command returns once the new code reports `READY=1`. The restart can therefore
take as long as the longest running compile, so the handler runs asynchronously
and polls. The new supervisor's start-up stops the managed cache under the
restart barrier and starts it again behind `READY=1`, so a changed cache unit
needs no restart of its own. No quiet point is needed.

Two refusals remain, and both run before the restart: the role will not start
admission over a managed cache that is active while the supervisor is not, and
it will not switch to `direct` mode while the cache is active. Both name the
operator action. With `admission_activate: false` the role installs and
configures only; run the restart yourself when ready.

The first restart off a host that still runs a release from before the graceful
restart (buildlimits pull request 14) is that older release's own disruptive
stop. It marks admission unhealthy, so queued builds are refused, and it
terminates the running compiler groups. Pause builds, and restart only when
`build-limits-status` reports `held 0` and `no requests waiting`. Every later
upgrade needs no such care.

For a limit change, the same restart applies it: `LimitNOFILE` is part of the
supervisor unit, and a changed unit restarts the supervisor gracefully. The
user manager must still be able to grant the value (see below). If
`admission_activate: false` deferred activation, reload the units and restart
the supervisor yourself:

```bash
systemctl --user daemon-reload
systemctl --user restart buildlimits-supervisor.service
```

Check the actual service properties and process limits after activation:

```bash
systemctl --user show buildlimits-supervisor.service \
  --property=MainPID,LimitNOFILE,LimitNOFILESoft
cat /proc/$(systemctl --user show buildlimits-supervisor.service \
  --property=MainPID --value)/limits
```

The supervisor's `Max open files` soft and hard values should both match the
requested limit. Inspect `buildlimits-sccache.service` and its `MainPID` in the
same way when investigating cache-server resource needs; this role does not set
that service's limit. The increased supervisor headroom mitigates descriptor
exhaustion; it does not replace the safe descriptor lifecycle and bounded
queued-request handling implemented for site issue 255. Verify the applied
service limit and report test evidence separately; a higher limit alone is not
proof of correct descriptor ownership or bounded retention.

If the user manager's hard limit or `fs.nr_open` is below the requested value,
choose a supported limit of at least `4096` that fits both ceilings and set it
in the role configuration. Raising the manager's limit requires a separate
operator decision and a drained maintenance window; the role does not change
host-wide or user-manager limits automatically. `LimitNOFILE` uses systemd's
soft:hard syntax and is subject to user-manager restrictions; see the
[systemd.exec resource-limit documentation](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html).

The role does not point Cargo or any agent at the adapters. That handover
belongs to the site, which should use `df12.buildlimits.compiler_wrappers` so
that the previous wrapper values can be restored.

## Cache composition

With `admission_cache_mode: sccache` (the default), each admitted compiler runs
as `sccache <compiler> <arguments>` against a private server socket under
`$XDG_RUNTIME_DIR/buildlimits`. The pinned package attributes the server's
visible compiler roots to the cached groups that can still own them: a
cancelled or disconnected request whose compiler remains visible keeps its
token until attribution covers it or the manager verifies sccache stopped and
empty. Work accepted with no visible compiler root is released by attribution,
which restores capacity but is not proof that no accepted request remains;
unknown manager or cgroup state keeps the token held. An unreachable server
means uncached compilation, announced on the build's standard error. ADR 011
records the accounting decision. `direct` runs every compiler without a cache
and requires the managed server to be stopped.

## Cache-outcome retention and archiving

With `admission_cache_outcomes: record`, the role renders the package's
retention policy into `supervisor.toml`. The writer and the archive command
read the same keys:

| Setting                                           | Default             | Meaning                                                                                              |
| ------------------------------------------------- | ------------------- | ---------------------------------------------------------------------------------------------------- |
| `admission_cache_outcomes_max_age_days`           | `30`                | Oldest retained observation age in days; `0` disables age eviction                                   |
| `admission_cache_outcomes_max_bytes`              | `12582912` (12 MiB) | Logical uncompressed bytes across active, sealed and archived history; `0` disables the byte bound   |
| `admission_cache_outcomes_max_records`            | `0`                 | Explicit record cap; `0` means no cap in segmented mode and the legacy 10,000-row cap in legacy mode |
| `admission_cache_outcomes_archive_headroom_bytes` | `25165824`          | Temporary atomic-replacement space outside the retained-byte budget; at least one 12 MiB segment     |
| `admission_cache_outcomes_archive_preset`         | `6`                 | XZ preset from 0 (fastest) to 8; preset 9 needs more than the 512M service bound                     |

The byte budget counts logical uncompressed bytes, including segment headers
and row newlines. A positive budget below the package's 172-byte replacement
header is refused before anything is written; the supervisor loads the same
floor and would otherwise reject the file after the role had restarted it. An
archive contributes its sidecar's logical size, so XZ compression never moves
the boundary; physical archive bytes are reported separately. Eviction is
oldest-first: rows older than the age cutoff, then the leading rows of closed
history until the byte or record bound is met. A positive budget above one 12
MiB segment, or zero, switches the store to segmentation at the next supervisor
start. Existing history is not rewritten: new appends seal into
`cache-outcomes.sealed` before the archive command compresses them into
`cache-outcomes.archive`. The salt file and record domain are untouched, and
admission order, tokens and cache composition do not change.

The archive command is installed as `buildlimits-outcome-archive.service`
(`Type=oneshot`, running `build-limits-outcome-archive run`) and a daily,
persistent systemd user timer. The service bounds CPU (50%), I/O (idle class,
weight 10) and memory (512M), keeps state in the owner's private
`~/.local/state/buildlimits`, and writes through one non-blocking archive lock.
It never compresses the actively appended file and never restarts the
supervisor. A firing that finds the lock held, the store unsettled or the
filesystem short of headroom exits 75; the next firing retries. The role
enables the timer only after the running supervisor reports the rendered
policy, and only when recording and a segmented byte budget are configured. A
run that would change `supervisor.toml` reads the owner's user manager and
stops the timer and any running archive command first, even when activation is
deferred: the archive command reads that file directly, so an enabled timer
could otherwise apply a bound the running supervisor has not adopted. A run
that cannot reach the manager fails closed, because a live unit cannot be ruled
out; check mode reports the plan instead. Activation restarts the supervisor,
verifies the policy, then enables the timer. A host that turns
`admission_cache_outcomes_archive_enabled` off stops and disables the timer but
leaves the command available to an operator.

Deploy retention in two passes at a quiet point. First install the pin with
`admission_cache_outcomes: 'off'` and
`admission_cache_outcomes_archive_enabled: false`; the role refuses an enabled
timer without recording, and disabling it before the policy write stops a
previously enabled timer from applying a newer bound. The role also refuses a
direct recording opt-in during the install and reports the required stage in
check mode. Verify the receipt and a healthy `build-limits-status --json`, then
apply `record`, the policy and the timer together.

Report the effective policy and retained history without reading private rows:

```bash
build-limits-status --json
build-limits-outcome-archive inspect --json
build-limits-outcome-archive retain --dry-run
```

`build-limits-status` names the limits the running supervisor adopted, its
active-file record count and bytes. `inspect` reports the same policy plus
retained records, logical and physical bytes, the observed span, evictions,
unreadable or missing segments, dropped entries and corrupt segments; its
`--json` form is stable. The `build-limits-metrics --max-records` option is a
journal-query cap, and the supervisor's `attributed` and `readings` counters
are lifetime counters, not retained history. A reduced bound reaches the writer
at its next restart and closed history at the next archive or retention run; no
running process rewrites history merely because the TOML changed.

The archive headroom is a free-space check made at the start of a run, not a
reservation. A full filesystem stops the pass with the retryable status and
leaves the source recoverable. The first backlog pass is slower than steady
state; the package's benchmark measures roughly 3 MB/s of logical input at
preset 6, so the default `TimeoutStartSec=2h` covers a large backlog.

## Priority admission

By default the supervisor admits queued compiler groups in arrival order. Two
opt-in settings let gating compiles overtake queued work. A gating compile is
one that builds a procedural macro or a build script, which other crates must
wait for. See leynos/buildlimits#109 and leynos/buildlimits#121.

| Setting                         | Default | Meaning                                                                   |
| ------------------------------- | ------- | ------------------------------------------------------------------------- |
| `admission_priority`            | `off`   | `off` keeps first-in, first-out; `gating` prefers gating compiles         |
| `admission_priority_max_bypass` | `4`     | Times one request may be overtaken before it is protected, from 1 to 1000 |

While `admission_priority` is `off`, the role renders neither key, so the
configuration is byte-identical to the one an earlier release wrote and a pin
that predates the keys keeps reading it. The bound is written only when the
switch is on. The role refuses any other switch value and a bound outside 1 to
1000 before it writes the file, and it checks the bound while the switch is
`off` too. A bound given as text may have at most 19 digits, leading zeros
included.

Roll out in this order, because a package that predates the keys cannot read
them:

1. Run the role with the switch still `off`. The default
   `admission_package_rev` includes leynos/buildlimits#121; a site that
   overrides it must first move to a commit that does. On a host whose release
   predates leynos/buildlimits#14, pause builds first, because this supervisor
   restart terminates running compiles.
2. Set `admission_priority: gating` on one host at a quiet point, then run the
   role again and confirm the supervisor restarts and reports ready.

## Pinning and bumping the package

`admission_package_rev` in `defaults/main.yml` is the only place the role names
the installed commit, and `admission_package_repository` names where it comes
from. The role refuses to run unless the revision is a full 40-digit lower-case
commit, because a branch, tag or abbreviation could change under a host, and an
upper-case digit string would never match the receipt that uv writes. To adopt
a newer buildlimits release:

1. Choose the commit on `main` in leynos/buildlimits and read its release notes
   and migration notes for unit-file or configuration changes.
2. Replace the value of `admission_package_rev` and nothing else.
3. Run the role as described in the users' guide. The changed pin reinstalls the
   package and restarts the supervisor gracefully.

The role records only through the pin it has already installed and restarted,
so the first upgrade to a recording-capable pin and every later pin bump need
the same staged pass: leave `admission_cache_outcomes: 'off'` until the new
package and journal readers are installed and verified, then opt in with
`record` at a quiet point. Recording requires `admission_cache_mode: sccache`
and a supported sccache server; it does not change admission policy. A pin bump
that introduces retention keys follows that same staging: the recording-off
pass omits every retention key, so a package that predates them still parses
the TOML, and the opt-in pass renders the policy and enables the timer only
after the new supervisor has verified. For a deliberate downgrade to a package
predating the keys, set `admission_cache_outcomes: ''` so the role omits both
the recorder and its retention settings.

A host may override `admission_package_rev` in its own variables to pin a
different commit; the role treats any commit the same way.

## Units

The supervisor and managed-cache units satisfy the contract that buildlimits
documents under "Units the restart relies on" in its users' guide, and
`tests/test_buildlimits_unit_contract.py` renders the templates to pin it:

- `buildlimits-supervisor.service` sets `Type=notify` and `NotifyAccess=main`,
  so `systemctl restart` returns when the new supervisor is ready;
  `Restart=always` with `RestartPreventExitStatus=2`, so only a start-up that
  needs an operator stays down; `TimeoutStopSec=infinity`, so systemd never
  kills a supervisor that is waiting for running groups; and `KillMode=mixed`,
  so a graceful stop sends `SIGTERM` to the main process only and not to a
  helper (`busctl`) that is placing a new compiler group into its scope, which
  the default `control-group` mode would signal and so lose the compile.
  Running groups live in their own scopes and are unaffected either way. It has
  no `ExecReload`.
- `buildlimits-sccache.service` carries
  `ConditionPathExists=!%t/buildlimits/cache-recovery`, the restart barrier.
- Neither unit carries `PartOf=`, `BindsTo=` or `Requires=` on the other. The
  supervisor wants and orders itself before the cache, and the cache is ordered
  after it, so restarting the supervisor never stops or restarts the cache by
  dependency.

Their `Documentation=` lines point at the package's users' guide at the pinned
commit.

The archive service and timer are separate from that restart contract. The
service is a oneshot ordered after the supervisor but not bound to it, and the
timer owns no restart path; a firing only invokes the package's maintenance
command under its own lock.

`admission_cache_recovery` chooses how a cache that retains such detached work
is recovered. `starved` (the default) also opens a recovery transaction when a
queued request cannot make progress; `manual` recovers only when an operator
runs `build-limits-recover`. Either way the transaction writes the restart
barrier (%t/buildlimits/cache-recovery), stops the managed server, waits until
no token still depends on its accounting, then removes the barrier and starts
the server. The repository's users' guide documents the operator procedure.

## Variables

| Variable                                             | Default                         | Meaning                                                                    |
| ---------------------------------------------------- | ------------------------------- | -------------------------------------------------------------------------- |
| `admission_package_repository`                       | leynos/buildlimits on GitHub    | Where the package is installed from                                        |
| `admission_package_rev`                              | see `defaults/main.yml`         | The full commit to install; the role's one pin                             |
| `admission_python`                                   | `3.14`                          | Python version of the tool environment                                     |
| `admission_device`                                   | `/dev/guild`                    | The token device                                                           |
| `admission_slots`                                    | `2`                             | Capacity reported by `build-limits-status`                                 |
| `admission_cancel_grace_seconds`                     | `10`                            | `SIGTERM` to `SIGKILL` for a terminated group                              |
| `admission_drain_timeout_seconds`                    | `120`                           | Longest wait for old groups at start-up                                    |
| `admission_compilers_slice`                          | `buildlimits-compilers.slice`   | Slice holding the compiler scopes                                          |
| `admission_cache_mode`                               | `sccache`                       | `sccache` or `direct`                                                      |
| `admission_cache_recovery`                           | `starved`                       | `starved` or `manual` recovery of a retained cache                         |
| `admission_cache_outcomes`                           | `off`                           | `record` collects observational sccache outcomes                           |
| `admission_priority`                                 | `off`                           | `gating` lets gating compiles overtake queued work                         |
| `admission_priority_max_bypass`                      | `4`                             | Overtakes allowed per request before protection; 1 to 1000                 |
| `admission_cache_outcomes_max_age_days`              | `30`                            | Oldest retained outcome age in days; `0` disables age eviction             |
| `admission_cache_outcomes_max_bytes`                 | `12582912`                      | Logical uncompressed bytes retained across history; `0` disables the bound |
| `admission_cache_outcomes_max_records`               | `0`                             | Record cap; `0` means no cap in segmented mode                             |
| `admission_cache_outcomes_archive_headroom_bytes`    | `25165824`                      | Temporary archive replacement headroom outside the retained budget         |
| `admission_cache_outcomes_archive_preset`            | `6`                             | XZ preset from 0 to 8; preset 9 needs more than the 512M service bound     |
| `admission_cache_outcomes_archive_enabled`           | `false`                         | Install, enable and start the archive oneshot and daily timer              |
| `admission_cache_outcomes_archive_memory_max`        | `512M`                          | systemd memory bound for one archive firing                                |
| `admission_cache_outcomes_archive_cpu_quota`         | `50%`                           | systemd CPU bound for one archive firing                                   |
| `admission_cache_outcomes_archive_io_weight`         | `10`                            | systemd IOWeight for one archive firing                                    |
| `admission_cache_outcomes_archive_timeout_start_sec` | `2h`                            | systemd start timeout for one archive firing                               |
| `admission_cache_outcomes_archive_on_calendar`       | `daily`                         | systemd calendar expression for the archive timer                          |
| `admission_sccache`                                  | `~/.cargo/bin/sccache`          | The sccache executable                                                     |
| `admission_sccache_dir`                              | `~/.cache/sccache`              | The managed server's cache                                                 |
| `admission_sccache_cache_size`                       | `120G`                          | The managed server's size limit                                            |
| `admission_nofile_limit`                             | `524288`                        | Supervisor soft and hard open-file limits; minimum `4096`                  |
| `admission_activate`                                 | `true`                          | Start and verify the services                                              |
| `admission_status_retries`                           | `15`                            | Retries while waiting for a successful status query                        |
| `admission_status_delay`                             | `2`                             | Seconds between status-query retries                                       |
| `admission_device_group`                             | `guild`                         | Group the user manager and supervisor must hold                            |
| `admission_manager_ready_retries`                    | `15`                            | Retries while waiting for the manager to answer                            |
| `admission_manager_ready_delay`                      | `2`                             | Seconds between user-manager readiness retries                             |
| `admission_manager_ready_timeout`                    | `10`                            | Seconds each readiness probe may take                                      |
| `admission_supervisor_status_path`                   | `/proc/<supervisor pid>/status` | Supervisor credentials read by verification                                |

_Table 1: Role variables; `meta/argument_specs.yml` holds the full contract._

## Operator actions

- Group membership reaches a process only when it starts. The privileged
  `guildmaster` role restarts a stale user manager automatically; a standalone
  caller must restart it at a quiet point
  (`sudo systemctl restart user@UID.service`), or reboot, and run the playbook
  again. The role's preflight fails with this instruction before it installs
  anything, and verification repeats it for a running supervisor that lacks the
  group.
- `build-limits-status` shows the capacity, held tokens, waiting requests,
  and running groups. Its summary also shows the supervisor's current open
  descriptor count and effective soft and hard limits. A failed descriptor
  sample is shown as `unavailable (errno N)`.
- A readiness failure includes the last status command output, service state
  and a bounded journal tail. A service-state failure means the supervisor is
  not running; it is distinct from a running process that lacks the device
  group. Malformed, incomplete, unhealthy and unexpected-mode status documents
  each have their own diagnosis.
- `journalctl --user --unit buildlimits-supervisor.service` shows admissions
  and their outcomes.

## Tests

The `rocky10-manager-refresh` scenario drives the real user-manager lifecycle
through the privileged `guildmaster` client entry point and this role: it
starts a lingering manager before the group grant, requires one replacement
that both the new manager and the supervisor hold the group from, requires a
second unchanged run to restart nothing, and recreates stale credentials after
installation to require recovery, enabled-unit restoration and termination of a
transient unit in `buildlimits.slice`.

The `rocky10` Molecule scenario runs the role as a lingering owner in a systemd
container. A FIFO primed with two tokens stands in for `/dev/guild`, and a fake
sccache has the real server's process model. It seeds the earlier vendored
package's tool environment, staged source and a stale console script, then
checks that the role installs the pinned commit with the real uv, retires the
old environment without losing the new console scripts, and is idempotent on a
second run. It checks a cached compile running in the managed server, an
uncached compile running in an admitted scope with the fallback announced, the
return of every token, and the refusal of a supervisor that lacks the device
group.

At the end, a nested play configures a missing device, queues the restarting
supervisor without waiting for `READY=1`, and runs the production verification
tasks. It requires the bounded readiness query to fail with the status command,
service and journal diagnostics, then reapplies the scenario settings and
checks that the supervisor recovers. The role harness covers exhausted and
transient status retries, malformed and incomplete JSON, unhealthy and
mismatched status, process exit and group membership through real Ansible
events.

The scenario also upgrades in place. It installs an earlier buildlimits commit
that predates the graceful restart, then runs the role with the pinned commit
while the services are active, and requires the handler to restart the
supervisor onto the new commit and the cache to return behind it. A second
upgrade starts from the first graceful release with one build holding the only
admission slot and another queued. It releases the running build only after the
production handler begins stopping the supervisor, then requires both builds to
finish and admission to return healthy.

The role-harness tests in `tests/test_admission_package_install_role.py` cover
the install decisions against a stand-in uv: a fresh host, an unchanged rerun,
a new commit, a new interpreter, a missing or broken console script, check
mode, an unpinned source, unreadable receipts, and the scope and order of the
retirement. The handler harness checks that a failed restart retains the
pending marker and legacy environment until a successful, verified retry.
