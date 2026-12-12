# ADR 0024: Run the Lody daemon under Lody's own supervisor

## Status

Accepted on 2026-12-03. This records a decision the repository did not
previously hold: `lody-daemon.service` had no decision record, only its mount
guard in [ADR 0016](adr-0016-codegraph-dedicated-user.md).

## Context

`lody-daemon.service` ran `~/.bun/bin/lody start`, the Lody worker itself. On
2 December 2026 the npm package `lody` 0.119.0 on the reference host hit
`loro-crdt: out of WASM memory` at 19:45 UTC and restarted. Six minutes later
the new worker was over Loro's hard-coded 512 MiB WebAssembly live-heap budget
(`LORO_WASM_MAX_HEAP_BYTES`, with a 160 MiB target watermark). For five hours
every append, sync and join failed with
`MemoryLimitExceeded:kind=global_budget` across 28 session streams.

Lody fixed the recovery in LodyAI/Lody#3571, for LodyAI/Lody#3570, released in
0.118.x: a worker whose live heap stays over budget drains its active turns and
exits so that it is restarted. That only happens when a supervisor started the
worker. `resolveSupervisorIdentity` treats a process as unsupervised unless its
environment carries `LODY_DAEMON_SUPERVISED=1` with `LODY_SUPERVISOR_CONTRACT`,
`LODY_SUPERVISOR_PID`, `LODY_SUPERVISOR_INSTANCE_ID` and
`LODY_SUPERVISOR_TOKEN`, and unsupervised processes stay up. The unit therefore
never healed.

Lody's supervisor is the hidden command `lody daemon-runner`, which
`lody daemon start` launches detached. The decision below was checked against
the published `lody@0.119.0` tarball (`dist/daemon-runner-*.js` and its shared
chunks), not only against the incident report.

## Decision

Run the supervisor in the foreground as the unit's main process:
`ExecStart=%h/.bun/bin/lody daemon-runner`.

- **Unit type.** `Type=simple` stays. The runner's readiness handshake is used
  only when `DAEMON_RUNNER_READY_FD` is set, which systemd does not do.
- **What the runner does.** It takes Lody's local CLI host lease, writes
  Lody's daemon PID file, and starts the worker as
  `node --max-old-space-size=<cap> <lody> start` with the supervision
  environment and a malloc arena limit. It respawns the worker with backoff
  after a restart or drain exit, and gives up (exit status 1) after ten
  failures in five minutes or two V8 out-of-memory exits in thirty.
- **Restart policy.** `Restart=on-failure` and `RestartSec=5` stay. The runner
  restarts the worker, so systemd restarts only the runner, and only when it
  gave up or crashed, which also grants a fresh failure budget. A deliberate
  `lody daemon stop` or host shutdown request exits zero and leaves the unit
  stopped, as an operator intends.
- **Stop semantics.** The default `KillMode=control-group` stays: SIGTERM
  reaches the runner and the worker together. The runner treats SIGTERM as a
  stop request, asks the worker to drain, waits 30 seconds, and force-kills the
  worker tree after a further 5 seconds, so a stop takes at most about 35
  seconds. The unit states `TimeoutStopSec=90`, systemd's own user-manager
  default, so a changed manager default cannot cut a drain short.
- **Worker heap cap.** The runner imposes
  `min(4096, max(768, 20% of RAM))` MiB, which is 4096 MiB on the build host.
  The earlier unbounded worker was already limited by Node's default heap
  limit, about 4 GiB on a large host; this change does not measure that limit
  again. The cap bounds V8's old space only, so WebAssembly, external and
  native memory (the reference host's old worker peaked at 96 GiB in total) are
  not limited by it. `LODY_WORKER_MAX_OLD_SPACE_MB` (whole MiB from 256 to
  65536; others are ignored with a warning) overrides the cap. The role does
  not manage it; an operator who needs it sets it in a local drop-in.
- **npm install channel.** On Linux the runner skips Lody's
  npm-to-managed-binary migration while its cgroup leaf ends in `.service`, so
  running under systemd keeps the Bun-installed package in place.
- **Diagnostics.** The runner pipes the worker's console output and keeps only
  a 64 KiB tail for failures; it does not forward it to the journal. The
  worker's own log files in `~/.lody/logs` hold the same lines. `sysdoctor`
  therefore resolves the worker as the runner's `lody start` child, measures
  the WebAssembly heap in that process, and reads `[event-loop]` readings from
  the log files, including the tail of rotated `.log.gz` archives, after the
  worker's start time. It reports unavailable when the worker is missing,
  ambiguous or cannot be dated. A directly launched worker keeps the earlier
  journal path.
- **Rollout.** A changed unit file restarts the daemon once, through the role's
  existing restart condition. Roll back by restoring
  `ExecStart=%h/.bun/bin/lody start` in a drop-in or in the role, which loses
  the self-healing.

## Consequences

- A worker over Loro's budget restarts itself after draining, instead of
  failing writes for hours. Active turns are interrupted by the drain.
- The journal no longer carries the worker's console lines. Use
  `lody daemon logs` or `~/.lody/logs` for them; the unit's journal shows the
  runner.
- Two processes now belong to the unit. Anything that assumed `MainPID` is the
  worker must resolve the child first, as `sysdoctor` now does.
- A hot-fix drop-in that already sets `ExecStart=` to the runner, such as the
  one applied by hand on the reference host under
  `/run/user/1000/systemd/user`, becomes redundant once this lands and should
  be removed.
- The contract is Lody's, not this repository's. A Lody release that renames
  the command, its environment contract or its exit codes needs this decision
  and `tests/test_agent_tools_lody_unit_contract.py` revisited.
