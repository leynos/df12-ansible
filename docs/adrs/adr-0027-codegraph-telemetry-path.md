# ADR 0027: Observe CodeGraph through journal records and node_exporter

## Status

Accepted on 2026-11-30. The repository owner chose this monitoring path for
site issues 184 (daemon lifecycle) and 354 (dedicated engine and Lody storage
boundaries). It is delivered in two changes: the path and the lifecycle signals
for site issue 184 first, and the site issue 354 signals second. The
host-monitoring proposal remains Proposed; this ADR authorizes only the loopback
`node_exporter`, the sampler and the alert rule file, not Prometheus, Grafana
or Gatus.

## Context

[ADR 008](adr-0008-codegraph-resident-daemon.md) records the resident engine and
[ADR 016](adr-0016-codegraph-dedicated-user.md) moves it to the system unit
`codegraph-engine.service` under the dedicated `codegraph` user. Site issue
184's text predates ADR 016 and names the retired user unit
`codegraph-daemon.service`; every signal below describes the system unit. The
repository has no monitoring path: compile admission emits bounded journal
records ([ADR 013](adr-0013-compile-admission-metrics.md)) that only a local
command reads, and the liveness check
([ADR 008](adr-0008-codegraph-resident-daemon.md), 2026-11-21 addendum) writes
one diagnostic line per run.

The decision must work without assuming that Prometheus exists, must not turn a
free-form diagnostic into a metric label, must not consume inotify capacity or
restart anything, and must say so when it could not measure something.

## Decision

Use journal records plus `node_exporter`.

1. CodeGraph components emit bounded, schema-checked records as native systemd
   journal datagrams.
2. A Python sampler, run by a root `oneshot` service on a timer, reads systemd
   unit properties, cgroup files, `/proc` and the journal, and publishes
   Prometheus text-format metrics atomically into `node_exporter`'s textfile
   directory.
3. A loopback-only `node_exporter` serves that file, installed by the
   site-local role `node_exporter`.
4. Prometheus alerting rules ship as a file validated by `promtool`. They are
   not evaluated until the future Prometheus exists.

### Journal records

The form follows ADR 013: native datagrams of ASCII `KEY=value` lines to
`/run/systemd/journal/socket`, no binary framing, a hard 8192-byte cap,
best-effort delivery, and silence on failure. Emission never raises, blocks or
alters the caller's decision or exit status.

- Every authored field is `CODEGRAPH_`-prefixed and uppercase, apart from
  `MESSAGE`, `PRIORITY` and `SYSLOG_IDENTIFIER`. `MESSAGE` is fixed text of the
  form `codegraph telemetry <event>` and carries no data.
- Every record carries `CODEGRAPH_SCHEMA=1`, `CODEGRAPH_SOURCE` and
  `CODEGRAPH_EVENT`. The source and event catalogue and every field's closed
  vocabulary or numeric range live in one module, the shared
  `codegraph_telemetry.schema`. The emitter validates against it before
  sending, and the sampler's decoder validates against it after reading, so a
  forged value cannot reach a label.
- Integer fields are in 0 to 10**12 and are never booleans. Durations are
  finite seconds rounded to three decimal places.
- A field value outside its vocabulary drops that field only. An unknown event,
  or a source that may not emit the event, drops the record.

### Restricted telemetry and operator diagnostics

Two kinds of output exist and must stay separate:

- **Restricted telemetry** is the `CODEGRAPH_` fields. They carry tokens from
  fixed vocabularies, bounded counters and bounded durations, and nothing else.
  They never carry a path, a process identifier, a user name, a credential, a
  request or response payload, an environment value or free-form error text.
  They are the only fields that may become metric labels, and every label's
  value set is declared and tested.
- **Operator diagnostics** are each component's existing messages: the
  launcher's stderr refusals, the liveness check's `outcome=...` line, Ansible
  task output and systemd's own records. They may name a path, a PID or an
  operating system error, because an operator needs them to act. Nothing reads
  them as telemetry, and no metric is derived from their text.

The decoder is the enforcement point: a restricted field that is absent from
the schema, or whose value is off-schema, is discarded however it was written.

### Trust

journald supplies the sender's `_UID` and `_SYSTEMD_UNIT`, which a sender
cannot set. The sampler counts a `liveness` record only from root in
`codegraph-engine-liveness.service`, a `provisioning` record only from root,
and a systemd job record about the engine only when `_PID=1` and `UNIT` names
the engine unit. Anything else is counted as `untrusted` in
`codegraph_telemetry_records_rejected_total` and never moves a metric. Records
from the owner's launcher are self-reported by a process in the agent's own
context and are documented as such, as ADR 013 documents its adapters: the
sampler counts a `launcher` record only from the owner's UID, which the role
passes with `--owner-uid`, and the owner's session can write any record the
schema allows. Launcher metrics are therefore diagnostics, not proof about the
engine.

### Sampler

- **Placement.** `codegraph-telemetry-sampler.service` is a root `oneshot`
  started by `codegraph-telemetry-sampler.timer` (every minute), hardened like
  `codegraph-engine-liveness.service`: `NoNewPrivileges`,
  `ProtectSystem=strict` with only the state and textfile directories writable,
  `ProtectHome`, `PrivateTmp`, `PrivateDevices`, `PrivateNetwork`, `AF_UNIX`
  only, and a bounding set limited to `CAP_DAC_READ_SEARCH` and
  `CAP_SYS_PTRACE`. The second is what the kernel requires to read another UID's
  `/proc/<pid>/fdinfo` (the watch count) and PID 1's mount table; the sampler
  never attaches to, signals or modifies a process. It is bounded in memory
  (`MemoryMax=`), tasks, run time and CPU, and reads at most 2000 journal
  entries or 8 MiB per run.
- **Persistence.** Counters, the journal cursor and the latest timestamps live
  in `/var/lib/codegraph-telemetry/state.json`, written atomically, so counters
  are monotonic across runs and reboots. The state is saved before the textfile
  is published, so a crash republishes totals rather than counting entries
  twice. A damaged state restarts the counters from zero, which Prometheus
  reads as an ordinary counter reset, and the run reports
  `codegraph_telemetry_state_reset 1`.
- **Journal reading.** One bounded `journalctl --output=json` query after the
  cursor selects `CODEGRAPH_SCHEMA=1` records and systemd's PID 1 records for
  the engine unit. A run that hits its bound stops, advances the cursor and
  reports a backlog that later runs drain. Records vacuumed before the sampler
  reads them are not counted; at a one-minute interval that needs a journal
  vacuum during the gap.
- **Publication.** The sampler writes a temporary file in the textfile
  directory (a name that does not end in `.prom`), flushes and syncs it, then
  renames it over `codegraph.prom` and syncs the directory.

### Staleness and incompleteness

The textfile collector attaches no sample timestamps, so a stalled sampler
would leave stale values that look current. The sampler therefore exports its
own `codegraph_telemetry_last_run_timestamp_seconds`, and `node_exporter`
exports `node_textfile_mtime_seconds` for the file. An alert compares either
against the clock. Neither replaces the other: the first proves the sampler's
clock, the second proves the file was written.

A measurement that could not be made is absent, never zero:

- `codegraph_telemetry_section_available{section}` is 1 when the section
  (`systemd`, `journal`, `cgroup`, `inotify` and, when shared Lody storage is
  enabled, `storage`) was measured in this run.
- `codegraph_telemetry_complete` is 1 only when every section was measured and
  the journal was read to its end.
- A gauge whose source was unreadable is omitted from the file. Counters come
  from the persisted state and stay present, because a counter that vanished
  and returned would look like a reset.

### node_exporter provisioning

The `node_exporter` role installs a pinned upstream release archive and checks
its SHA-256 before it extracts anything, following the repository's pinned
binary pattern (the `shellcheck` role), rather than the EPEL package.

EPEL 10 does carry `node-exporter` (1.13.1-2.el10_3 on 2026-11-30), and the
`packages` role already enables EPEL. The role does not use it because the
package's unit runs as the shared `prometheus` account that the future
Prometheus would also use, carries no sandboxing and, with its default empty
arguments, listens on every interface; and its version moves with EPEL's
updates, which this repository cannot pin. Replacing the unit would leave only
the binary, which a pinned archive supplies with a checksum. A pinned archive
keeps the version, the checksum, the user, the listen address and the hardening
in one reviewed place.

The role creates the system user `node_exporter` (no login, no home), the
versioned install directory, the textfile directory, and a hardened
`node_exporter.service` with `--web.listen-address=127.0.0.1:9100` and the
textfile collector enabled. It adds no network exposure, no TLS or basic-auth
secret, and no firewall change.

### Alert rules

`codegraph.rules.yml` is a Prometheus rule file installed under
`/etc/prometheus/rules.d/` for the future Prometheus. Nothing evaluates it
today. The repository validates it with `promtool check rules` and
`promtool test rules` from a pinned Prometheus release fetched by a Makefile
target, and with structural tests that require every alert to carry a severity,
a summary and a runbook reference. Each alert's operator response is in the
users' guide.

### Reuse by other issues

- Site issue 290 owns inotify instances and descriptor usage. It reuses the
  schema, the sampler's state and publication, and the section-availability
  convention; it adds sections and families, and does not change this ADR's
  trust model.
- the future Prometheus scrapes `127.0.0.1:9100` and loads the rule file. Its
  health bridge and Gatus checks stay separate from this path.

## Lifecycle signals (site issue 184)

All series describe `codegraph-engine.service`. Label values are the complete
sets below.

| Metric                                                     | Type    | Labels                                                                                                                               | Source                          |
| ---------------------------------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------- |
| `codegraph_engine_state_transitions_total`                 | counter | `transition`: `started`, `stopped`, `failed`, `restart_scheduled`                                                                    | systemd job records             |
| `codegraph_engine_starts_total`                            | counter | none                                                                                                                                 | systemd job records             |
| `codegraph_engine_restarts_total`                          | counter | `reason`: `liveness_check`, `automatic`, `provisioning`, `other`                                                                     | systemd and telemetry records   |
| `codegraph_engine_failures_total`                          | counter | `result`: `exit_code`, `signal`, `core_dump`, `timeout`, `watchdog`, `oom_kill`, `resources`, `start_limit_hit`, `protocol`, `other` | systemd failure records         |
| `codegraph_engine_liveness_runs_total`                     | counter | `outcome`: `healthy`, `skipped`, `restarted`, `restart_suppressed`, `restart_failed`                                                 | liveness records                |
| `codegraph_engine_probe_failures_total`                    | counter | `category`: `socket_unavailable`, `initialize_timeout`, `disconnected`, `invalid_response`, `other`                                  | liveness records                |
| `codegraph_engine_liveness_skips_total`                    | counter | `reason`: `state_unavailable`, `engine_inactive`, `engine_restarted`, `startup_grace`                                                | liveness records                |
| `codegraph_engine_active`                                  | gauge   | none                                                                                                                                 | `systemctl show`                |
| `codegraph_engine_state`                                   | gauge   | `state`: the eight systemd `ActiveState` values                                                                                      | `systemctl show`                |
| `codegraph_engine_systemd_restarts`                        | gauge   | none                                                                                                                                 | `NRestarts`                     |
| `codegraph_engine_active_enter_timestamp_seconds`          | gauge   | none                                                                                                                                 | `ActiveEnterTimestampMonotonic` |
| `codegraph_engine_liveness_last_run_timestamp_seconds`     | gauge   | none                                                                                                                                 | liveness records                |
| `codegraph_engine_liveness_last_healthy_timestamp_seconds` | gauge   | none                                                                                                                                 | liveness records                |

_Table 1: Engine lifecycle metrics and their fixed label vocabularies._

Restart attribution. systemd reports that the unit started, but not why. The
liveness check emits an `engine_restart` record immediately before it runs
`systemctl try-restart`, and the role emits one immediately before it restarts
or starts the engine. The sampler attributes the next start within 120 seconds
to that cause, and a `restart_scheduled` record from systemd (the automatic
`Restart=always` path) attributes the next start to `automatic`. A start with
no cause in that window is `other`, which includes host boot and operator
action. Each start has exactly one reason, so the reasons sum to
`codegraph_engine_starts_total`. Intentional restarts are `liveness_check` plus
`provisioning`.

The sampler's own health series are `codegraph_telemetry_schema_version`,
`codegraph_telemetry_last_run_timestamp_seconds`,
`codegraph_telemetry_run_duration_seconds`, `codegraph_telemetry_complete`,
`codegraph_telemetry_section_available` (label `section`),
`codegraph_telemetry_journal_backlog`, `codegraph_telemetry_state_reset` and
`codegraph_telemetry_records_rejected_total{reason}` with `reason` of `invalid`
or `untrusted`.

## Engine resource, launcher and storage signals (site issue 354)

The second change adds the signals that site issue 354 asks for. Resource
series are measured by the sampler from the kernel on every run; launcher and
migration series come from journal records.

| Metric                                       | Type    | Labels                                                                     | Source                                                |
| -------------------------------------------- | ------- | -------------------------------------------------------------------------- | ----------------------------------------------------- |
| `codegraph_engine_memory_current_bytes`      | gauge   | none                                                                       | cgroup `memory.current`                               |
| `codegraph_engine_memory_swap_current_bytes` | gauge   | none                                                                       | cgroup `memory.swap.current`                          |
| `codegraph_engine_memory_limit_set`          | gauge   | `limit`: `high`, `max`, `swap_max`                                         | cgroup `memory.high`, `memory.max`, `memory.swap.max` |
| `codegraph_engine_memory_limit_bytes`        | gauge   | `limit`: as above, only for a limit that is set                            | the same files                                        |
| `codegraph_engine_memory_events_total`       | counter | `event`: `low`, `high`, `max`, `oom`, `oom_kill`                           | cgroup `memory.events`                                |
| `codegraph_inotify_user_watches`             | gauge   | none                                                                       | `inotify wd:` lines in `/proc/<pid>/fdinfo`           |
| `codegraph_inotify_user_watches_limit`       | gauge   | none                                                                       | `fs.inotify.max_user_watches`                         |
| `codegraph_inotify_scan_complete`            | gauge   | none                                                                       | the scan's own completeness                           |
| `codegraph_lody_storage_mounted`             | gauge   | none                                                                       | `/proc/1/mountinfo`                                   |
| `codegraph_launcher_launches_total`          | counter | `result`: `attached`, `refused`                                            | `launcher_run` records                                |
| `codegraph_launcher_refusals_total`          | counter | `category`: the thirteen launcher diagnostic categories                    | `launcher_run` records                                |
| `codegraph_launcher_disconnects_total`       | counter | none                                                                       | `launcher_disconnect` records                         |
| `codegraph_phase_runs_total`                 | counter | `phase`: `workspace`, `socket`, `attach`, `quiesce`, `copy`, `permissions` | `launcher_run`, `storage_phase` records               |
| `codegraph_phase_seconds_total`              | counter | `phase`: as above                                                          | the same records                                      |
| `codegraph_phase_last_seconds`               | gauge   | `phase`: as above, once observed                                           | the same records                                      |

_Table 2: Resource, launcher and migration metrics._

- **Observation only.** Site issue 426 owns the engine's `MemoryHigh=`,
  `MemoryMax=` and swap limits. The sampler reports what the cgroup carries. A
  limit the cgroup reports as `max` is `limit_set 0` with no byte series, never
  zero. `memory.events` is the kernel's own counter and restarts when systemd
  recreates the cgroup, which Prometheus reads as a counter reset. A stopped
  engine has no cgroup, so its memory series are absent and the `cgroup`
  section is 0.
- **Inotify watches, not instances.** The kernel charges watches to the real UID
  that created the instance, so the sampler counts the engine user's. Site
  issue 290 owns instances and descriptors (`fs.inotify.max_user_instances`);
  it should add its reader and families beside these and reuse the state, the
  publication and the section convention. The scan is bounded by time (10
  seconds) and descriptors (262144) and reports `inotify_scan_complete` 0 when
  a bound is hit or a descriptor is unreadable, because the count is then a
  lower bound. CodeGraph 0.21.0 and 0.20.1 both place a watch on every excluded
  directory (site issue 327), so the figure follows the tree, not only the
  index.
- **Storage.** `lody-daemon.service` is a user unit with
  `AssertPathIsMountPoint=` and `BindsTo=` on the mount unit, so the root
  sampler cannot reach its manager without more privilege than it should hold.
  The signal is therefore the mount the guard depends on, read from PID 1's
  mount table because the sampler's own namespace hides `/home`. The guard's
  own refusal is a unit diagnostic, which no metric is derived from. An
  unreadable table omits the gauge: it is never reported as a lost mount.
- **Launcher.** The launcher emits one `launcher_run` record per launch, with
  the result, the refusal category and the duration of each phase it reached
  (`workspace`, `socket`, `attach`), and one `launcher_disconnect` record if an
  attached session later loses the engine. The category is the diagnostic's
  bracketed name with its `codegraph-mcp-` prefix removed; the diagnostic's own
  text, which may name a path, never reaches a record. `launcher_unavailable`
  cannot be recorded, because it means the launcher's modules, including the
  emitter, are missing. A phase that ends in a refusal is timed too.
- **Migration phases.** The role times the Lody storage migration as `quiesce`,
  `copy` and `permissions` with one `storage_phase` record each, sent as root
  by the installed emit command. They exist for the run that migrates and a
  migration that fails part-way records only the phases it finished.
- **Alerts.** `CodeGraphInotifyWatchesNearLimit` (over 90% of the limit for 10
  minutes), `CodeGraphLodyStorageUnmounted` (5 minutes),
  `CodeGraphEngineRepeatedRestarts` (three non-provisioning restarts in an
  hour) and `CodeGraphEngineOutOfMemory` (an `oom` or `oom_kill` event in 15
  minutes). Each runbook in the users' guide gives the detection query and the
  recovery steps.

## Alternatives considered

- **Install the EPEL `node-exporter` package.** Rejected for the reasons under
  node_exporter provisioning.
- **An in-process Prometheus exporter in each component.** Rejected: the
  launcher is a short-lived process per agent session, the liveness check is a
  `oneshot`, and a listener in either would add a port, a lifecycle and a
  failure mode to components that must stay simple.
- **Pushgateway or a remote-write agent.** Rejected: it assumes a backend that
  the proposal has not authorized, and a pushed sample outlives its producer.
- **Journal records only, read by a local command.** This is ADR 013's design
  for compile admission. It gives no rates, alerts or history to a future
  Prometheus, which is what site issue 184 asks for.
- **OpenTelemetry.** Rejected: it adds a runtime dependency and a collector with
  no backend to receive the data.

## Consequences

- One schema, emitter, decoder, sampler and publisher serve site issue 184,
  site issue 354 and later site issue 290. Adding an event, field or vocabulary
  value requires updating the schema, this ADR, the users' guide and the tests
  together.
- The emitter and decoder are one source tree, `files/codegraph_telemetry/`,
  which the role copies into each consumer's install directory: root-owned for
  the liveness check and the sampler, owner-owned beside the launcher. The
  copies are made by one shared task file, and a role test requires the
  installed file lists to match the source directories.
- The repository gains a loopback listener on port 9100 and one pinned binary.
- Alerts do nothing until Prometheus exists. Until then an operator reads the
  same series with `curl http://127.0.0.1:9100/metrics`.
- Observation only: nothing here restarts, stops or reconfigures CodeGraph, Lody
  or compile admission. The one restart the liveness check already makes is
  unchanged.
