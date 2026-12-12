# Migrating to 1.2.5: bounded Molecule scenario scheduling

## What changed

`make molecule` and `make test-podman` ran the Rocky 10 Molecule scenarios one
after another. They now schedule the same scenarios through
`scripts/molecule_scenario_runner.py`, admitting at most `MOLECULE_JOBS`
scenarios at a time. Each scenario gets its own instance suffix, its own log
beneath `MOLECULE_LOG_DIRECTORY`, and its own matching destroy target.

The scenario inventory moved into the `MOLECULE_SCENARIO_TARGETS` variable and
became a set of private `molecule-scenario-*` Make targets. `make molecule`
remains the aggregate entry point, and `make test-podman` still wraps it.

Progress output changed shape. A run now prints one `START` line and one
terminal line per scenario, followed by a summary in inventory order, instead
of an interleaved stream from a single sequential run.

`MOLECULE_JOBS` bounds concurrency. The default at the time of this release was
`max(2, min(8, nproc // 4))`. The current local default is
`max(2, min(10, nproc // 3))`: a 24-CPU host runs eight scenarios at a time, a
32-CPU host runs ten, and a four-CPU runner runs two. CI sets a separate
default of four; its workflow dispatch input can override that value.

## Who is affected

- Anyone who invoked a private per-role Make target, or ran `molecule test`
  directly inside a role directory, as part of a scripted workflow.
- Anyone who parsed the output of `make molecule` or `make test-podman`.
- Anyone who relied on scenarios running in a fixed order, or on a single
  shared output stream.
- CI jobs that ran `make test-podman`: they keep working, but the runner's
  container names now carry a per-scenario suffix.

## Operator actions

### Default configuration

No action is required. `make molecule` and `make test-podman` keep their names
and their meaning, and the default worker count is chosen to stay inside the
reference host's resource budget.

### Restoring sequential execution

Set `MOLECULE_JOBS=1`. Every scenario then runs to completion before the next
is admitted, which is the previous behaviour exactly, including its output
ordering:

```bash
MOLECULE_JOBS=1 make test-podman
```

Use this for diagnosis, for a constrained runner, or when a scenario fails in a
way that is easier to read without a peer running beside it.

### Scripts that called private targets

Call `make molecule` instead, or the private target when running a single
scenario during development. If a script needs per-scenario results, read the
retained logs under `MOLECULE_LOG_DIRECTORY` rather than scraping stdout; each
file records one scenario's own output and is not interleaved with another's.

Do not run several private targets concurrently, and do not add `make -j`. The
scheduler applies the concurrency bound, the fail-fast admission rule, and the
cleanup guarantees; bypassing it discards them.

### Retaining evidence elsewhere

`MOLECULE_LOG_DIRECTORY` defaults to
`/tmp/dev-env-rocky-molecule-logs/<MOLECULE_INSTANCE_SUFFIX>`. Set it to a
durable path when the logs must outlive the run or the host:

```bash
MOLECULE_LOG_DIRECTORY=/var/tmp/molecule-logs make test-podman
```

### Accepting the new failure behaviour

A failing scenario no longer stops the run immediately. It stops admission of
queued scenarios, while scenarios already running finish their normal lifecycle
so their containers are torn down by Molecule itself. After any failed or
interrupted scenario, the scheduler also invokes that scenario's exact destroy
target with the same suffix, bounded by a ten-minute timeout. Expect a failing
run to return later than an immediate abort would, and expect it to exit with
the first failure, or with `128 + signal` after an interruption.

## Verifying the change

`make molecule` prints the resolved instance suffix, driver, worker count, and
log directory before it schedules anything, so the active configuration is
visible in the run itself. A completed run leaves one log per scenario:

```bash
MOLECULE_LOG_DIRECTORY=/var/tmp/molecule-logs make test-podman
ls /var/tmp/molecule-logs/"$MOLECULE_INSTANCE_SUFFIX"
```

Each file is named after the scenario target with a `.log` extension, and holds
that scenario's own output.

## Further reading

- [Users' guide](users-guide.md), section "Molecule Role Testing".
- [ADR-0019](adrs/adr-0019-bounded-molecule-scenario-scheduling.md), the design
  rationale for bounded scenario scheduling.
