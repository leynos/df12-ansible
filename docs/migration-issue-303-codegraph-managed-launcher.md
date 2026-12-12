# Migrating to the managed CodeGraph launcher

Site issue 303 replaces upstream MCP clients that may create their own resident
engine with one Ansible-managed launcher connected to
`codegraph-daemon.service`. The launcher accepts only checked-out Git worktrees
and attaches each worktree root to the managed engine.

## Disconnect existing home-scoped sessions

Restart every Codex, Claude Code, Cursor, goose, Factory Droid, CodeWhale and
mcp CLI session that has an existing CodeGraph connection. Those sessions must
exit so the daemon releases workspaces registered under the old behaviour.
Restarting the daemon alone is insufficient: an unchanged client will reconnect
and register its home directory again on its next launch.

After convergence, check the active unit and its socket:

```shell
systemctl --user is-active codegraph-daemon.service
ss -xlp | grep -F -e "$HOME/.codegraph/cg-engine.sock" \
  -e "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/codegraph/engine.sock"
```

The first path is the upstream default socket. The second is the managed
service socket. Inspect each candidate listener PID before taking action:

```shell
readlink -f "/proc/$pid/exe"
tr '\0' ' ' < "/proc/$pid/cmdline"
cat "/proc/$pid/cgroup"
systemctl --user show -p MainPID,ControlGroup codegraph-daemon.service
```

Compare the listener's executable, command line and unified cgroup with the
unit's `MainPID` and `ControlGroup`. Immediately before signalling a candidate,
read its executable, command line and cgroup again; if it exited or any
identity changed, stop and inspect the new owner. If an individual
`codegraph-server-*` process is running with `--serve` outside that unit
cgroup, terminate only that re-verified PID, then check the socket again:

```shell
kill -TERM "$pid"
```

Do not use `pkill`, kill the Lody process tree, or terminate other agent
processes. The role deliberately performs no broad process cleanup: ownership
must be established for each candidate before an operator signals it.

## Client failures

The launcher exits non-zero with a `[codegraph-mcp-*]` diagnostic if its
invocation is outside a Git worktree, an explicit workspace violates the
worktree policy, the pinned engine contract changes, or the managed service
cannot be verified. Diagnostics go to stderr; stdout remains the MCP stream.
Agents never start or restart the service. If the resident process exited after
its idle timeout, retry after systemd's five-second restart delay and confirm
that the unit is active.

See the [users' guide](users-guide.md#codegraph-mcp) for the workspace policy
and [ADR-008](adrs/adr-0008-codegraph-resident-daemon.md) for the no-spawn
connection design.
