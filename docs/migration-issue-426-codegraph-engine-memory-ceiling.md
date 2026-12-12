# Migrating CodeGraph hosts to the hard memory ceiling

## What changes

The `agent_tools` role no longer sets `MemoryHigh=` on
`codegraph-engine.service` by default. The engine is bounded by
`MemoryMax=32G`, and a new managed `MemorySwapMax=0` control stops it consuming
host swap. `OOMPolicy=stop` is pinned beside `Restart=always`.

A `MemoryHigh=` throttle does not bound the engine; it stalls it. Above that
limit the kernel throttles every allocation until the cgroup can reclaim
memory, and the engine's resident set is anonymous memory that cannot be
reclaimed once host swap is full. The engine then stays alive, so
`Restart=always` never fires, but it cannot answer MCP clients. On the
reference host that left every agent without CodeGraph for hours on 2026-11-19
and again on 2026-11-20 (site issue 426).

With the hard ceiling, a runaway engine is OOM-killed once reclaim cannot bring
it under `MemoryMax`, and `Restart=always` starts it again. The failure is
bounded and visible instead of silent.

[ADR 008](adrs/adr-0008-codegraph-resident-daemon.md) records the evidence and
the decision. The [users' guide](users-guide.md#codegraph-daemon-cpu-limits)
describes the resulting behaviour.

## Who is affected

- Hosts that manage the resident daemon (`agent_tools_manage_codegraph_daemon`
  true, the default) receive the new drop-in on the next `make site`. The role
  restarts an active engine, because the drop-in changed.
- Hosts that override `agent_tools_codegraph_daemon_memory_high` keep their
  override. The role renders what inventory says; it does not remove an
  operator's throttle.
- Hosts that hand the daemon to another supervisor
  (`agent_tools_manage_codegraph_daemon: false`) are unchanged: the role
  neither validates nor writes the drop-in.
- Hosts whose engine never approaches its ceiling see no behavioural change
  beyond the restart that applies the new drop-in.

## Operator actions

If this host carries the issue #420 runtime hot fix, or any runtime
`CPUQuotaPerSecUSec` you want to keep, complete the preparation in
[Retiring the reference-host hot fix](#retiring-the-reference-host-hot-fix)
before the first convergence: record the unit and cgroup state there, and put
the reviewed CPU quota into `agent_tools_codegraph_daemon_cpu_quota` in
inventory.

Review every `memory_high` override in inventory before the first convergence.
Remove it unless the host has measured evidence that a throttle is safe there:

```yaml
# Remove this, or replace it with a comment explaining why the stall risk is
# acceptable on this host.
agent_tools_codegraph_daemon_memory_high: 24G
```

An override that is still present when the playbook runs is installed and
active immediately, so deleting it afterwards leaves the throttle in force
until another convergence applies the managed policy. `MemoryMax` alone is the
supported bound. If the engine's working set genuinely exceeds the default
ceiling, raise `memory_max` instead; 32 GiB held about 20 attached workspaces
on the reference host, which has 128 GB of RAM. Size the ceiling against the
host's memory budget, not its total RAM: the unit limit reserves nothing for
other workloads, so a ceiling close to a small host's total memory can exhaust
the host before the engine reaches it.

Before the first convergence, set `memory_max` to fit the host. The `32G`
default assumes a host with substantially more memory; on a 16 GiB host, or a
nominal 32 GiB host whose `MemTotal` reports just below 32 GiB, the role
refuses with `[codegraph-engine-memory-max-above-host]` and changes nothing.
Lower the ceiling to fit the host's budget, or set it to `infinity` or
`agent_tools_codegraph_daemon_memory_max_above_host_allowed: true` as an
explicit exception for a deliberate case.

The first `make site` applies the managed drop-in, whose `CPUQuota=` sorts
after a runtime `50-CPUQuota.conf` and therefore replaces it. Hosts without
runtime overrides can apply the playbook directly:

```bash
make site
```

### Verify the applied policy

Confirm what systemd loaded:

```bash
systemctl show codegraph-engine.service \
  -p MemoryHigh -p MemoryMax -p MemorySwapMax -p OOMPolicy
```

The defaults report `MemoryHigh=infinity`, `MemoryMax=34359738368`,
`MemorySwapMax=0` and `OOMPolicy=stop`. With a custom `memory_max`, expect its
byte value instead; `infinity` reports `infinity` here. Confirm the kernel's
own values too, because a runtime override can disagree with the unit until the
next restart:

```bash
cg=/sys/fs/cgroup$(systemctl show -p ControlGroup --value codegraph-engine.service)
cat "$cg/memory.high" "$cg/memory.max" "$cg/memory.swap.max"
```

The defaults report `max`, `34359738368` and `0`. With a custom ceiling, the
cgroup reports that ceiling's byte value instead, or `max` for `infinity`. A
host where `memory.high` is a number still has a throttle in force; find the
drop-in that sets it with:

```bash
systemctl cat codegraph-engine.service
```

Do not use `systemctl revert codegraph-engine.service`. It removes every
drop-in, including the managed `resources.conf`, and does not restore anything
the role would not write again on the next run. Change the role variables
instead.

## Retiring the reference-host hot fix

While the stall was investigated, the reference host carried a runtime-only
drop-in, `/run/systemd/system/codegraph-engine.service.d/zz-hotfix-420.conf`,
with `MemoryHigh=24G`, `MemoryMax=32G` and `MemorySwapMax=0`. It lives under
`/run` and is cleared on reboot, but it overrides the managed drop-in until
then. A runtime `systemctl set-property --runtime` override is the same kind of
state: it writes a `50-*.conf` control drop-in under
`/run/systemd/system.control` that persists across `daemon-reload` until it is
removed or the host reboots. Because it sorts before the managed
`resources.conf`, a directive the managed file also sets takes the managed
value; a directive the managed file omits, such as `MemoryHigh`, keeps the
runtime value in force. Remove the fragment explicitly, as the procedure below
does.

The permanent policy must be owned by the managed drop-in. On the reference
host:

1. Record the unit and cgroup state before changing anything, including the
   CPU controls:

   ```bash
   systemctl show codegraph-engine.service \
     -p CPUWeight -p CPUQuotaPerSecUSec \
     -p MemoryHigh -p MemoryMax -p MemorySwapMax -p OOMPolicy -p DropInPaths
   cg=/sys/fs/cgroup$(systemctl show -p ControlGroup --value codegraph-engine.service)
   cat "$cg/memory.high" "$cg/memory.max" "$cg/memory.swap.max"
   ```

   Decide the CPU quota from that record before step 2. `CPUQuotaPerSecUSec` is
   a duration, so convert it to the percentage the role accepts: `2s` is `200%`
   and `4s` is `400%`. The managed `resources.conf` renders `CPUQuota=` whenever
   `agent_tools_codegraph_daemon_cpu_quota` is set (the default is `400%`),
   and its name sorts after `50-CPUQuota.conf`, so the managed value replaces a
   preserved runtime one on the first `make site`. To keep a reviewed runtime
   quota, set `agent_tools_codegraph_daemon_cpu_quota` in inventory to that
   value now; to let the fragment apply, set the variable to an empty string so
   the managed file omits the directive.

2. Run `make site` with this branch's role. The managed
   `resources.conf` now carries `MemoryMax=32G` and `MemorySwapMax=0` and omits
   `MemoryHigh`.

3. Remove the runtime hot fix, and the reviewed property-override fragments
   that `systemctl set-property --runtime` left behind. Inspect the
   `DropInPaths` from step 1 and remove only the exact paths it names for the
   memory overrides you identified; systemd 257 writes runtime property
   overrides under `/run/systemd/system.control/codegraph-engine.service.d/`,
   not beside the managed drop-in. Do not delete every `50-*.conf` fragment:
   systemd uses that prefix for property overrides generally, including
   unrelated controls such as `CPUQuota`, and the preceding step requires
   unrelated runtime policy to survive.

   ```bash
   sudo rm /run/systemd/system/codegraph-engine.service.d/zz-hotfix-420.conf
   # Replace these with the exact paths DropInPaths printed for the memory
   # overrides. Never delete an unrelated fragment such as a CPUQuota one.
   sudo rm /run/systemd/system.control/codegraph-engine.service.d/50-MemoryHigh.conf
   sudo systemctl daemon-reload
   ```

4. Verify again, including `CPUQuotaPerSecUSec`. `DropInPaths` must name the
   managed `codegraph-engine.service.d/resources.conf` and no runtime
   memory-override fragment, and the properties and cgroup values must match
   the defaults above. A fragment that sets `MemoryHigh=` matters even though
   the managed file omits it: only a later assignment replaces an earlier one,
   so an unreplaced runtime `MemoryHigh=` keeps the throttle in force.

5. If the values still differ, restart the engine in a quiet window:

   ```bash
   sudo systemctl restart codegraph-engine.service
   ```

   A restart ends every attached session, which then reconnects and re-indexes,
   so schedule it accordingly.

6. Verify a third time, then prove the engine answers an MCP `initialize` from
   an ordinary client session.

Attach the before and after readings to the issue.

## Unaffected behaviour

- The CPU weight and quota are unchanged. The descriptor cap rises from 256
  to 4096, giving workspace growth more headroom; it cannot guarantee that
  descriptors are never exhausted. The dedicated `codegraph` UID contains any
  inotify-instance leak.
- The index exclusions, the managed launcher, the dedicated `codegraph` user,
  the shared Lody storage and the liveness check are unchanged.
- The liveness check still recovers an engine that stops answering without
  reaching the ceiling (site issue 429). The OOM kill is a second, earlier
  recovery path, not a replacement for it.

## Checklist

- [ ] `make site` completed on the host.
- [ ] `systemctl show` reports `MemoryHigh=infinity`, the configured
      `MemoryMax` (`34359738368` with the default), `MemorySwapMax=0` and
      `OOMPolicy=stop`.
- [ ] `memory.high` is `max`, `memory.max` is the configured ceiling's byte
      value (`34359738368` with the default, `max` for `infinity`), and
      `memory.swap.max` is `0` in the engine's cgroup.
- [ ] No runtime drop-in overrides the managed one.
- [ ] Every remaining `memory_high` override is justified in inventory.
- [ ] An MCP `initialize` succeeds from an ordinary client session.

## Errors and what they mean

`[codegraph-engine-invalid-memory-limit]` means a limit is not in the supported
grammar. Use a byte count with a single-letter `K`, `M`, `G` or `T` suffix, a
whole percentage from `1%` to `100%`, `infinity`, or an empty value. Only
`MemorySwapMax` accepts a literal `0`, and it refuses percentages because
systemd scales a percentage against physical memory rather than swap. Remove
`GB`, `GiB`, `MiB` and suffixed zero forms.

`[codegraph-engine-inverted-memory-limit]` means `MemoryHigh` is above
`MemoryMax`. Either remove the throttle or raise the ceiling.

`[codegraph-engine-memory-max-above-host]` means `MemoryMax` exceeds the host's
total memory. Lower it to fit the host's budget, or set it to `infinity` or
`agent_tools_codegraph_daemon_memory_max_above_host_allowed: true` only for a
deliberate case.

An engine that restarts repeatedly after this change can have reached
`MemoryMax`, but a restart alone does not establish that. Descriptor exhaustion
also triggers `Restart=always` on this engine (ADR 008 records it), so read the
journal before raising the ceiling:

```bash
journalctl -u codegraph-engine.service --since today \
  | grep -E 'oom-kill|Too many open files|Failed with result'
journalctl -k --since today | grep -i 'oom-kill.*codegraph'
```

Only an `oom-kill` failure whose kernel line carries
`constraint=CONSTRAINT_MEMCG` and an `oom_memcg=` matching the engine's cgroup,
with the engine as the victim, shows that the engine's own ceiling caused the
restart. `task_memcg=` names the victim, which a global OOM or an ancestor
limit can also select, so it is not proof on its own. A different failure
result belongs to that failure, not to the memory policy. Raise
`agent_tools_codegraph_daemon_memory_max` only for the OOM case, and reduce the
workspaces attached to the engine if the ceiling is otherwise adequate. The
cgroup's `memory.events.local` counters restart at zero when systemd recreates
the service cgroup on a restart, so the journal is the durable record.

Repeated kills can also exhaust the unit's start-rate limit. The unit allows
five starts in 300 seconds (`StartLimitBurst=5`, `StartLimitIntervalSec=300`);
once that is spent, `Restart=always` stops retrying and the unit reports
`start-limit-hit`. Waiting does not schedule another start: correct the
workload or the ceiling, then reset the failed state and start the engine again:

```bash
journalctl -u codegraph-engine.service --since today | grep start-limit-hit
sudo systemctl reset-failed codegraph-engine.service
sudo systemctl start codegraph-engine.service
```
