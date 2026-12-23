# ADR 011: Keep sccache in the admitted compile path

## Status

Accepted on 2026-09-27. This supersedes the `direct` initial cache mode that
[RFC: Transparent concurrent Cargo compilation limits](../rfc-concurrent-build-limits.md)
recommended; the RFC's acceptance gate for cache composition still applies.

**Update (2026-10-19):** the package this decision concerns now lives in
[leynos/buildlimits](https://github.com/leynos/buildlimits) and is installed
from there at a pinned commit; see
[ADR 0022](adr-0022-adopt-standalone-buildlimits.md). The cache-accounting
decision below is unchanged.

## Context

The RFC proposed bypassing sccache while compile admission was enabled. Its
reason was sound: an sccache client hands a cache miss to a long-lived server,
which compiles outside the client's control group, so a group could empty, and
return its admission token, while its compiler still ran. The owner has since
required that the deployed configuration keep sccache. The cost of losing the
shared compilation cache across every worktree outweighs the simplicity of the
bypass.

Experiments with sccache 0.14.0 on this estate established the facts that any
composition has to respect:

- A client that cannot reach a server starts one itself, even with
  `SCCACHE_IGNORE_SERVER_IO_ERROR=1`. The new server stays in the client's
  control group. Inside an admitted compiler scope it would keep the scope
  populated indefinitely, so the scope's token would never return.
- `SCCACHE_NO_DAEMON=1` with `SCCACHE_START_SERVER=1` runs the server in the
  foreground, so a systemd user service can own it. `SCCACHE_SERVER_UDS`
  selects a private Unix socket, and `SCCACHE_IDLE_TIMEOUT=0` keeps it alive.
- A cache-miss compilation runs as a direct child of the server process, inside
  the service's own control group. The number of such children is observable.
- Unix socket paths are limited to about 108 bytes, so the socket must live
  under `$XDG_RUNTIME_DIR`, not under a deep home or scratch path.

## Decision

Run one managed sccache server per owner as the `buildlimits-sccache.service`
user unit, on a private socket that only admitted compiler groups are told
about. The admission supervisor starts each admitted compiler group as
`sccache <compiler> <arguments>`, which is the same composition the previous
`notdeadyet` wrapper produced, so clippy-driver and other workspace wrappers
keep today's behaviour.

Token accounting follows the work, wherever it runs:

- A group whose sccache client exits normally has received the server's reply,
  so its compilation is complete. Its token returns once its scope is empty,
  which covers cache hits and misses alike.
- A group whose client is killed or cancelled may leave a compilation running
  in the server, so its emptied group enters server drain. Its token returns
  only when the server's live compilations number no more than the server-drain
  tokens that will remain after it, oldest first. Tokens of cached groups that
  are still running, or have exited normally but not yet emptied, are reserved:
  those groups return them when their scopes empty, with no further look at the
  server, so they never cover another group's work. Running compilations
  therefore never exceed held tokens, even across requester death.
- Restarting the sccache service kills its compilations with its control
  group, which releases any tokens held for them.
- When the managed server is unreachable, the supervisor starts the compiler
  directly rather than through sccache, and says so on the build's standard
  error. A client is never allowed to start a server of its own inside a scope.
  Any process left in a scope after its leader exits is terminated, which also
  removes a server started in the narrow window between the health check and
  the client's connection.
- Clients run with `SCCACHE_IGNORE_SERVER_IO_ERROR=1`, so losing the server
  mid-build falls back to compiling inside the admitted scope instead of
  failing the build.

## Consequences

- The shared compilation cache is kept. A cache hit still takes a slot for the
  duration of its lookup, which is short.
- Admission now depends on a second user service. Its unavailability degrades
  caching, not correctness: builds continue, uncached, within the limit.
- The supervisor must read the server's process table, which ties it to the
  managed unit name and to sccache's current process model. A future sccache
  that compiles in threads, or through a helper that re-parents compilers,
  would invalidate the accounting; the acceptance tests pin the model down.
- The RFC's cache-composition acceptance gate still applies: requester death,
  server restart and fallback compilation must be demonstrated before
  activation.

## Addendum — 2026-10-04

The accepted decision to keep sccache in the admitted path remains. This
addendum records the descriptor-pressure and managed-cache accounting changes
made for site issue 255. It supersedes the earlier process-count drain
assumption and the rule that restarting sccache safely clears a drain. The
original 2026-09-27 decision above is retained as the historical basis for the
cache composition.

Pinned sccache 0.14.0 source shows that accepted work can detach and wait for a
Cargo jobserver token before it spawns a compiler. Therefore `MainPID` or a
count of visible compiler children cannot establish that a live cache has no
outstanding work. That process count is diagnostic only; this evidence does not
attribute a particular historical host failure to that mechanism.

For a cached compiler group that is cancelled, disconnected, killed by signal,
or has an unknown outcome, the supervisor retains its token in `SERVER_DRAIN`
until the manager verifies that the owned cache has `MainPID=0`, is `inactive`
or `failed`, and has an empty service cgroup. Missing, malformed, or unreadable
properties remain unknown and retain the token. Manager queries use the
abstraction's public-user-bus fallback when the private socket is unavailable;
retries are bounded and repeated diagnostics are deduplicated. A failed query
surfaces operator action and never releases the token. Cancellation or signal
drains can retain slots while the supervisor remains healthy; enough retained
slots can pause new admission.

At a quiet point, after accepted work is accounted for and status confirms a
healthy supervisor with no `SERVER_DRAIN` tokens, an operator may start the
cache explicitly to resume caching:

```bash
systemctl --user start buildlimits-sccache.service
```

Do not start it during an unknown or retained drain or while the supervisor is
unhealthy. The supervisor unit's `Wants=` and `Before=` order sccache startup
after readiness, but do not stop sccache when the supervisor exits. An
accounted unhealthy runtime drain may end with supervisor status 1;
`Restart=always` may attempt a new instance. The new instance checks the old
cache before it opens the pool or listener. If the cache remains live or its
state is unknown, startup refuses with status 2 and
`RestartPreventExitStatus=2` makes the refusal sticky. There is no automatic
cache stop. Recovery requires a quiet stop of the owned cache, leaving it
stopped until the manager verifies `MainPID=0`, an inactive or failed unit, and
an empty cgroup, then explicitly starting the supervisor.
`TimeoutStopSec=infinity` prevents systemd from killing the token owner before
the work is accounted. This procedure must not interrupt active or unrelated
compiler groups.

Capacity maintenance also requires builds to remain quiescent. Confirm there
are no held tokens, queued requests, or running compiler groups; stop active
managed services in this order: sccache, then the supervisor. Replace the pool
only after no process holds the old device. Restore previously active services
in reverse order: start the supervisor first, then sccache after `READY=1` and
startup accounting. The explicit restore loop skips services that were
initially inactive, so direct-mode sccache remains stopped. A later explicit
start of an already-active sccache unit is idempotent.

Compiler-slot capacity does not bound descriptors retained by queued requests.
Issue #255 therefore treats queued-descriptor budgeting and controlled
backpressure separately from compile tokens. Launch preparation closes
unrelated inherited descriptors before relocation; validated placement uses
direct targets and at most one cycle scratch descriptor. Any temporary soft-
limit raise stays within the supervisor hard limit and preserves the caller's
limit contract. These controls make a larger `LimitNOFILE` headroom setting
tactical rather than a replacement for safe relocation or bounded queueing. The
supervisor reports bounded point-in-time descriptor and drain context without
emitting environment data or credentials. Descriptor status fields remain
provisional pending the observability decision in site issue 238. The
historical descriptor-count mismatch remains unassigned; independently
reproduced mechanisms do not establish its cause. These changes preserve the
shared Cargo cache and admission path. They do not authorize production
restarts or interrupting work during deployment; deployment requires a quiet,
accounted drain.

The detailed descriptor, queue, and drain contracts are in the
[RFC's managed cache drain and restart section][cache-drain], the issue #255
validation record (held in the site repository), and the
[developer guide](../developers-guide.md). The asynchronous jobserver-wait
boundary is visible in the pinned
[sccache 0.14.0 server source][sccache-server] and its
[command execution path][sccache-command]. The sources support conservative
accounting; they do not prove the cause of any specific host incident.

## Addendum — 2026-10-11

The accepted decision to keep sccache in the admitted path remains, as does the
2026-10-04 accounting rule: a token returns only for a service the manager
verifies stopped and empty. This addendum records the bounded recovery
transaction added for site issue 285. It supersedes only the sentence above
stating there is no automatic cache stop. The refusal to infer completion from
visible process counts is unchanged, and is what the recovery transaction
preserves.

The 2026-10-04 rule is fail-closed by construction: if the cache keeps detached
work, its tokens stay held for ever. The incident recorded in the issue and the
ExecPlan (held in the site repository) showed what that costs, so the
accounting rule was kept and the intervention built around it, not weakened:

- `cache_recovery.CacheRecovery` runs one transaction whose *calls* are
  bounded and whose *retries* are delayed; it is not a deadline. It writes the
  restart barrier, which the managed unit's `ConditionPathExists=!` honours, so
  no cache can start while its work is unaccounted; stops the cache; waits for
  the existing drain probe to account for it; then clears the barrier and
  starts the cache. It never releases a token itself. Control calls carry a
  three-second transport bound, retries back off from 30 s to 120 s, restart
  attempts give up after eight, and `build-limits-recover --wait` polls for up
  to 300 s. A stop that keeps failing is retried for ever, and the accounting
  phase waits for ever for the drain probe's proof. No deadline may release an
  unaccounted token, so nothing here ends the transaction with a token still
  held: an unfinished transaction shows as a retained token, never as a
  released one.
- The barrier is written before the stop is requested and outlives every
  failure, so an interrupted transaction leaves behind a barrier that blocks
  the cache, and a start-up that must prove the same stopped-and-empty state
  before it can clear anything.
- The stop is guarded twice, because the barrier holds the cache down but does
  not pause admission. A transaction refuses to open under a running compiler
  group or a faulted manager, and the same check runs again immediately before
  the stop is issued: a request already waiting can be granted a token while
  the transaction quiesces, and stopping the cache would kill that compile. The
  later refusal is retried like any other failed step, so the barrier stays and
  the transaction waits for the group to finish rather than interrupting it.
- The denial of composition spans the whole transaction, and ends on evidence
  rather than on a deadline. Two intervals need it, and they fail in the same
  way: between the stop request and the observed stop, and between the start
  request and the observed start. In both, the composition flag still holds the
  reading taken while the server was healthy, and the poll that would revise it
  runs on a five-second cadence that the whole stop-and-restart can fit inside.
  A group composed in either window starts a server of its own inside the
  compiler's scope, where nothing accounts for it. The transaction therefore
  denies composition from its first step, and the denial is lifted only by a
  reachability probe taken after the restart has been issued — not by the issue
  itself, which is a queued job whose acceptance says nothing about the
  service. A deadline alone would have lapsed into exactly the stale reading it
  was meant to cover.
- The supervisor binds the recovery trigger only in `sccache` mode, which is
  the only mode that owns the managed cache. A `direct` supervisor answers a
  recovery request with the `no-cache-recovery` refusal instead of running the
  transaction against a service it does not own: `direct` requires the managed
  server to be stopped, so a transaction would have nothing to coordinate and
  would only write a barrier and start a unit outside its remit.
- Nothing in the transaction treats elapsed time, idle CPU or a missing
  compiler process as evidence. The `accounting` phase holds no clock.
- A `live_work` fault may be answered automatically under the `starved` policy;
  a `manager` transport fault never is, because stopping a service whose state
  cannot be read would be a guess made by the part that is broken. The default
  remains `starved`; `manual` restricts every transaction to the operator.
- `build-limits-recover` is the operator boundary, with a fixed exit status:
  `0` complete, `1` running, blocked or faulted, `2` the supervisor could not
  be asked — whether that is a supervisor that could not be reached to open the
  transaction or one that became unreachable while `--wait` polled it. An
  unobserved outcome is never a completed recovery, because the tokens may
  still be held.

The `stopped_populated` and `manager` fault kinds keep the fail-closed
behaviour, since neither proves the detached work is gone. This addendum does
not attribute the historical incident to a specific sccache mechanism, and the
2026-10-04 evidence boundary stands.

## Addendum — 2026-12-23

The accepted decision to keep sccache in the admitted path remains, as do its
token accounting rules. This addendum records what changes with the
`buildlimits` pin `0c5490a`. Where outcomes are recorded, it supersedes the
composition `sccache <compiler> <arguments>` given above.

- With `cache_outcomes = "record"` in sccache mode, the supervisor composes
  `sccache <shim> <arguments>` for a cached request with a concrete `rustc`.
  The shim is a generated POSIX `sh` script that notes each compiler call in a
  per-request marker and then becomes the real compiler, so that each request
  can be labelled from its own evidence (leynos/buildlimits#108). A request
  that cannot be wrapped keeps the composition above and is left to the counter
  window.
- The compiler adapter resolves a rustup proxy to the toolchain's compiler
  before it asks for admission, because sccache would bypass a shim over a
  proxy. It does this in every mode.
- The outcome history moves to format version 6. Versions 1 to 5 stay
  readable.

The package's
[ADR 014](https://github.com/leynos/buildlimits/blob/0c5490aaccd5507548def0f8d5f2af1ca21f8435/docs/adrs/adr-0014-per-request-cache-outcome-labels.md)
holds the design and its evidence.

[cache-drain]: rfc-concurrent-build-limits.md#managed-cache-drain-and-restart
[sccache-server]: https://github.com/mozilla/sccache/blob/v0.14.0/src/server.rs
[sccache-command]: https://github.com/mozilla/sccache/blob/v0.14.0/src/mock_command.rs
