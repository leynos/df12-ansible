# Migrating to 0.2.0: build-limits metrics

## What changed

The build-limits package adds `build-limits-metrics`, a command that reads a
capped window of compile-admission events from the user journal. It reports
request rates, outcomes and reasons, wait and runtime distributions, queue and
held-token summaries, cache paths, health transitions and adapter summaries.
The output is text by default; `--json` selects JSON.

The command defaults to a one-hour window and 10,000 records. The hard record
cap is 100,000, and a result that reaches its selected cap is marked truncated.
A query has a 30-second deadline and a combined 64 MiB output cap. The command
reports query failures instead of presenting incomplete output as an empty
report.

When matching pressure measurements are available, reports add an optional
`pressure` section for descriptor retention and budget, descriptor and queue
high-water values, listener pause observations, drain progress and adapter busy
retries. Retained descriptors count request-owned sockets and received rights,
not all process descriptors. A present zero budget with `budget_known: false`
is the effective fail-closed capacity; a missing budget is unavailable.
High-water values are producer-lifetime maxima, and the report shows the
highest such snapshot in the selected window rather than a window-specific
maximum.

Listener elapsed times are in seconds: `paused` starts at zero, `resume_failed`
carries partial elapsed time, and `resumed` carries the completed duration.
Only resumed observations contribute to completed pause statistics. Drain event
counts apply to the selected window; their cumulative per-operation counters
are reported as maximum observed snapshots, not summed window counts. Adapter
busy retries are self-reported fresh requests after a busy refusal, separate
from connection attempts. See
[ADR 013](adrs/adr-0013-compile-admission-metrics.md) for fixed vocabularies
and measurement boundaries. The existing trust, query-cap and history limits
still apply.

## Install or upgrade

The command is installed with the build-limits package. Provision or upgrade a
managed host with the repository's `make site` workflow. Package upgrades use
the existing drained supervisor restart sequence: check `build-limits-status`,
wait for held tokens, queued requests and running groups to clear, and arrange
a quiet period before applying the update. Restarting the supervisor terminates
its admitted compiler groups.

## Query the available history

For example, query one day of supervisor and adapter records as JSON:

```bash
build-limits-metrics --since 1d --max-records 10000 --source all --json
```

`--since` accepts a positive duration in seconds, minutes, hours, days or weeks.
`--max-records` accepts 1 through 100,000. `--source` accepts `all`,
`supervisor` or `adapter`. The default values are `1h`, `10000` and `all`. The
command queries records matching `BUILD_LIMITS_SCHEMA=1`.

An empty readable window returns success with a warning. A query failure
returns an error. The truncation flag warns that the cap was reached; it does
not imply that the journal contains every event from the requested period.

## Trust and history limits

Supervisor records are accepted only when journald supplies the exact
`_SYSTEMD_USER_UNIT=buildlimits-supervisor.service` field. Adapter records are
self-reported and do not have that unit requirement. The raw query below shows
matching journal records before the command applies these trust rules:

```bash
journalctl --user BUILD_LIMITS_SCHEMA=1 -o json
```

Journald rate limits and retention can lose history. Adapter records may also
be missing when an adapter runs outside the user manager and journald does not
split journals for each user. The metrics command provides no durability or
retention guarantee.

## Further reading

- [Users' guide](users-guide.md#metrics) for command options and report fields.
- [ADR 013](adrs/adr-0013-compile-admission-metrics.md) for the schema and trust
  rules.
- [Descriptor headroom migration note](
  migration-0.2.0-build-limits-descriptor-headroom.md) for the existing
  build-limits supervisor upgrade procedure.
