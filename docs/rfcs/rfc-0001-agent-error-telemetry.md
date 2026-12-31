# RFC 0001: Agent error telemetry

## Preamble

- **RFC number:** 0001
- **Status:** Proposed
- **Created:** 2026-12-18

## Summary

Give operators a way to tell when a coding agent loses its inference stream,
exhausts retries or fails to invoke a tool. Propose an optional host collector
and two client configurations. Sentry is the first candidate for remote error
logs. This proposal changes no defaults.

## Ownership and compatibility

The [users' guide](../users-guide.md) describes several writers for agent
configuration. Extend the existing structured writers in the agent
configuration path. Put the host service in a separate proposed
`df12.workstation.agent_telemetry` role. The consuming playbook chooses users,
launch contexts, destinations and notification policy. The role owns no
inventory, agent lifecycle or functional probes.

Use three explicit states for `agent_telemetry_state`:

- `unmanaged` (default) leaves packages, services and client files alone.
- `local` receives events and counts outcomes in memory. It requires no remote
  credentials and permits no export.
- `export` requires a validated destination and protected credential reference.
  Fail configuration before changing clients if either is missing.

Provide a separate `absent` teardown action for managed resources. Record only
the keys the role added and their expected values. Refuse conflicting existing
exporters before writing. On removal preserve subsequent user edits and report
drift. Never replace a whole settings file. Test check mode, atomic writes,
owner and mode preservation, and a second run with zero changes.

## Signal path

Use one pinned, host-native OpenTelemetry Collector distribution with filter
and transform processors, running as a dedicated unprivileged systemd service.
Bind the OpenTelemetry Protocol (OTLP) receiver to loopback only. Validate the
port is free or explicitly reuse a compatible managed pipeline. Keep the
service independent of the agent launcher.

- For [Claude Code][claude], merge telemetry enablement, the OTLP logs
  exporter, protocol and local endpoint into the selected user's settings
  environment. Preserve the stop hook and existing cache and path settings.
  Disable content capture and leave unrelated metrics and tracing choices
  intact.
- For [Codex][codex], merge the logs exporter under `[otel]` in each selected
  effective `CODEX_HOME/config.toml`. Use OTLP over gRPC on the same listener.
  Keep prompt and response capture off. Preserve provider, tool and subagent
  configuration.
- Verify effective settings in newly launched interactive and managed sessions.
  Report unsupported versions, locked destinations and isolated network
  namespaces as coverage gaps. Never widen the bind address to fix
  reachability.

### Classification contract, version 1

Match event names and typed outcome fields against fixtures for each supported
client version. Severity alone misses failed operations. Emit one sanitized log
per recognized failure, including recovered attempts. Keep these distinctions:

- Map Claude `api_error` to an attempt and `api_retries_exhausted` to a
  terminal request summary. Count only the summary towards exhaustion alerts. A
  single failed attempt does not prove exhaustion.
- Map failed Codex `api_request`, `sse_event`, `websocket_request` and
  `websocket_event` records to request or stream failures. Never infer a dead
  session from a broken stream.
- Map failed tool results from either client to tool failures. Distinguish
  reported hook, internal and Model Context Protocol (MCP) connection faults
  where available. Expected test failures remain searchable without paging.

Construct a fresh record with observation time, schema version, client, event
class, outcome and optional validated HTTP status or bounded error code. For
example, a final rate-limit failure yields `claude_code`,
`api_retries_exhausted`, `exhausted` and `429`. Derive the body from fixed
tokens. Group by client and class with an optional status family. Omit
unavailable fields. Count unknown schemas locally and discard them.

### Data and failure boundaries

Treat every sender as untrusted, including other local processes. Rebuild
resource, scope and record attributes from an allowlist before buffering. Strip
raw bodies, exception text, output snippets, arguments, identifiers, paths,
identity attributes and trace context. Reject malformed values and drop on
transformation failure. Disable raw debug exporters and payload logging.
Restrict egress to the configured TLS endpoint. Keep credentials in the service
account's protected configuration and suppress sensitive Ansible output.

Bound request size, batch size, memory, queue length and retry age. Drop on
overflow and count loss. Expose only aggregate receiver, rejected, dropped,
queue and export counters locally. A blocked sink must never block a tool or
change an agent's exit status. Abrupt termination can lose buffered events. The
host supervisor remains the source for process deaths.

## Delivery and alternatives

Use [Sentry OTLP logs][sentry] and log monitors. A log record does not itself
create an issue. Direct client export bypasses local minimization. A per-tool
hook adds process overhead and sees only part of the failure surface. Defer
hooks and a dedicated issue adapter until fixtures demonstrate a specific gap.

## Acceptance and rollback

Replay success, retry, exhaustion, disconnect, tool failure and unknown records
into a local mock receiver. Seed every input layer with distinctive fake
sensitive strings and assert none reach output, diagnostics or queued data.
Exercise an unreachable sink, throttling, collector restart and saturation.
Verify bounded loss counters, continued agent progress and no duplicate
terminal alert. Test the role on an enforcing Rocky Linux host with both
clients and an existing configuration.

Roll back to local mode first, discard pending exports, then remove managed
client keys before stopping the receiver. Exercise teardown twice. Decide
supported client versions and collector build after fixture validation. Require
the consuming site to set resource limits and approve egress before export.

[claude]: https://code.claude.com/docs/en/monitoring-usage
[codex]: https://learn.chatgpt.com/docs/config-file/config-advanced
[sentry]: https://sentry.io/solutions/opentelemetry/
