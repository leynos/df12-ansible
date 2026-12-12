# Migrating existing hosts to supervised Lody daemon

## What changes

`lody-daemon.service` now runs `~/.bun/bin/lody daemon-runner`, Lody's own
supervisor, instead of the worker (`lody start`). The runner is the unit's main
process and starts the worker as its child. Lody 0.118 and later make a worker
whose WebAssembly heap stays over budget drain its active turns and exit, but
only when it is supervised. Run bare, the worker stays up and every append and
sync fails. Under the runner, the worker is restarted automatically.

Three operator-visible things change with it:

- The worker's console output no longer reaches the journal. It is written to
  Lody's own logs under `~/.lody/logs`, so
  `journalctl --user -u lody-daemon.service` shows the runner only.
- The runner caps the worker's V8 heap at 4096 MiB, which is the size the worker
  was already limited to.
- `sysdoctor` measures the worker, not the runner. Its `Lody memory` row names
  both PIDs and reads `[event-loop]` readings from the log files, filtered to
  the worker's start time. It reports procfs or log read failures as
  unavailable rather than as a quiet worker.

The design is recorded in
[ADR 0024](adrs/adr-0024-lody-daemon-runner-supervision.md).

## Who is affected

- Hosts that run the Lody daemon through the `agent_tools` role.
- Operators and tooling that read the worker's output from the journal.
- Hosts with a manually written runtime drop-in that sets `ExecStart=` to the
  runner.

## Operator actions

Apply the playbook as usual:

```bash
make site
```

The unit file changes, so the first run restarts the daemon once. Active turns
at that moment are interrupted.

Read the worker's output, including drains and restarts, from the Lody logs:

```bash
lody daemon logs
ls ~/.lody/logs
```

To change the worker's heap cap, add a local drop-in with
`Environment=LODY_WORKER_MAX_OLD_SPACE_MB=<MiB>` (256 to 65536), then restart
the service.

Stopping the unit takes up to about 35 seconds while the runner drains the
worker. The unit allows 90 seconds.

Remove any runtime drop-in that sets `ExecStart=` to the runner by hand. It is
now redundant.

## Rollback

Write a drop-in that clears and replaces `ExecStart=` with
`%h/.bun/bin/lody start`, then reload and restart:

```bash
systemctl --user daemon-reload
systemctl --user restart lody-daemon.service
```

This removes the self-healing: a worker over its heap budget stays up and fails
until someone restarts it. `sysdoctor` returns to its journal probe for a
directly launched worker.
