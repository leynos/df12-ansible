# ADR-008: Supervise and Share the CodeGraph Resident Engine

## Status

Accepted

## Context

The `agent_tools` role registers the local `codegraph` Model Context Protocol
(MCP) server for Codex, Claude Code, Cursor CLI, Goose, Factory Droid, and the
canonical CodeWhale (DeepSeek-TUI) inventory. Without a resident engine, each
client starts its own standalone server. The launcher can instead connect a
client's working directory to a shared engine, so one resident process avoids
paying the engine's memory and index-build cost once per client.

Two concerns had to stay independent. Service ownership asks whether this role
owns the user-scoped `codegraph-daemon.service` unit and its lifecycle. Client
use asks whether managed MCP definitions point at a resident engine. A host may
run the shared engine without any client opting in, and a host may point its
clients at a resident engine that this role does not supervise.

Several constraints shaped the design:

- The unit's `ExecStart` references a binary installed by the `node_packages`
  role under `%h/.bun/install/global/node_modules/`, so `node_packages` must
  run before `agent_tools` in `ansible/site.yml`.
- CodeGraph publishes native Linux engine binaries only for the architectures
  that `node_packages` supports, so the unit must select a binary per host
  architecture and refuse unsupported hosts.
- The resident engine exits successfully after its idle timeout, so a
  `Restart=on-failure` policy would leave the service stopped.
- A runtime probe must distinguish a stopped daemon from an unusable host, so
  it must not treat every non-zero `systemctl --user is-active` status as
  "stopped".
- Disabling management must hand ownership over cleanly rather than leave a
  unit that can restart behind the operator's back.
- The engine is CPU-hungry while indexing. On a 24-CPU host shared by several
  agent sessions, a three-second sample measured it at 1,110% CPU, about eleven
  logical CPUs, while 73–89 tasks waited to run and concurrent Cargo builds
  competed for the rest. The service lives in the user manager's shared
  `app.slice`.
- Linux limits inotify per user, not per process or cgroup. A long-running
  engine held 120 of a host's 128 `fs.inotify.max_user_instances`, so no
  systemd container could start (`inotify_init1()` returned `EMFILE`). A
  restarted engine held 2 instances but 293,425 watches after about seven
  minutes, about 29% of the host's 1,011,810 `fs.inotify.max_user_watches`.

## Decision

Separate service ownership from client use with two role variables.
`agent_tools_manage_codegraph_daemon` (default `true`) makes the role own the
user-scoped `codegraph-daemon.service`. `agent_tools_use_codegraph_daemon`
(default `{{ agent_tools_manage_codegraph_daemon }}`) is the separate client
opt-in: managed MCP clients render `CODEGRAPH_ENGINE=1` into their `codegraph`
server environment only when it is true. A host can therefore run the shared
engine without any client opting in, and clients can opt into a resident engine
the role does not manage.

Write `~/.config/systemd/user/codegraph-daemon.service` with `Type=simple`,
`Restart=always`, `RestartSec=5`, `StandardOutput=journal`,
`StandardError=journal`, and `WantedBy=default.target`. Its `ExecStart` is:

```text
%h/.bun/install/global/node_modules/@astudioplus/codegraph-mcp/bin/codegraph-server-linux-<binary-arch> --serve
```

Use `Restart=always` rather than `on-failure` because the resident engine exits
successfully after its idle timeout; systemd must start it again so agent
connections keep reaching the managed process. Keep role-level restarts narrow:
restart only an already-active unit whose Bun package, unit file, or
resource-control drop-in changed, and start a unit that
`systemctl --user is-active` reports as loaded but inactive or failed (return
code 3) or unknown (return code 4).

Treat only return codes 0 (active), 3 (loaded but inactive or failed), and 4
(unit unknown) as documented probe states. Any other code — 1 for a missing
user manager or bus failure, 127 for a missing `systemctl` — fails the role
instead of being misread as a stopped daemon.

Map host architectures with `agent_tools_codegraph_daemon_binary_arch_map`:
`x86_64` to `x64` and `aarch64` to `arm64`. Unsupported architectures resolve
to an empty sentinel, and the role fails early with the stable category
`[codegraph-daemon-unsupported-architecture]` before writing the unit.

Depend on `node_packages` for the package. The role detects a changed
`@astudioplus/codegraph-mcp` package through
`node_packages_bun_global_install.results` and restarts the active daemon only
for that change, a unit change, or a resource-control drop-in change.

Bound the engine's CPU use on the service itself, through a managed drop-in at
`~/.config/systemd/user/codegraph-daemon.service.d/resources.conf`.
`agent_tools_codegraph_daemon_cpu_weight` (default `25`) renders `CPUWeight=`,
which lowers the engine's share against its siblings under contention, and
`agent_tools_codegraph_daemon_cpu_quota` (default `400%`) renders `CPUQuota=`,
which caps it at four logical CPUs of execution time. The defaults reproduce
the handwritten drop-in that relieved the saturated host above; that relief is
an operator observation, not a controlled benchmark. An empty value omits its
directive. The role validates both values before writing the unit and fails with
`[codegraph-daemon-invalid-cpu-limit]` on anything systemd would ignore,
because systemd only logs a warning for an invalid directive and would leave
the engine unconstrained. A changed drop-in reloads the user manager and
restarts an active daemon through the same path as a unit change.

Cap the engine's descriptors with `agent_tools_codegraph_daemon_nofile_limit`
(default `256`), rendered as `LimitNOFILE=` in the same drop-in. Each inotify
instance is a descriptor, so the cap bounds the instances a leaking engine can
hold to under half of a 512-instance host limit. The role accepts 64–1048576,
or an empty value to omit it, and fails with
`[codegraph-daemon-invalid-nofile-limit]` otherwise. The cap cannot bound
inotify watches: no per-process, per-service, or per-cgroup watch limit exists.
Site issue 249 tracks making the host's inotify sysctl permanent and recording
a decision on watches.

Hand off ownership on disablement. When `agent_tools_manage_codegraph_daemon`
is false, the role detects an existing managed unit and then stops, disables
and reloads it, so the previously managed service cannot restart and a
different owner can take over. An absent unit and check mode are both safe
no-ops.

Emit one verbosity-1 record per run with stable `key=value` fields, prefixed
with `codegraph daemon:`, in the order `host`, `service`, `managed`,
`check_mode`, `architecture`, `binary_arch`, `unit_changed`,
`resources_changed`, `cpu_weight`, `cpu_quota`, `exclude_dirs`,
`package_changed`, `runtime_rc`, `action`, and `outcome`. `exclude_dirs` joins
the index exclusions with commas, or reads `unmanaged` when the role does not
own the daemon and so has not validated the list.

### Alternatives considered

- Per-client daemon spawn: rejected because every client would start its own
  engine, defeating the shared-resident design and multiplying memory and
  index-build cost.
- systemd socket or path activation: rejected because no client protocol
  endpoint exists for it, and activation would still need the same unit and
  package-order contract.
- `Restart=on-failure`: rejected because the idle-timeout exit is a clean
  success exit, so the service would not come back.
- Probing with `failed_when: false` and treating any non-zero status as
  "stopped": rejected because it silently hides a missing `systemctl`, a
  missing user manager, or a permission failure, and would mask an unusable
  host as a merely stopped daemon.
- Constraining `app.slice`: rejected because the slice is shared with
  unrelated user applications, which would inherit the engine's limits.
- Writing the CPU directives into the unit itself: rejected because a drop-in
  keeps the resource policy apart from the launch definition and adopts the
  path operators already used for the handwritten limits.
- Bounding inotify watches on the service: not possible, because the kernel
  counts watches per user and systemd has no directive for them. Neither of the
  engine's own `--exclude` and `--max-files` flags bounds watches either: issue
  site issue 326 measured that `--exclude` reaches the `--serve` engine but
  shrinks only its index, and `--max-files` caps indexed files, not watched
  directories (see the 2026-10-24 addendum). Running the engine as its own
  user, so it has its own quota, needs a larger redesign of socket ownership
  and client access.
- Applying a changed limit with a reload alone: rejected because routing the
  change through the existing restart path keeps one lifecycle rule for every
  managed definition, and a restart guarantees the engine runs under the new
  limits.

## Consequences

- Positive: all managed clients share one resident engine, so the host pays
  the engine's memory and index-build cost once rather than once per client.
- Positive: separating service ownership from client use lets a host run the
  shared engine without any client opting in, and lets clients connect to a
  resident engine that this role does not manage.
- Positive: the narrow restart conditions keep resident sessions undisturbed
  on idempotent runs, while `Restart=always` brings the engine back after its
  clean idle-timeout exit.
- Positive: one verbosity-1 record and a stable failure category make the
  daemon decision auditable.
- Neutral: the unit is written only for `x86_64` and `aarch64` hosts;
  unsupported architectures fail early with
  `[codegraph-daemon-unsupported-architecture]` before any unit is written.
- Neutral: disabling management hands over by stopping and disabling the
  existing unit rather than removing it; an absent unit and check mode are
  no-ops.
- Neutral: the package-order dependency on `node_packages` is enforced by play
  order in `ansible/site.yml` rather than by a role dependency.
- Negative: `Restart=always` also restarts the engine after an unexpected
  failure, so a faulty binary is restarted rather than left stopped for
  inspection.
- Negative: the runtime probe deliberately fails on undocumented return codes,
  so a host without a working systemd user manager fails the role instead of
  being reported as merely stopped.
- Negative: the CPU limits lengthen indexing and query latency during heavy
  indexing, trading the engine's throughput for the host's responsiveness.
  Operators tune or lift them per host through the two CPU variables.
- Negative: the descriptor cap bounds instances but not watches, and the
  engine's behaviour on reaching the cap is not verified; it may degrade rather
  than exit. A cap set too low starves the engine of client sockets.
- Neutral: the hand-off leaves the drop-in in place beside the unit, so a new
  owner reusing `codegraph-daemon.service` inherits the limits until it removes
  the drop-in. Memory limits are outside this decision.

## Related documents

- [0.2.0 migration notes](../migration-0.2.0-codegraph-resident-daemon.md) for
  operators adopting the resident daemon.

## Addendum: 2026-10-09 — Persistent host inotify allowance

For site issue 249, persist `fs.inotify.max_user_instances=512` through the
host-local `system` role in `/etc/sysctl.d/90-dev-env-inotify.conf` and apply
it during provisioning. The boot-time `systemd-sysctl` service reloads the
setting after a reboot. Keep `system_inotify_apply` true on managed hosts; only
rootless Molecule fixtures disable live application of the shared host sysctl.

Accept the measured 293,425 watches and leave `fs.inotify.max_user_watches`
unmanaged. The host already provides about 1,011,810 watches, and reducing that
shared user quota would constrain every client without reserving other
applications a share. The engine's exclude and maximum-file options were
deferred here; the 2026-10-24 addendum records that neither bounds watches. A
dedicated engine user would isolate its quota but requires a larger redesign of
socket ownership and client access and remains outside this change.

## Addendum: 2026-10-14 — Guard workspaces and require the managed engine

Site issue 303 showed that `CODEGRAPH_ENGINE=1` does not make an MCP process a
thin client. In CodeGraph 0.20.1, wrapper `codegraph-mcp.js` prepends
`--connect --workspace process.cwd()`. The native
[`engine.rs` at commit `489ccf1`](https://github.com/codegraph-ai/CodeGraph/blob/489ccf1612555510f8367e3e673181f6a1275fe4/crates/codegraph-server/src/mcp/engine.rs)
tries `UnixStream::connect`; on any failure `connect()` calls
`spawn_engine()`, then retries for up to 30 seconds. There is no no-spawn
option. The `--serve` handler accepts a missing attach frame and selects the
first seed or its current working directory. The wrapper's repeated
`--workspace` arguments also mean an explicit workspace cannot override the
original cwd argument.

Install one Ansible-managed stdlib Python launcher at
`~/.local/bin/codegraph-mcp` and point every configured MCP client at that
absolute path. Before opening a socket, resolve the invocation directory and
each explicit workspace with `/usr/bin/git`, after removing inherited `GIT_*`
variables. Require one checked-out worktree root; linked worktrees with a
`.git` file are valid. Reject non-worktrees, Git metadata, bare repositories,
home, home ancestors and `/`. The upstream Bun package remains in its own
installation path and can be updated without replacing the guard.

The launcher does not execute the upstream wrapper or native engine. It accepts
only package marker `.engine-version` at version `0.20.1`, connects exactly
once to `$XDG_RUNTIME_DIR/codegraph/engine.sock` (or
`/run/user/<uid>/codegraph/engine.sock`), and sends one newline-terminated
`cg_attach` JSON frame containing the resolved root. It then relays bytes
without protocol transformation. A missing, stale, disconnected or unverified
socket fails on stderr with a stable category and a non-zero status. The client
never starts or restarts the unit, promotes itself to engine, retries, or falls
back to standalone indexing.

Peer UID, PID and unified cgroup must match the active user unit's `MainPID` and
`ControlGroup`; use `SO_PEERPIDFD` where the kernel exposes it. On older
kernels the process can exit and its PID can be reused between the credential
read and the cgroup recheck. Comparing the cgroup before and after the bounded
unit query narrows this window but cannot eliminate PID reuse without a pidfd.
This residual race is documented and must not be represented as stronger
identity proof than the kernel provides.

Move the managed listener to `%t/codegraph/engine.sock` under
`RuntimeDirectory=codegraph` with mode `0700`. Use
`WorkingDirectory=%S/codegraph-daemon` and no workspace seeds so an attach-less
connection cannot select the user's home. External supervision remains possible
only when it owns the same `codegraph-daemon.service`, managed socket,
`MainPID`, and service cgroup. Retire standalone client mode; a false
`agent_tools_use_codegraph_daemon` now fails before client configuration.
Agents do not start or restart the service. After the engine's successful idle
exit, `RestartSec=5` leaves a short period in which clients fail and must be
retried after systemd restores the listener.

Existing home-scoped MCP sessions must be disconnected by restarting their
agent sessions during rollout. Restarting only the daemon does not prevent
unchanged clients from reconnecting and registering home again. The safe
listener inspection and individual-PID recovery procedure is in the
[issue 303 migration note](../migration-issue-303-codegraph-managed-launcher.md).

The direct relay is an intentional adaptation of the original delegation
proposal. Upstream `--connect` can spawn an engine, so the managed client sends
the version-verified `cg_attach` frame itself and relays the socket bytes. This
keeps agent processes thin and leaves engine lifecycle with systemd. Until
upstream provides a native no-spawn connection mode, the guard accepts only
`--workspace`/`-w` selections and the `--mcp`, `--connect`, and `--stdio` mode
flags; every other option, including `--socket`, is rejected. Managed clients
currently use empty argument lists, so this restriction matches their
configuration. Recheck the attach contract before allowing another upstream
version or widening the accepted arguments. The requested upstream no-spawn API
is drafted in
[`docs/upstream-requests/codegraph-no-spawn.md`](../upstream-requests/codegraph-no-spawn.md).

## Addendum: 2026-10-26 — Dedicated engine user supersedes the user unit

[ADR 016](adr-0016-codegraph-dedicated-user.md) supersedes three decisions
recorded above.

The dedicated-user rejection is withdrawn. The Alternatives entry that calls a
dedicated engine user "a larger redesign of socket ownership and client
access", and the 2026-10-09 addendum that repeats it, no longer state the
accepted position: the redesign is now the decision, and the engine runs as the
system user `codegraph`.

The user-scoped unit is retired. `codegraph-daemon.service` no longer lives at
`~/.config/systemd/user/`; the role writes
`/etc/systemd/system/codegraph-engine.service` for the system manager, and a
converge stops and disables the old user unit, removes its drop-in directory
and reloads the user manager. The lifecycle rules above — `Restart=always`, the
documented probe return codes, narrow restarts on a changed package, unit or
resource drop-in, and the ownership hand-off — carry over unchanged, but they
now address the system manager and the unit name `codegraph-engine.service`.

The socket path moves. `/run/codegraph/cg-engine.sock` replaces
`$XDG_RUNTIME_DIR/codegraph/engine.sock` and
`/run/user/<uid>/codegraph/engine.sock`, because the listener belongs to the
engine's UID rather than the caller's. The launcher still sends one `cg_attach`
frame and relays bytes, but it now verifies the socket's owner against the
`codegraph` UID, requires the runtime directory's group to be `lody`, and
compares `SO_PEERCRED` with the engine UID rather than the caller's. A caller
outside `lody` is refused with a group-membership diagnostic.

The engine no longer reads the owner's Bun tree. Its executable is staged at
`/opt/codegraph/bin/<binary>`, and `.engine-version` is read from there.
Resource limits move to
`/etc/systemd/system/codegraph-engine.service.d/resources.conf`, where
`MemoryHigh` and `MemoryMax` join the existing CPU and descriptor controls.
Workspace resolution additionally requires the canonical root to sit beneath
`<owner_home>/.lody/repos/`, because only that tree is provisioned with group
read for the engine.

The managed-launcher argument policy is unchanged: clients still pass no
arguments and still cannot select `--socket`.

The watch measurement above the 2026-10-24 addendum is read from the system
service instead of the retired user unit, because the engine now runs outside
the owner's manager and only root can read its `fdinfo` tree:

```bash
pid=$(systemctl show -p MainPID --value codegraph-engine.service)
sudo sh -c "grep -h '^inotify wd:' /proc/$pid/fdinfo/* | wc -l"
sysctl fs.inotify.max_user_watches
```

## Addendum: 2026-10-24 — Index exclusions do not bound watches

Site issue 326 followed a recurrence of #313 on 23 October 2026. After 7.5
hours the engine (12.9 GB RSS) held 999,613 of the user's 1,011,776 watches.
The user manager could not add cgroup watches for `codegraph-daemon.service` or
`buildlimits-*.scope`, compiler scopes failed with
`Failed with result 'resources'`, and the kernel logged soft lockups at a load
average of about 249. A causal link between the watch count and the lockups is
plausible but unproven, because no stack traces were captured.

The role now passes one `--exclude <name>` argument per entry of
`agent_tools_codegraph_daemon_exclude_dirs` on `ExecStart`. The default list is
`target`, `node_modules`, `.git`, `dist`, `build`, `.venv`, `venv`,
`__pycache__`, `.uv-cache`, `.cache`, `.cargo`, `site-packages`, `.hypothesis`,
`.pytest_cache`, `.ruff_cache` and `.mypy_cache`; the role defaults comment on
each entry. Entries must be bare directory names matching
`[A-Za-z0-9._][A-Za-z0-9._-]*` and must not be `.` or `..`. They therefore need
no systemd quoting and cannot be read as a flag or a specifier. Any other value
fails with `[codegraph-daemon-invalid-exclude-dirs]` before the unit is
written. A changed list rewrites the unit and goes through the existing reload
and restart path.

**These exclusions shrink the index only. They do not reduce the engine's
inotify watches.** A watch bound is the main control and is tracked in issue
site issue 327.

### Binary and source evidence

The installed engine is `codegraph-server-linux-x64` from
`@astudioplus/codegraph-mcp@0.20.1` (`.engine-version` `0.20.1`, `--version`
`codegraph-server 0.20.1`). Its SHA-256,
`32b26422fa5ffe0a130955b7f7df771f722b2d427d67f53f104d9907bdfb24a6`, matches the
`codegraph-server-linux-x64.sha256` asset of the GitHub `v0.20.1` release at
commit `489ccf1`. The source at that commit shows the following:

- `crates/codegraph-server/src/main.rs` copies `--exclude` into
  `EngineConfig::exclude_dirs` for `--serve`, and `get_or_load` in
  `mcp/engine.rs` passes it to `McpServer::new` for every attached workspace.
- `McpBackend::index_config` in `mcp/server.rs` appends those names to
  `IndexConfig::default_exclude_dirs()` in `indexer.rs`. The indexer skips a
  directory whose basename equals an entry. The built-in list already holds
  `target`, `node_modules`, `.git`, `dist`, `build`, `.venv`, `venv`,
  `__pycache__`, `.cache`, `.cargo` and the Python tool caches, but not
  `.uv-cache`, `site-packages` or `.hypothesis`. `--max-files` (default 5000)
  bounds indexed files, not directories.
- `McpServer::ensure_indexed` starts `McpFileWatcher::start` in
  `mcp/file_watcher.rs`, which calls `watch(dir, RecursiveMode::Recursive)` on
  each workspace root. In notify 6.1.1, the inotify backend's `add_watch`
  (`src/inotify.rs`) walks the whole tree with `WalkDir` and adds one watch per
  directory. `add_watch_by_event` then watches every directory created later.
  The watcher's `SKIP_DIRS` list filters events in `is_watchable` only after
  the watch exists, and `--exclude` never reaches the watcher.
- Incremental updates bypass the index exclusions too. `process_changes` in
  `mcp/file_watcher.rs` parses every changed source file that `is_watchable`
  accepts, and `SKIP_DIRS` holds only `node_modules`, `target`, `__pycache__`,
  `.git`, `dist`, `build`, `out`, `vendor`, `coverage` and `logs`. A file
  written after attachment under `.venv`, `.uv-cache`, `site-packages`,
  `.cache` or any other name outside that list therefore enters the index,
  whatever `--exclude` says. `--exclude` governs the initial walk only.
- `.codegraphignore` (`IndexConfig::extend_from_codegraphignore`) adds glob
  patterns to the index configuration only.
- The engine registry never evicts a workspace, so every attached worktree
  keeps its watches until the engine exits.

### Fixture measurement

The measurement ran in a disposable, network-less `rockylinux:10` Podman
container with the binary bind-mounted read-only. Each case used a fresh
`HOME`, socket, working directory and fixture. The engine started with
`--serve --socket <private path>`. A minimal client sent one `cg_attach` frame
and `initialize`, then called `codegraph_symbol_search` for each subtree's
unique token. Watches were counted as `inotify wd:` records in
`/proc/<pid>/fdinfo/*`, including any child processes, once the count had held
steady for four seconds. Each fixture had 2,416 directories, about 400 each
under `src/`, root `target/`, `crates/member/target/`, `node_modules/`,
`generated-out/` and `included-control/`.

| Case                                                                | Watches | Indexed subtrees                |
| ------------------------------------------------------------------- | ------- | ------------------------------- |
| Engine started, nothing attached                                    | 0       | none                            |
| Attached without `--exclude`                                        | 2,416   | `src`, `generated-out`, control |
| Attached with `--exclude` `target`, `node_modules`, `generated-out` | 2,416   | `src`, control                  |
| As above, then 401 new directories under `target/`                  | 2,817   | `src`, control                  |
| Attached with `.codegraphignore` holding `generated-out/`           | 2,416   | `src`, `generated-out`, control |

The watch count equals the fixture's directory count whatever the exclusions,
and each new directory under an excluded `target/` adds one watch. `--exclude`
removes `generated-out` from the index; the built-in list already keeps both
`target/` trees and `node_modules/` out of it.

A second case started the engine with `--exclude .uv-cache --exclude target`,
attached, and then wrote one new Python file each under `.uv-cache/pkg/`,
`target/debug/` and `src/`. Twelve seconds later, past the watcher's two-second
debounce, `codegraph_symbol_search` found the `.uv-cache` and `src` symbols but
not the `target` one. The late `.uv-cache` file was indexed despite its
exclusion, because only `target` is in `SKIP_DIRS`. The exclusions therefore
keep generated trees out of the first index of a worktree, but not out of
updates while the engine runs; a package installed into `.venv/` or
`.uv-cache/` after attachment is parsed. Aligning the watcher with the index
exclusions is an upstream change.

### Production measurement

A read-only walk of `~/.lody/repos` on 24 October 2026 found 999,969
directories, close to the 999,613 watches held on 23 October. Of these, 877,057
(87.7%) sit under a generated tree: `target` 322,929, `.uv-cache` 321,655,
`.venv` 173,952, `node_modules` 41,996, `.cache` 4,030, `.cargo` 3,830,
`site-packages` 3,172 and `__pycache__` 2,750, with smaller counts for the
remaining entries. Before this change was deployed, the live engine (`MainPID`
3886224, cgroup `app.slice/codegraph-daemon.service`) held 235,378 watches,
23.3% of the quota, after 4 hours 15 minutes. Because the exclusions do not
change watches, deploying them is not expected to change that number. Measure
it with:

```bash
pid=$(systemctl --user show -p MainPID --value codegraph-daemon.service)
grep -h '^inotify wd:' /proc/"$pid"/fdinfo/* | wc -l
sysctl fs.inotify.max_user_watches
```

That command addresses the user unit the measurement was taken from. The same
numbers after the dedicated user took over are read with
`docs/users-guide.md`'s system-service query, recorded in the 2026-10-26
addendum above.

Index exclusions cannot meet the issue's acceptance target of a watch count
well below the per-user quota after the usual worktrees are indexed. The watch
cap tracked in issue #327 is the control; the exclusions are index hygiene for
the initial walk. Removing generated trees, for example with the `rust_cleanup`
role, lowers the directory count, and so the watch count, directly.

### Follow-up: crash loop on a live socket

On 23 October the unit's restart counter reached 15,073, and each new instance
logged `Engine: another instance is already live — exiting`. In `engine.rs`,
`serve` probes its socket and exits successfully when another process already
answers there, and `Restart=always` then starts it again. The unit deployed at
the time still ran `--serve` without `--socket`, so it shared the default
`~/.codegraph/cg-engine.sock` with any engine that a `--connect` client had
spawned. This change leaves the restart policy alone and records the loop for
separate follow-up.

## Addendum: 2026-11-19 — CodeGraph 0.21.0 engine contract and exclusion scope

Site issue 420 moves the managed engine from CodeGraph 0.20.1 to
[0.21.0](https://github.com/codegraph-ai/CodeGraph/releases/tag/v0.21.0). The
Decision section and the earlier addenda stand, with these changes:

1. The launcher accepts the staged `.engine-version` marker `0.21.0` only. The
   `cg_attach` frame and byte relay were re-verified against that release: on a
   disposable Rocky 10 host upgraded from 0.20.1 through the existing Bun
   installer and engine role, the managed launcher attached, listed 42 MCP
   tools and returned a `codegraph_symbol_search` result.
2. In 0.21.0, configured exclusions apply to the initial index and to later
   watcher events. Upstream
   [#25](https://github.com/codegraph-ai/CodeGraph/pull/25), which fixed
   [#23](https://github.com/codegraph-ai/CodeGraph/issues/23), shares one
   `WorkspaceFilter` between the index walk and the watcher in
   `crates/codegraph-server/src/mcp/file_watcher.rs`. That filter honours CLI
   `--exclude` entries, each root's `.codegraphignore` and the engine's
   built-in skip directories. It does not read `.gitignore`, so a path that only
   `.gitignore` excludes is still indexed. The watcher reads each root's
   `.codegraphignore` once, when it starts, so an edit made while the engine
   runs does not affect later events; restart `codegraph-engine.service` to
   load it, as for a changed `--exclude` list.
3. Each `.codegraphignore` line is a `globset` glob, not a gitignore rule. It
   is matched against the full path of every entry and, for a directory,
   against its bare name. A trailing slash therefore matches nothing in 0.21.0:
   the 2026-10-24 fixture's `generated-out/` entry, which left that directory
   indexed under 0.20.1, would still exclude nothing. Use `generated-out` to
   exclude the directory by name at any depth, or `**/generated-out/**` to
   match its contents by path.
4. Recursive watch registration still covers excluded directories. The watcher
   still calls `watch(dir, RecursiveMode::Recursive)` on each workspace root
   and discards excluded events only after they arrive, so the watch count is
   unchanged. The watch bound remains tracked in site issue 327.
5. The 2026-10-24 addendum's statements that incremental updates bypass the
   index exclusions, and that `--exclude` governs the initial walk only, apply
   to 0.20.1 only. Its watch-count measurements still hold for 0.21.0.

Whether 0.21.0 resolves the initialization stall in #420 is not established by
this upgrade. That issue tracks the production rollout and sustained
observation.

## Addendum: 2026-11-21 — Restart an engine that stops answering

`Restart=always` recovers an engine that exits. It cannot recover one that
stays alive and stops answering MCP clients, and that is how the engine failed
on the reference host after the 0.21.0 upgrade. Issues site issues 420, 426 and
429 hold the full record.

- **2026-11-20.** About 20 workspaces had attached overnight. The engine held
  8.67 GB of anonymous memory against `MemoryHigh=8G`, with 128 KB of file
  cache and host swap full, so nothing was reclaimable. `memory.events` counted
  380,942,945 throttle events, the journal was silent for nine and a half
  hours, and fresh clients got no `initialize` reply in 60 seconds. Raising the
  limits on the live process stopped the throttling, but the engine stayed
  unresponsive at about 400% CPU. Only a restart recovered it.
- **2026-11-21.** Under raised hot-fix limits the engine first exited on
  descriptor exhaustion (`accept failed: Too many open files`, with
  `LimitNOFILE=256`), which `Restart=always` handled. Twelve hours later it was
  stuck again at the new 24 GB throttle, with 234 of 256 descriptors open. It
  had attached 110 distinct workspaces in that time and released none.

The role therefore adds an external liveness check, a root `oneshot` service on
a timer. Each run attaches a fixed, root-owned probe workspace and sends one MCP
`initialize`, the exchange every client starts with. After a configured number
of consecutive failures against the same engine process, it restarts
`codegraph-engine.service` with `systemctl try-restart`. It re-reads the unit
after every failed attempt, the last included, so it never restarts a
replacement process or starts an engine an operator stopped during a probe. It
never judges an inactive engine or one inside a start-up grace period, and a
wall-clock restart history caps restarts per window. A cap of zero makes the
check report without restarting. Each run logs one structured `outcome=` line
from a fixed vocabulary.

A restart that cannot be recorded is not issued, because an unrecorded restart
escapes the cap; the run exits 4 with `history=unwritable`. A history file that
cannot be read or parsed counts as empty and is named in the outcome line,
because refusing to restart over a corrupt state file would leave the engine
wedged, and the next recorded restart rewrites the file. Content that is not
UTF-8 JSON, or holds a timestamp that is not a finite number, is damaged. A
stamp ahead of the wall clock counts as a restart made now and is saved that
way. That keeps the cap through a backward clock step of any size, at the cost
of holding the budget for up to one extra window, and, once the rewrite is
saved, stops a corrupt future stamp holding it for longer than one window. The
budget is measured on the wall clock, so these bounds hold only while that
clock moves steadily: a failed rewrite leaves the future stamps in force (each
run reports `history=unwritable` and fails the unit), a further step back
extends the window, and a forward step shortens it. A monotonic clock would
avoid the steps but resets at boot, which would forget restarts across exactly
the reboots the cap must survive. The budget reads the history, decides and
writes it back without a lock, so it assumes one check at a time; the `oneshot`
unit provides that, because a start requested while a run is activating joins
that run. The decision reaches systemd, the socket, the clocks and the history
file only through injected ports, and returns a domain outcome rather than a
line or an exit status. The command line renders that outcome in the journal
vocabulary and maps it to the exit status, so the operator-facing contract is
fixed at the boundary, and every branch is tested without systemd.

Alternatives considered:

- `WatchdogSec=` would need the engine to send `sd_notify` keepalives, which
  CodeGraph does not, and a keepalive from a busy process proves nothing about
  whether it answers clients.
- Restarting from the launcher, when a client fails to attach, would let any
  agent session restart a shared service. It would also restart once for every
  waiting client.
- An unprivileged probe with a polkit rule allowing the restart would add a
  polkit dependency to every managed host. Instead the root service drops its
  whole capability bounding set, reaches the socket through the `lody` group,
  and is limited to `AF_UNIX`.

The probe workspace adds one small namespace to the engine. A restart ends
every attached session, which then reconnects and re-indexes. Those sessions
were already failing against a silent engine, and the window cap bounds the
churn.

The check recovers the engine; it does not prevent the stall. The stall comes
from limits that throttle rather than end a growing engine, and from upstream's
unbounded workspace accumulation; #426 tracks both.

## Addendum: 2026-11-30 — A hard ceiling replaces the memory throttle

Site issue 426 supersedes the memory policy recorded above and in the
2026-10-26 addendum. `MemoryHigh=` is no longer set by default. The engine is
bounded by a hard `MemoryMax=` instead, and a managed `MemorySwapMax=` control
keeps it from pushing host swap to exhaustion.

**The throttle wedged the engine rather than bounding it.** `MemoryHigh=` puts
allocating tasks under reclaim pressure, and the kernel may exceed the
threshold; it does not hold every allocation indefinitely in general, because
file-backed memory remains reclaimable. The engine's resident set, however, is
almost entirely anonymous memory, which cannot be reclaimed without swap. Once
host swap was full, every allocation the engine made stalled indefinitely. That
is the observed CodeGraph failure under this workload, not a universal property
of `MemoryHigh=`. The engine stayed alive, which means `Restart=always` never
fired, but it could not answer MCP clients. The 2026-11-21 addendum records the
liveness check that recovers this state; this addendum removes the policy that
produced it.

**Evidence.** The engine failed this way twice on the reference host:

- **CodeGraph 0.20.1, 2026-11-19 at about 15:06 UTC.** The cgroup held about
  9.0 GB against `MemoryHigh=8G`, with about 2.05 GB swapped. MCP `initialize`
  probes timed out at 60 seconds.
- **CodeGraph 0.21.0, after the upgrade in
  site PR 425.** The engine was healthy for its first three hours: 14 of 14
  probes succeeded and memory stayed flat at about 5.8 GB with six workspaces.
  By 2026-11-20 more workspaces had attached and it had wedged again, with 8.67
  GB of anonymous memory and 128 KB of file-backed memory. `memory.events`
  counted 380,942,945 `high` events. Host swap, 4 GB, was 100% full with 1.1 GB
  of the engine swapped out. The journal was silent from 01:16 to 10:44 UTC,
  probes timed out, and Lody sessions reported "Codegraph MCP failed to
  connect".

**A swap bound alone would not have fixed it.** With `MemorySwapMax=0` and
`MemoryHigh=8G`, the engine would still have sat throttled at 8 GB: the
throttle is a reclaim point, and the hard ceiling it needs was never reached.

**Raising the limits on the live process did not recover it.** A runtime-only
drop-in, `/run/systemd/system/codegraph-engine.service.d/zz-hotfix-420.conf`,
raised the controls to `MemoryHigh=24G`, `MemoryMax=32G` and `MemorySwapMax=0`.
Throttling stopped, but the engine stayed unresponsive at about 400% CPU while
its RSS rose from about 8.7 GB to 14.3 GB as it swapped back in; probes still
timed out. Only a restart recovered it, which is the separate concern of site
issue 429. Under the new limits the restarted engine answered probes in 1.71
seconds cold and 0.09 seconds warm, and freed about 1 GB of host swap. Its
working set settled at about 14.3 GB with about 20 attached workspaces, on a
host with 128 GB of RAM and about 109 GB available, so 8 GB was below the
engine's real need.

**A `50-` runtime override does not survive a reload.**
`systemctl set-property --runtime` writes a `50-*.conf` drop-in that sorts
before the managed `resources.conf`, so a later `daemon-reload` silently
restored the managed values; only `MemorySwapMax=0` survived because nothing
else set it. A runtime drop-in named after `resources.conf`, such as the
`zz-hotfix-420.conf` above, is not displaced by a reload: it keeps overriding
the managed file until it is removed. The permanent policy therefore has to be
owned by the managed drop-in.

**Decision.**

- The default `agent_tools_codegraph_daemon_memory_high` is the empty string,
  which omits `MemoryHigh=`. An operator may still set a throttle, but the
  default must not be one.
- `agent_tools_codegraph_daemon_memory_max` defaults to `32G`. This is the hard
  bound: at the limit the kernel reclaims what it can, and if usage cannot be
  brought under it the kernel OOM-kills the engine, which `Restart=always`
  attempts to restart. `StartLimitBurst=5` in `StartLimitIntervalSec=300` still
  bounds repeated attempts, so an undersized ceiling can leave the engine down.
  The role refuses a measured ceiling above the host's available memory (the
  smaller of `MemTotal` and the root cgroup limit) unless it is `infinity` or
  the operator sets
  `agent_tools_codegraph_daemon_memory_max_above_host_allowed`, because the
  unit limit reserves nothing for other workloads.
- A new `agent_tools_codegraph_daemon_memory_swap_max` defaults to `0` and
  renders `MemorySwapMax=`. That keeps the engine resident so it reaches the
  ceiling instead of consuming host swap; an empty value omits the directive.
- `OOMPolicy=stop` is pinned beside `Restart=always`, so a kill of any process
  in the unit stops the unit and reaches the restart path rather than leaving a
  partly dead engine.
- `MemorySwapMax=` accepts the shared grammar's byte-count and `infinity`
  forms, plus a literal `0`, which systemd honours for that directive and drops
  as out of range for `MemoryHigh=` and `MemoryMax=`. It refuses percentages,
  because systemd 257 scales a percentage swap limit against physical memory
  rather than swap. The role composes the swap pattern from the shared
  size-form list, omitting the percentage form, rather than extending the list
  itself.
- The role validates all three values before any host write, refuses a
  `MemoryHigh=` above `MemoryMax=`, and reports the swap value in its
  verbosity-1 lifecycle record. A changed value rewrites the drop-in, reloads
  systemd, and restarts an active engine.

**Scope.** #426 covers the memory-pressure trigger only. An engine that stops
answering without reaching a memory limit is the liveness check's concern (site
issue 429); an engine that accumulates workspaces without bound is site issue
427. The OOM kill is now a bounded failure mode rather than an unbounded stall,
not a fix for either.

**Verification.** The `rocky10-codegraph-daemon` Molecule scenario asserts the
loaded unit properties and the cgroup's `memory.high=max`, `memory.max` and
`memory.swap.max=0`. It also runs a bounded experiment, where the container
delegates the memory controller, that drives the engine past a fixture ceiling
and requires exactly one OOM kill and one automatic restart. Every ancestor the
verifier can inspect must be unlimited; a cgroup namespace can hide a finite
ancestor, so an unverified origin can include one alongside a host-wide OOM.
The fixture drop-in moves the unit into a dedicated `codegraph-fixture.slice`,
so the slice's hierarchical `memory.events` can only be raised by this unit;
the experiment reads it before the trigger and after the restart and requires
its `oom` and `oom_kill` counters to rise. `oom` rises only when a descendant
cgroup reaches its own limit and enters the kernel's OOM path, which a
host-wide OOM does not. The slice outlives the service cgroup, whose own
counters are recreated when the unit restarts. Every ancestor of the slice must
be unlimited, and a run with less than 1 GiB of host `MemAvailable` immediately
before the trigger fails before it arms the allocation. Those observations are
consistent with a cgroup-limit kill, but a later host-wide OOM cannot be
excluded without a kernel record, so the origin is labelled unverified unless
one record names the engine cgroup as `oom_memcg` and the baseline process as
the victim, in a usable post-trigger window. The container's private user
namespace makes `dmesg` unreadable, so its origin is reported as unverified
while the kill and the restart remain verified. Where the container cannot
delegate the controls, or an ancestor of the dedicated slice has a finite
ceiling, the scenario fails with the reason rather than passing unverified.

Operators upgrading a host must remove or justify a `memory_high` override; the
[migration guide](../migration-issue-426-codegraph-engine-memory-ceiling.md)
carries the procedure, including retiring the reference host's runtime hot fix.

## Addendum: 2026-12-03 — Raise the engine's CPU quota to eight CPUs

The engine's `CPUQuota=` default moves from `400%` to `800%`; `CPUWeight=25` is
unchanged. The `400%` default reproduced a handwritten drop-in and, as the
decision above says, was an operator observation rather than a benchmark. It
has now been measured against a failure it causes.

On 2026-12-02 the liveness check restarted the engine on the reference host at
21:12 CET after three `initialize` timeouts (site issue 420). Memory was not
the limit: the engine peaked at 7.8 G under a 24 G `MemoryHigh`. In the ten
minutes before, several new Lody worktrees attached. Each started a full
background embedding job, and at least four ran at once. Probe replies slowed
from milliseconds to 189 s, then timed out. The engine's cgroup was throttled
in 12.5% of scheduler periods over the following hour, and the last job was
still advancing when the engine was killed: the engine was saturated, not
deadlocked. CodeGraph 0.21.0 offers no option to bound concurrent embedding.

A controlled reproduction ran the real 0.21.0 binary with the reference host's
flags, in a scope with a 24 G memory cap, and attached six large workspaces at
once (Lody, VTCode, codex, fabro, hotline-protocol-docs and semgrep). Every 10
seconds it probed the way the liveness check does: a fresh connection,
`cg_attach` and `initialize`, with a 60-second deadline. Each run lasted 15
minutes.

| `CPUQuota=` | Engine flags                  | Probes | Timeouts | Over 10 s | Median | Worst  |
| ----------- | ----------------------------- | ------ | -------- | --------- | ------ | ------ |
| `400%`      | production                    | 39     | 10       | 13        | 4.5 s  | 19 s   |
| `400%`      | `--full-body-embedding=false` | 46     | 8        | 16        | 7.1 s  | 29 s   |
| `600%`      | production                    | 90     | 0        | 0         | 1 ms   | 0.78 s |
| `800%`      | production                    | 90     | 0        | 0         | 1 ms   | 0.24 s |

_Table: MCP `initialize` latency during a six-workspace attach burst._

The engine was throttled in over 90% of periods in every run, and no embedding
job finished within 15 minutes, so it uses whatever quota it is given. The
quota decides whether `initialize` still gets time. Lighter embedding text does
not change that. `800%` is chosen over `600%` for margin: the reference host
has 24 CPUs and runs near load 17 with builds competing, where the engine
receives less than its quota.

The quota, not the weight, is what bounds the engine against builds.
`CPUWeight=` sets a relative share of contended CPU time among sibling control
groups; it does not confine the engine to idle CPU. The engine runs in
`system.slice`, while agents' builds run under `user.slice` (on the reference
host, inside `lody-daemon.service` in the owner's user manager), and both
slices keep the default weight of 100. `CPUWeight=25` therefore lowers the
engine's share only against other system services, not against builds. Under
contention the engine can use up to its quota, so raising the cap to `800%` can
give it more CPU than before while builds compete, at most a third of the
reference host's 24 CPUs. That ceiling, not spare-CPU scheduling, keeps the
original concern, an unbounded engine starving builds, in check.

## Addendum: 2026-12-05 — Descriptor headroom under the dedicated UID

The 2026-11-30 addendum left the descriptor cap at the `256` recorded in the
original decision. Issue #426's incorporated observation showed the engine
exhausting 234 of those descriptors as its workspace count grew, so the default
is now `4096`. Validation is unchanged: 64–1048576, or empty to omit the
directive.

The original cap also bounded a leaking engine's inotify instances below half
of the 512-instance host allowance. That bound no longer follows from the cap.
It is not needed to protect the container manager, because the engine runs
under the dedicated `codegraph` UID from ADR 016, whose per-user instance quota
is separate. The cap still bounds the engine's descriptors; it cannot bound
inotify watches, and site issue 249 remains the watch decision.

## Addendum: 2026-11-30 — Observe the engine's lifecycle

[ADR 0027](adr-0027-codegraph-telemetry-path.md) selects the monitoring path
that site issue 184 asked for and records the lifecycle metrics, label
vocabularies and alerts for the resident engine. This addendum records how they
bear on the decisions above; it changes none of them.

Site issue 184 was written against the user unit `codegraph-daemon.service`.
Under [ADR 016](adr-0016-codegraph-dedicated-user.md) that unit is retired and
the signals describe `codegraph-engine.service`. The five signals site issue
184 required map as follows:

- State transitions: `codegraph_engine_state_transitions_total{transition}`.
- Starts: `codegraph_engine_starts_total`.
- Intentional restarts:
  `codegraph_engine_restarts_total{reason="liveness_check"}` and
  `reason="provisioning"`; automatic restarts under `Restart=always` are
  `reason="automatic"`, and anything unattributed is `other`.
- Runtime probe failures: `codegraph_engine_probe_failures_total{category}`,
  from the liveness check's fixed failure vocabulary.
- Restart reasons: the `reason` label above.

The liveness check now emits one native journal record per run and announces
the restart it is about to issue, beside its unchanged diagnostic line. Its
decision, exit statuses and restart budget are unchanged, and a telemetry
failure cannot alter them. The role announces the restart or start it makes in
the same way.

Alerts, their thresholds and the operator response are in the users' guide.
They are not evaluated until a Prometheus exists.

### Addendum (2026-12-03): resource, launcher and storage telemetry

[ADR 0027](adr-0027-codegraph-telemetry-path.md) extends the same path with the
signals of site issue 354. The sampler now also reports the engine's memory
accounting (current usage, which of `MemoryHigh=`, `MemoryMax=` and the swap
limit are set, and the kernel's `memory.events`) and the `codegraph` user's
inotify watch count against `fs.inotify.max_user_watches`. It observes the
limits the engine unit carries and sets none; site issue 426 owns them. The
managed launcher emits one bounded record per launch carrying its result, the
fixed category of any refusal and the time each phase took, and the role times
the Lody storage migration's phases. None of this changes what the launcher
accepts, refuses or prints: the operator diagnostics are as before and no
metric is derived from their text. The sampler also reports whether the owner's
Lody directory is a mount point, the condition the Lody daemon's mount guard
depends on.
