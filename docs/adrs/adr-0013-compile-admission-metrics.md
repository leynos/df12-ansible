# ADR 013: Emit bounded compile-admission metrics

## Status

Accepted on 2026-10-04. This records the metrics design for the
compile-admission supervisor and adapters in `python/build_limits`.

**Update (2026-10-19):** the package this decision concerns now lives in
[leynos/buildlimits](https://github.com/leynos/buildlimits) and is installed
from there at a pinned commit; see
[ADR 0022](adr-0022-adopt-standalone-buildlimits.md). The metrics design below
is unchanged, and the supervisor and adapters it describes are now those of the
external package.

## Context

The supervisor's journal messages describe individual admissions, finished
requests, refusals, launch failures and health changes. The
`build-limits-status` command reports a point-in-time snapshot. Neither gives
rates, distributions or history. Metrics are needed to understand request
outcomes, queueing, active work, cache availability, pool failures, retries and
supervisor health.

The package has a standard-library-only runtime. A separate metrics service or
dependency would add deployment and lifecycle work to the admission path.
Journal records already provide a local collection point, but labels and values
must not expose build identity or grow without bound.

## Decision

Emit structured fields as native systemd journal datagrams. The implementation
uses one lazily created, non-blocking `AF_UNIX`/`SOCK_DGRAM` socket, defaulting
to `/run/systemd/journal/socket`. Each datagram contains ASCII `KEY=value\n`
fields, with `MESSAGE=build-limits metric <event>` and `PRIORITY=6`; the
supervisor identifier is `build-limits-supervisor`, and the adapter identifier
is `build-limits-adapter`. Do not use the binary length-prefixed form or the
memfd path. Enforce an 8192-byte maximum and drop an oversized record. Emission
is best-effort: the validating emitter drops invalid fields individually,
isolates sink exceptions, and issues at most one value-free warning for the
supervisor. The adapter emits silently on failure. Use a null sink when the
journal socket is absent. Existing stderr diagnostics, heartbeats and fallback
notices remain unchanged.

Every authored field name is an uppercase ASCII name prefixed with
`BUILD_LIMITS_`. Records include `BUILD_LIMITS_SCHEMA=1`, `BUILD_LIMITS_SOURCE`
(`supervisor` or `adapter`) and `BUILD_LIMITS_EVENT`. Do not author
underscore-prefixed journal fields; journald-reserved fields are not part of
this schema.

The event catalogue is fixed:

- `supervisor_started`
- `supervisor_stopped`
- `request_queued`
- `request_admitted`
- `request_finished`
- `server_drain_released`
- `pool_failure`
- `health_changed`
- `internal_error`
- `cache_reachability`
- `cache_load_unknown`
- `adapter_finished`

Every supervisor record includes a point-in-time gauge snapshot:
`BUILD_LIMITS_QUEUED`, `BUILD_LIMITS_HELD`, `BUILD_LIMITS_RUNNING`,
`BUILD_LIMITS_DRAINING`, `BUILD_LIMITS_SERVER_DRAIN` and
`BUILD_LIMITS_CAPACITY`. Integer gauges and counters are in the inclusive range
0 through 10**12. Duration fields are finite, non-negative seconds no greater
than 10**12, rounded to three decimal places. Counter fields are capped at
10**12; booleans are not accepted as counters.

The public `Admission.counts()` seam returns a frozen, identifier-free snapshot.
`admission_state` owns the group lifecycle and gauge data; `request_state`
owns pending-request lifecycle data. These modules are shared only by the
admission supervisor and its status and metrics consumers.

The fixed vocabularies are:

- `OUTCOME`: `completed`, `failed`, `signalled`, `unknown`, `refused`,
  `cancelled`, `exec_failed`, `connect_timeout`, `supervisor_lost`,
  `interrupted`.
- `REASON`: `none`, `bad_request`, `attributes`, `unhealthy`,
  `launch_failed`, `exec_failed`, `other`.
- `CANCELLATION`: `none`, `disconnect`, `health`.
- `CACHE_PATH`: `direct`, `cached`, `direct_fallback`.
- `HEALTH`: `healthy`, `unhealthy`, `stopping`.
- `OPERATION`: `read`, `return`, `device`.
- `REACHABLE` and `LOAD_UNKNOWN`: booleans.

`WAIT_SECONDS` and `RUNTIME_SECONDS` are duration fields. The integer counters
are `CONNECTION_ATTEMPTS`, `FAILURES` and `RELEASED`. Their field names are
prefixed with `BUILD_LIMITS_` in journal records. `adapter_finished` carries
its outcome, wait and runtime durations, and connection-attempt count. Adapter
outcomes are `completed`, `refused`, `connect_timeout`, `supervisor_lost` and
`interrupted`. A received `Finished` reply is a completed exchange even when
the compiler was signalled; the supervisor reports that compiler exit class.
Request records use the outcome, reason, cancellation cause, cache path and
relevant wait or runtime duration. Each pool-failure record counts one failure
and uses the operation token; internal-error records carry the cumulative
failure count. Cache records use reachability or load-unknown booleans;
health-change records use the health token; server-drain release records use
the released count.

Never include crate names, paths, request or group identifiers, arguments,
environment, error text, usernames, process identifiers or free text in metric
fields. Map refusal reasons outside `REASON` to `other`; map unknown exit
classes to `unknown`.

Measurement boundaries follow the existing lifecycle. Supervisor wait runs from
`Pending.arrived` until `Groups.place` begins. The admitted timestamp is set at
the beginning of placement, before spawning the held process and placing the
scope; `request_admitted` is emitted only after placement succeeds. Supervisor
runtime runs from that admitted timestamp until the group empties and the
request finishes, so it includes launch and scope placement. A server-drain
tail after the group empties is excluded. A queued disconnect measures wait
from arrival to disconnect. A refusal before placement measures wait from
arrival to refusal; once placement begins, wait ends at the admitted timestamp
even if placement fails and the request is refused. Runtime still begins at
that timestamp. Adapter wait runs from invocation start to `Admitted`; adapter
runtime runs from `Admitted` to `Finished`.

`CACHE_PATH=direct_fallback` means sccache mode was configured, the request was
cacheable and the admitted group was not cached. Metrics do not detect
mid-build fallback or measure cache hits. Retry observations are limited to
adapter connection attempts, `supervisor_started` events across restarts and
`cache_load_unknown` state transitions. Metrics provide no durability or
retention guarantee.

Provide `build-limits-metrics` as a bounded `journalctl` consumer. Its query is
`journalctl --user --output=json --no-pager --since=<lookback> --lines=<cap>
BUILD_LIMITS_SCHEMA=1`,
with a one-hour default window, a 10,000-record default cap and a hard maximum
of 100,000 records. The consumer normalizes a relative window such as `1h` to
journalctl's negative lookback form, `-1h`. It aggregates counts, rates,
distributions, gauge summaries and history for the selected window; it reports
truncation when the result reaches the cap and reports query errors explicitly.
An empty readable window is distinct from an unreadable journal.

Trust supervisor records only when journald supplies
`_SYSTEMD_USER_UNIT=buildlimits-supervisor.service`. Treat adapter records as
self-reported because an adapter runs in the build's process context. Rate
limits and journal retention can lose history. Adapter records outside the user
manager may be missing on hosts where journald does not split journals for each
user.

The adapter summary helper owns only invocation timing and silent, idempotent
emission. Its signal helper owns invocation-local cancellation observation and
restores previous handlers when an invocation returns. These helpers are not
shared with supervisor instrumentation or other packages.

The consumer owns query validation, pure aggregation and command rendering in
separate package modules. Query validation strips arbitrary journal content
before aggregation; these helpers serve only the development-host command. The
journal transport requests only schema and trust fields, limits combined stdout
and stderr to 64 MiB before decoding, and enforces a 30-second deadline.
Oversized output is a query failure, never a partial or empty report. Rates use
the configured lookback duration, queue means average emitted samples, and
fallback ratios use cached plus direct-fallback admissions as denominator.

## Consequences

The supervisor and adapters can emit bounded, identifier-free observations
without a runtime dependency or an additional service. A local consumer can
derive rates and distributions from journal history while stating when the
query is truncated or unavailable. Journal policy controls how much history is
available, and adapter events have a weaker trust boundary than supervisor
events.

The schema is intentionally fixed and versioned. Adding an event, vocabulary
value or field requires updating this ADR and the consumer together. Metrics
remain best-effort and do not participate in admission, compilation or exit
status decisions.

## Addendum: Observability review disposition (2026-10-09)

For PR #256, compile-admission observability is limited to the bounded,
identifier-free native-journal metrics defined by this ADR. This accepted scope
does not add spans around adapter invocation, supervisor interaction, journal
emission or journal queries. The exception is recorded with CodeRabbit's
acceptance on site PR 256. It does not imply that metrics replace tracing.

A separate tracing design must specify the span schema, correlation and privacy
rules, consumer, transport and resource bounds, failure isolation, and a guard
against recursive telemetry when observing journal emission. It must preserve
the standard-library-only runtime and ensure telemetry cannot affect token
accounting, compiler output, exit status or signal handling. See the
[RFC decision log](../rfc-concurrent-build-limits.md) for the corresponding
scope decision.

## Addendum: Bounded descriptor-pressure observations (2026-10-09)

**Status:** Accepted design. Closure of the pressure-observability gap requires
delivery of the producer and consumer, validation, and acceptance evidence
recorded in site PR 256.

Extend schema 1 additively with two fixed events, `accept_pressure` and
`drain_progress`. Add the following fields to the existing fixed vocabulary:

- Integer snapshots: `FD_RETAINED`, `FD_BUDGET`, `FD_HIGH_WATER` and
  `QUEUED_HIGH_WATER`.
- Counters: `BUSY_RETRIES`, `DRAIN_ATTEMPTS`, `DRAIN_FAILURES` and
  `DRAIN_RECOVERIES`.
- Booleans: `FD_BUDGET_KNOWN` and `ACCEPT_PAUSED`.
- Duration: `ACCEPT_PAUSE_SECONDS`.
- `accept_pressure` fields: `ACCEPT_STATE` is `paused`, `resume_failed` or
  `resumed`; `ACCEPT_ERRNO` is `emfile`, `enfile` or `none`.
- `drain_progress` fields: `DRAIN_OPERATION` is `terminate`, `escalate`,
  `empty_check`, `accounted_cache` or `control_loop`; `DRAIN_STATE` is
  `pending`, `completed`, `failed` or `recovered`; `DRAIN_REASON` is `none`,
  `live_work`, `os_error` or `control_error`.

Add `busy` to the bounded `REASON` vocabulary. A final busy refusal retains the
existing `refused` outcome. All names retain the `BUILD_LIMITS_` prefix on the
wire. The schema remains identifier-free: do not include request or group IDs,
paths, process IDs, descriptor targets, errno numbers or free text. The
existing schema version, per-value validation, 10**12 integer cap and
three-decimal duration rounding continue to apply. Booleans are not counters.

`FD_RETAINED` counts request-owned sockets and received rights, not every open
process descriptor. `FD_BUDGET` is the effective request-retention capacity.
When its baseline is unavailable, the budget fails closed at numeric zero and
`FD_BUDGET_KNOWN` is false; this zero is an effective limit, not a measurement
that no descriptors were available. Consumers retain a present zero and false
flag. An absent `FD_BUDGET` is unavailable and is reported as `null`.
`FD_HIGH_WATER` and `QUEUED_HIGH_WATER` are process-lifetime maxima.
`FD_HIGH_WATER` resets when descriptor-budget state is constructed, and
`QUEUED_HIGH_WATER` resets when the supervisor is constructed; these normally
share the service-process lifetime. Do not reset either on an idle recheck or
budget reconfiguration, and do not present them as maxima for the selected
journal window. Metric emission does not sample `/proc`, resource limits or
descriptors.

Emit an `accept_pressure` record with `ACCEPT_STATE=paused` once when the
listener first enters the paused state; repeated pause calls while it remains
paused emit nothing. Measure `ACCEPT_PAUSE_SECONDS` monotonically from that
first pause. Emit a record for every due resume attempt: `resume_failed`
reports the measured partial elapsed time and leaves the listener paused, while
`resumed` reports the completed duration. `ACCEPT_STATE` determines which
meaning applies; `ACCEPT_PAUSED` is true for `paused` and `resume_failed`, and
false for `resumed`. Only `resumed` observations contribute to completed
pause-duration statistics; report partial observations separately. A failed
resume leaves the full episode duration unknown until a later successful
resume. Use `ACCEPT_ERRNO=none` when no errno applies.

Emit `drain_progress` with the fixed operation, state and reason vocabularies.
A populated group is pending live work, not a probe failure. Live cached work
continues the existing fault retry and does not by itself increment a probe
failure counter. An `OSError` uses `os_error`; an unknown manager or sccache
query result uses `control_error`. `recovered` means the next successful,
non-pending attempt for the same operation after a fault. A no-wait reset is
not a recovery and emits no event. `terminate` records group-termination
attempts, `escalate` records escalation attempts, and `empty_check` records
group-emptiness polls. `accounted_cache` records only a due `SERVER_DRAIN`
probe, not a no-wait reset. Recovery for this operation requires an actual
probe to verify that the service is stopped and empty. `control_loop` records
recovery attempts after a control-loop fault. Success from a terminate or
escalation control call means that call recovered; it does not prove the scope
emptied or every group healed. A control-loop recovery requires a complete
selector, dispatch and tick cycle; a fallback tick that remains pending is
progress, not recovery. Healthy polling must not emit an event on every loop
tick.

`DRAIN_ATTEMPTS`, `DRAIN_FAILURES` and `DRAIN_RECOVERIES` are cumulative
per-operation counters, reset when the supervisor instance is constructed and
saturated at 10**12. `BUSY_RETRIES` counts a fresh admission request after a
bounded busy refusal. It does not count waiting, the refusal itself or physical
socket attempts; its count resets for each adapter invocation. It remains
distinct from `CONNECTION_ATTEMPTS`.

The pressure report is an optional section shown only when pressure fields or
events are present, preserving legacy output when they are absent. Count event
occurrences in the selected window; do not sum cumulative counters as window
counts. Identify process-lifetime high-water values as such. Keep the existing
journal unit trust, raw-record cap and truncation rules unchanged. Older
consumers continue to ignore unknown events and fields; deploy producer and
consumer together when pressure reports are required.

The journal sink remains best-effort and owns explicit closure. Close it from
adapter invocation completion and the service's `finally` path. On socket
errors, detach it before closing. These lifecycle changes must not affect
admission, token ownership, compiler output, exit status or signal
reproduction. The extension does not broaden the PR #256 tracing exception or
close the tracing gap; the separate tracing design remains required.

## Addendum: Bounded serialized-link observations (2026-10-28)

**Status:** Accepted design. Delivery and acceptance evidence are recorded in
site PR 333.

Extend schema 1 additively with two fixed events, `link_serialized` and
`lock_probe_failed`. Add two fixed vocabularies:

- `LINK_MODE` is `serialized` or `unserialized`.
- `LOCK_FAULT` is `absent`, `permission`, `not_regular_file`, `filesystem` or
  `other`.

Emit `link_serialized` once per admitted group at launch composition, reporting
the environment's `MOLD_JOBS` decision: `serialized` when mold will take the
shared lock, otherwise `unserialized`. It measures the decision this supervisor
makes, not whether a link subsequently waited; lock contention inside mold is
not observable here. Emit `lock_probe_failed` only when the start-up probe
refuses the lock directory, and report only the fixed category.

The refusal's journal line keeps the lock path and the OS reason, because an
operator needs both to fix the directory. Neither may enter telemetry: the
event carries no path, errno number or free text, preserving the
identifier-free schema. The `build-limits-metrics` report adds a `links`
section that counts `link_serialized` by mode and `lock_probe_failed` by fault,
so an operator can see whether serialization is actually in force.
Lock-contention and link-wait measurements stay with the cross-process tracing
design in issue #304.

## Addendum: Gauge snapshots replace routine journal lines (2026-12-02)

**Status:** Accepted design. Upstream released it at `597111df`, and this
repository deployed it when #473 moved the package pin from `30915580` to
buildlimits `v0.1.0` (`795c0aba`). Schema 1 and the identifier-free field
vocabularies are unchanged.

The supervisor changes what it emits by default. It no longer writes a plain
journal line for each admission and each clean finish, because the metric
records already hold the wait, runtime, outcome and cache path. Failed,
signalled and unstartable compiles are still always written.
`BUILD_LIMITS_ROUTINE_LINES=1` in a supervisor drop-in restores the routine
lines at debug priority. The drop-in takes effect only after a user-manager
reload and a supervisor restart at a quiet point.

Supervisor-wide counters move to a periodic `gauges` record. It carries the
queue depth, the held, running, draining and server-drain token counts, the
capacity and the descriptor budget. The supervisor writes it at most every 30
seconds, earlier when a count moves by four or more, and once immediately
before it stops. `request_admitted` and `request_finished` keep their
request-level fields and no longer repeat the counts, and the supervisor no
longer writes `request_queued`.

The trust rule is unchanged: a supervisor record is trusted only when journald
supplies `_SYSTEMD_USER_UNIT=buildlimits-supervisor.service`, and adapter
records remain self-reported. The reader rule changes in one way. A reader that
predates `gauges` drops it as an unknown event, so every reader of
`BUILD_LIMITS_*` fields must be updated before the supervisor that emits it.
`build-limits-metrics` and the supervisor install from one package, so the role
updates them together, and the reader still accepts `request_queued` so that
earlier history remains readable. The pressure observations above read the
descriptor budget from the final `gauges` snapshot before `supervisor_stopped`.
