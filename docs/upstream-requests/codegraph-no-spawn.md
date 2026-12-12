# Draft issue: provide a no-spawn CodeGraph engine connection mode

Target: [`codegraph-ai/CodeGraph`](https://github.com/codegraph-ai/CodeGraph),
version `0.20.1`, commit
[`489ccf1`](https://github.com/codegraph-ai/CodeGraph/commit/489ccf1612555510f8367e3e673181f6a1275fe4).

## Title

Add a no-spawn mode for clients connecting to a managed engine

## Issue body

### Problem

In `0.20.1`, setting `CODEGRAPH_ENGINE=1` makes the npm wrapper launch the
native binary with `--connect --workspace <process.cwd()>`. The client needs to
connect to a systemd-owned resident engine, but the relay does not provide a
way to require that an engine already exists.

At
[`crates/codegraph-server/src/mcp/engine.rs`](https://github.com/codegraph-ai/CodeGraph/blob/489ccf1612555510f8367e3e673181f6a1275fe4/crates/codegraph-server/src/mcp/engine.rs),
`connect()` tries `UnixStream::connect()` and calls `spawn_engine()` on any
connection error. `spawn_engine()` starts the current executable in `--serve`
mode, and the client then retries for up to 30 seconds. There is no flag or
environment setting that disables this promotion path. Consequently, an MCP
client can become the resident engine when the managed service is down. That
unmanaged process can claim the shared socket first, leaving the systemd unit
unable to bind and putting indexers in the agent client's cgroup.

The same file's `serve_conn()` accepts a first line without `cg_attach`; it
falls back to the first configured seed or the engine's current working
directory. A daemon launched from a home-directory client can therefore index
home when an attach frame is absent.

### Requested change

Add a `--no-spawn` (or equivalent) connection mode that attempts one socket
connection, reports a clear error on missing or unreachable sockets, exits
non-zero, and never starts or retries an engine. Keep the existing auto-spawn
behaviour available for users who explicitly want it.

Please also document and version the relay wire contract: one newline-delimited
`cg_attach` frame before JSON-RPC requests, raw byte forwarding, and the
half-close behaviour after EOF. A server option that requires an attach frame
would let managed services reject clients that otherwise inherit a process
working directory or seed as their workspace. Optional peer-credential checks in
`--serve` mode would help operators restrict sockets to the expected UID or
service process.

### Expected behaviour

- With `--no-spawn`, an absent, stale or unreachable socket produces a
  non-zero exit and actionable stderr. No native engine or indexer starts.
- An established relay reports connection loss as a failure and never reconnects
  or starts a replacement process.
- The existing auto-spawn mode remains compatible unless explicitly changed.
- The documented attach, newline, byte-relay and EOF contract has a version
  identifier that managed clients can verify.
- Serve mode can optionally require an attach frame and validate peer
  credentials before accepting workspace requests.

### Reproduction

1. Stop the systemd-owned engine.
2. Launch an MCP client with `CODEGRAPH_ENGINE=1` and a socket connection mode.
3. Observe the client-spawned `--serve` engine claim the socket.
4. Start the managed service and observe that it exits because the socket is
   already occupied.

The client should instead fail without creating a process, leaving the service
free to recover its own socket and cgroup.
