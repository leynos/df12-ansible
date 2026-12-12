# ADR 0023: Manage journald retention from the system role

## Status

Accepted on 2026-12-06.

## Context

The stock journald limits kept about 21 hours of history on the build host. A
Lody crash on 13 November 2026 rotated out before its `[event-loop]` and `[GC]`
records could be exported, and the two earlier crashes were already gone. The
stock `SystemMaxUse` is 10% of the journal file system, capped at 4 GiB, and
systemd's default per-file cap (one eighth of the total, at most 128 MiB) and
100-file count vacuum archived history well before a 32 GiB budget is reached.

No role managed journald. Retention, restart and service recovery therefore
depended on manual edits and on the daemon's defaults.

## Decision

Manage the default journal namespace's retention from the `system` role through
`/etc/systemd/journald.conf.d/60-dev-env-retention.conf`.

- The role sets `SystemMaxUse=32G`, `SystemKeepFree=100G`,
  `SystemMaxFileSize=1G` and `SystemMaxFiles=100`. The file limits are part of
  the decision: without them systemd's per-file defaults cap archived history
  near 12.5 GiB.
- Values are public defaults with argument specs. The role rejects sizes
  outside the declared grammar, below systemd's minimums (1 MiB total, 512 KiB
  per file), above the 4 GiB compact-mode file cap, or below twice the file
  size. It documents systemd's page alignment rather than adding a live page
  probe.
- An active `systemd-journald` is restarted through a handler when the drop-in
  changes. A failed unit is started and confirmed active, even when the failure
  predates the run; an inactive unit is an operator stop and is left alone.
- Activation is durable. The role records `pending <checksum>` before each
  write, `changed <checksum>` after any template change (including a mode-only
  repair), and `activating` while the handler owns the service. A completed
  no-op leaves a bare checksum that the next run clears without a restart. An
  interrupted run with pending intent schedules one activation, which is the
  documented exception to restart-on-change. A last-restart stamp records
  confirmed activations.
- Producer-volume reduction and `Compress=` tuning are deferred to issue #466.

## Consequences

- A converged host has a 32 GiB journal budget with file limits that let the
  budget govern retention. The three-day acceptance criterion is an operator
  measurement on the converged host, not a Molecule assertion.
- The role owns restart and failed-unit recovery for journald, beyond writing
  configuration.
- The marker protocol is deliberately conservative: an interrupted no-op may
  restart once because the role cannot prove the template was a no-op.
- `systemd-analyze cat-config` proves merged source precedence, not which values
  the running daemon consumed or how long history survives.

## Alternatives

- Raise only `SystemMaxUse` and leave the per-file defaults: rejected because
  the 128 MiB and 100-file defaults still vacuum history near 12.5 GiB.
- Manage producer volume in this change: deferred to #466 so the retention
  change stays reviewable and independently verifiable.
- Restart journald on every run: rejected because unchanged runs must not
  interrupt the daemon or report changes.
