# Migrating to 0.2.0: build-limits cache recovery

> **Superseded in part.** Attributed drain release changes when the `starved`
> policy acts: the supervisor now returns a cancelled cached group's token
> without stopping the cache, and `starved` now also opens a transaction for a
> retained drain that has held a token for 300 seconds without a break while a
> request waits. The zero-root trigger described below still applies when no
> cached group is moving. Statements below that every retained drain needs
> recovery describe the release before attribution. Attribution may now return
> a token without a transaction, under either policy. See the
> [attributed release decision](rfc-concurrent-build-limits.md#2026-12-02-return-cached-group-drain-tokens-by-attribution).

## What changed

An interrupted cached compilation can leave accepted work inside the managed
sccache server after its compiler scope has emptied. Before attribution,
admission held the token until the drain probe verified the service stopped and
empty, so that server starved every other build until something released it.
This release adds the intervention that does so, and the configuration that
decides when it runs unattended.

`build-limits-recover` asks the running supervisor to stop the managed cache
under a restart barrier, wait for the accounting, and then clear the barrier
and start the cache again. It never releases a token itself: the existing drain
probe remains the only authority that does. It releases by attribution against
the live server's work, or, after a transaction, on the verified
stopped-and-empty snapshot the transaction asked for. Elapsed time, idle CPU
and a missing compiler process are not proof of completion.

Two supervisor configuration keys are added to
`~/.config/buildlimits/supervisor.toml`:

- `cache_recovery` chooses the policy. `starved` (the default) also opens a
  transaction without an operator, and only when a waiting request is blocked
  by live cache work whose diagnostic recorded zero visible compiler roots (or,
  since attribution, by a stale drain: see the notice above); `manual` opens
  one only on `build-limits-recover`.
- `recovery_marker` sets the restart barrier path. It defaults to
  `$XDG_RUNTIME_DIR/buildlimits/cache-recovery`.

The managed cache unit gains a `ConditionPathExists=!` condition on that
default path, so while the barrier exists a cache whose work is not yet
accounted for cannot come back through an ordinary start or a restart. The
default path lives under `$XDG_RUNTIME_DIR`, which does not survive a reboot,
so the condition cannot be what blocks a start after one: a boot is protected
by the supervisor's start-up accounting instead, which proves the prior cache
stopped and empty before the barrier becomes obsolete and is cleared.

Recovery also becomes visible in telemetry: the `cache_recovery` event now
carries a bounded `phase` field (`idle`, `quiescing`, `stopping`, `accounting`,
`restarting`) alongside the admission gauges, so a transaction that is stuck
can be seen in the journal rather than inferred from held tokens. See
[ADR 013](adrs/adr-0013-compile-admission-metrics.md) for the field
vocabularies.

## Who is affected

Managed hosts whose `cache_mode` is `sccache`, which is the role default. On
those hosts the supervisor may now stop and restart
`buildlimits-sccache.service` on its own, and the unit will refuse to start
while a recovery barrier is present. Before this release the supervisor never
stopped the managed cache automatically, and the managed unit had no such
condition.

Hosts in `direct` cache mode are unaffected: they own no managed cache, so
neither the barrier nor the command applies to them. `build-limits-recover`
reports `no-cache-recovery` and exits 2 there.

## Operator actions

### Upgrade the role

Apply the role as usual. Provisioning rewrites `supervisor.toml` and the
managed unit; both changes are applied by the existing drained supervisor
restart sequence, and restarting the supervisor terminates its admitted
compiler groups, so apply the update at a quiet point. The supervisor and the
cache unit must be restarted together, because the barrier's protection lives
in the unit file: an un-updated unit would start the cache during a recovery.

### Choose the recovery policy

The role default is `starved`. Set `admission_cache_recovery: manual` to keep
the previous fail-closed behaviour for recovery transactions: only an operator
running `build-limits-recover` opens one. Attribution still applies under
`manual` and can return a token without any command. The two policies differ
only in who opens a transaction; both stop, account and restart the cache the
same way, and a transaction never releases a token itself.

If `recovery_marker` is overridden in `supervisor.toml`, the unit's
`ConditionPathExists=!` path must be changed to match. The unit names the
default path literally, because a placeholder cannot read the configuration it
guards. The provisioning template deliberately leaves the key unset for that
reason: a second copy of the path could only drift from the one the unit reads.

### Verify the barrier and the unit condition

After upgrading, confirm the installed unit carries the condition and that no
barrier survives from an interrupted run:

```bash
systemctl --user cat buildlimits-sccache.service | grep ConditionPathExists
ls -l "$XDG_RUNTIME_DIR/buildlimits/cache-recovery" 2>&1
```

An existing barrier file is not an error to clear by hand. Restart the
supervisor: its start-up performs the same accounting, clears the barrier and
starts the cache, and if accounting fails it keeps the barrier and refuses to
open the pool. Removing the file by hand would let the cache run with work that
is still unaccounted.

### Verify the recovery command

With the supervisor running in `sccache` mode and no compiler group in flight:

```bash
build-limits-recover --wait --wait-timeout 300
```

`--wait` polls the status document every 2 s and returns as soon as the
transaction reaches the idle phase. Its exit status is fixed for scripting: `0`
the transaction finished and no live cache work retains a token, `1` it is
still running, was blocked, or ended with a fault, and `2` the supervisor could
not be asked, so the state is unknown. The third case covers a supervisor that
becomes unreachable while the wait is polling it: an unobserved outcome is
never reported as a completed recovery.

Verify the outcome from the supervisor rather than from elapsed time:

```bash
build-limits-status --json | jq '{held, drain_fault, drain_fault_kind, caching}'
```

Success is `drain_fault: null` with `drain_fault_kind: null`. If
`drain_fault_kind` is still `live_work`, the cache did not reach the
stopped-and-empty snapshot and the tokens remain held; attribution may still
return them later. A waiting request can take a released token immediately, so
`held` may settle above zero after a successful recovery; that is the queue
moving again.

### Know what recovery does not bound

The transaction bounds its individual calls and delays its retries; it is not a
deadline. A stop the manager keeps refusing is retried for as long as the fault
persists, and the accounting phase waits as long as the drain probe needs,
because after a transaction only that probe's verified stopped-and-empty state
may release a token. What does end is the restart: after eight consecutive
failed attempts, the transaction goes idle with its tokens already released and
reports the last fault, so a `--wait` exits 1. Which of two states it leaves
depends on where the failure fell, and the difference matters to the operator:

- If the barrier could not be **removed**, it is still in place. The unit's own
  `ConditionPathExists=!` keeps the cache down, and the operator's task is to
  restore the runtime directory the barrier lives in and re-run
  `build-limits-recover`.
- If the barrier was removed but the **start** was refused, no barrier remains.
  Nothing keeps the cache down, so an operator who starts it by hand can do so
  — though the next supervisor start also clears the barrier once it has proved
  the cache stopped and empty, so re-running `build-limits-recover` is still
  the ordinary remedy.

Both outcomes count as a failure, both retain `last_fault`, and both exit 1. In
each case the host keeps compiling directly until the cache returns.

## Further reading

- [Users' guide](users-guide.md#recover-a-retained-managed-cache) for the
  command, the fault-kind table and the recovery procedure.
- [ADR 011](adrs/adr-0011-sccache-under-compile-admission.md) for the barrier,
  phase invariants, policy triggers and exit status.
- [Descriptor headroom migration note](
  migration-0.2.0-build-limits-descriptor-headroom.md) for the existing
  build-limits supervisor upgrade procedure.
