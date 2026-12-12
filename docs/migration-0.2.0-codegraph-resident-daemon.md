# Migrating to 0.2.0: CodeGraph resident daemon

> **Superseded placement.** This guide describes the user service
> `codegraph-daemon.service`. Issue
> site issue 331
> moved the resident engine to the system unit `codegraph-engine.service`,
> running as a dedicated `codegraph` user; see the
> [dedicated-user migration guide](migration-issue-331-codegraph-dedicated-user.md)
> for the current placement. The client contract below still applies: managed
> clients require the resident engine and connect to its managed socket.

## What changed

The `df12.agent_configs` `agent_tools` role now installs, enables, and starts
the user service `codegraph-daemon.service` by default, controlled by
`agent_tools_manage_codegraph_daemon: true`. Managed MCP clients always use
`CODEGRAPH_ENGINE=1` and require the resident service contract. Setting
`agent_tools_use_codegraph_daemon: false` now fails before client
configuration; standalone CodeGraph clients are retired.

Service ownership remains configurable independently: with
`agent_tools_manage_codegraph_daemon: false`, an external supervisor must own
the same `codegraph-daemon.service` and its managed socket. Managed clients
still require that service to be active and never start or restart it.

## Who is affected

- Hosts that apply `agent_tools` with default variables now run the resident
  service and point their managed MCP clients at it.
- Hosts that already run a CodeGraph daemon under another supervisor: the
  role would install a second unit for the same engine.

## Operator actions

### Default configuration

No action is required. When the service is already active, the role restarts it
only if the `@astudioplus/codegraph-mcp` Bun package or the unit file changed,
so unchanged runs leave resident sessions undisturbed. The unit's
`Restart=always` policy restarts the engine after its clean idle-timeout exit.

### External supervisor

Set `agent_tools_manage_codegraph_daemon: false` and explicitly set
`agent_tools_use_codegraph_daemon: true`. The role stops and disables any
existing `codegraph-daemon.service`, handing ownership to the external
supervisor. Managed clients still set `CODEGRAPH_ENGINE=1` and connect to that
external engine.

### Standalone clients are retired

Managed MCP clients require `codegraph-daemon.service`. Setting
`agent_tools_use_codegraph_daemon: false` now fails before client
configuration; the clients do not start a private server or index locally. A
host that cannot run the daemon must omit CodeGraph from its managed client
catalogue rather than rely on standalone mode.

### Unsupported architecture

The role maps `x86_64` to the `x64` engine binary and `aarch64` to `arm64`.
With management enabled, any other architecture fails before writing a unit,
with the stable category `[codegraph-daemon-unsupported-architecture]`.

## Verifying the service

```bash
systemctl --user status codegraph-daemon.service
journalctl --user -u codegraph-daemon.service
```

## Further reading

- [Users' guide](users-guide.md), section "CodeGraph resident daemon".
- [ADR-008](adrs/adr-0008-codegraph-resident-daemon.md), the design rationale
  for the resident engine.
