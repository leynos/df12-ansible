# Migrating existing hosts to the CodeGraph engine liveness check

## What changes

The `agent_tools` role now installs `codegraph-engine-liveness.timer` and
`codegraph-engine-liveness.service`. Every five minutes the service attaches a
small probe workspace, `/opt/codegraph/liveness-probe`, to the resident engine
and sends one MCP `initialize`. If the engine stays running but does not answer
three attempts in a row, the service restarts `codegraph-engine.service`. It
restarts the engine at most three times an hour.

`Restart=always` already recovers an engine that exits. The check covers the
other failure: an engine that stays alive but stops answering, which left
agents with "Codegraph MCP failed to connect" until someone restarted it by
hand (site issue 429).

## Who is affected

- Hosts that manage the resident daemon (`agent_tools_manage_codegraph_daemon`
  true, the default) receive the timer, enabled and started.
- Hosts that hand the daemon to another supervisor receive no timer. If an
  earlier run installed one, the role stops and disables it.

## Operator actions

None is required. The check is enabled by default:

```bash
make site
```

The first run installs the check under `/usr/local/libexec/codegraph-liveness`,
creates the probe workspace, and arms the timer. It does not restart the
engine. Confirm the timer and read the check's decisions:

```bash
systemctl list-timers codegraph-engine-liveness.timer
journalctl -u codegraph-engine-liveness.service --since today
```

Each run logs one `outcome=` line. The
[users' guide](users-guide.md#codegraph-engine-liveness-check) lists every
outcome and setting.

To turn the check off, set this in inventory and apply the playbook again:

```yaml
agent_tools_codegraph_liveness_enabled: false
```

The role then stops and disables the timer, and keeps the units and the restart
history.

To keep the check's journal lines without restarting the engine, set the
restart budget to zero:

```yaml
agent_tools_codegraph_liveness_max_restarts: 0
```

Each failed run then logs `outcome=restart-suppressed` and fails the service,
so it appears in `systemctl --failed`. The engine itself is left alone.

## Hosts with the issue #420 hot fix

On the reference host, a runtime drop-in,
`/run/systemd/system/codegraph-engine.service.d/zz-hotfix-420.conf`, raised the
engine's memory limits while the stall was investigated. The playbook does not
manage that file and leaves it in place. It lives under `/run`, so a reboot
removes it.

The permanent memory policy that replaces it has landed with site issue 426.
After `make site`, remove the hot fix so the managed drop-in is the only source
of the engine's memory controls:

```bash
sudo rm /run/systemd/system/codegraph-engine.service.d/zz-hotfix-420.conf
sudo systemctl daemon-reload
```

The
[issue #426 migration guide](migration-issue-426-codegraph-engine-memory-ceiling.md#retiring-the-reference-host-hot-fix)
carries the full sequence, including the before and after readings to attach
to the ticket.

The liveness check recovers an engine that has stalled. It does not stop the
engine stalling. Issue #426 removes the known trigger, a `MemoryHigh` throttle
under a fully resident working set, but the engine may still stall for other
reasons, so the check stays in place.
