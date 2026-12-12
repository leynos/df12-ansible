# ADR-0019: Bound Molecule Scenario Scheduling

Renumbered from 0008 on 2026-11-23 (duplicate number).

## Status

Accepted

## Context

`make test-podman` runs 17 Rocky 10 Molecule scenario invocations. They lived
in separate role and collection directories, so Molecule's own `--workers`
option could not schedule them as one project. The Makefile therefore ran them
serially and reinforced that behaviour with `.NOTPARALLEL`.

The serial gate took roughly three hours on the 32-CPU, 70-GiB development
host. Much of that time consisted of independent image, DNF, uv, and container
waits. PR 46 had already isolated simultaneous top-level runs with a generated
`MOLECULE_INSTANCE_SUFFIX`, but the scenarios inside one run still shared that
suffix and one output stream. GitHub issues 54 and 163 identified the need to
document the isolation contract and assess bounded scenario concurrency.

Unbounded GNU Make parallelism is not suitable. A scenario failure must stop
new work, active scenarios must complete cleanup, the bash-completion
Molecule-plus-pytest lifecycle must remain atomic, and interleaved output from
several multi-minute runs is not useful evidence.

## Decision

Keep `make test-podman` as the authoritative gate and retain `.NOTPARALLEL` on
the public `molecule` and `test-podman` targets. Inside `make molecule`, use
the repository-owned `scripts/molecule_scenario_runner.py` scheduler to invoke
one private Make target per role and scenario.

The scheduler admits at most `MOLECULE_JOBS` processes. Its portable Makefile
default is `max(2, min(8, nproc // 4))`, which selects eight workers on the
reference host. `MOLECULE_JOBS=1` restores serial execution. Callers must not
combine the target with an external `make -j` or run several private scenario
targets themselves.

Each scenario receives a 40-character-or-shorter suffix derived from the
top-level `MOLECULE_INSTANCE_SUFFIX`, its ordered scenario number, and,
whenever sanitizing or truncating the identity would lose information, a digest
of the raw top-level identity. Platform names and fact caches continue to
consume `MOLECULE_INSTANCE_SUFFIX`, so concurrent scenarios and concurrent
top-level runs cannot collide. Each scenario writes to its own retained log
beneath `MOLECULE_LOG_DIRECTORY`.

An ordinary scenario failure stops admission of queued work but does not cancel
active scenarios; allowing their normal Molecule lifecycle to finish is the
strongest cleanup guarantee. `SIGINT` and `SIGTERM` are forwarded to every
active process group, including the bash-completion shell whose trap destroys
its retained fixture. After any non-zero or interrupted child exit, the
scheduler also invokes that scenario's exact private destroy target with the
same suffix. It waits for active children and explicit cleanup before printing
a stable summary. It returns the first scenario failure or `128 + signal` after
interruption.

Shared uv caches, Podman image storage, and collection source paths remain
shared. They are respectively lock-protected, managed by Podman, and read-only
during scenario execution. Before admitting workers, `make molecule` installs
`ansible/requirements.yml` through one serial `ansible-galaxy` preflight. This
keeps concurrent Molecule dependency stages from racing to populate
`~/.ansible/collections` on a fresh host. The conservative worker default and
full-suite benchmark are the safeguards against harmful resource contention.

Acceptance testing on the 32-CPU reference host ran three serial and three
three-worker full suites. Every run passed all 17 scenarios and left no
matching Podman containers. The serial median was 7,095.16 seconds; the
three-worker median was 2,560.07 seconds, a 63.92% reduction. Observed load and
available memory remained within the plan's conservative thresholds, so the
computed default remains enabled.

## Consequences

- Positive: independent I/O-heavy scenarios can overlap without changing
  their role, driver, idempotence, verification, or cleanup contracts.
- Positive: one log per scenario keeps failures readable and preserves timing
  evidence.
- Positive: deterministic fake-runner tests cover worker bounds, fail-fast
  admission, active cleanup, signal forwarding, and suffix isolation without
  requiring Podman.
- Positive: `MOLECULE_JOBS=1` provides a diagnostic and constrained-runner
  escape hatch.
- Negative: the scheduler adds a small Python orchestration surface and private
  Make targets that must remain synchronized with the scenario inventory.
- Negative: active work is allowed to finish after an ordinary failure, so a
  failed gate may take longer to return than immediate cancellation would.
- Neutral: `.NOTPARALLEL` remains intentional. It prevents caller-selected GNU
  Make concurrency from multiplying the scheduler's explicit resource bound.

## Addendum: the current inventory and evidence

Logged 2026-09-11. The decision above is unchanged; this records what has moved
around it since it was accepted, so the numbers in `Context` and `Decision` are
not read as current.

### Inventory

`Context` describes 17 scenario invocations, which is the inventory the
decision and its benchmark were measured against. Two scenarios have joined the
repository since: `mcp_cli` (2026-08-21) and the agent-tools Playwright
migration (2026-09-10). The scheduler therefore admits 19 private scenario
targets now. The benchmark comparison stays valid as a measurement of the
scheduler itself, because it contrasts serial and parallel runs over one and
the same inventory rather than across inventories.

### Evidence on the current revision

- The serial gate is evidenced in CI. Workflow run `34548015620` (the
  `Molecule` workflow's `Rocky 10 Podman scenarios` job) ran the repository's
  `make test-podman` unchanged against head `c1a9db69` and reported `success`.
  Its banner records `MOLECULE_JOBS=1`, and all nineteen scenarios reported
  `PASS`. The default then in force was `max(nproc // 10, 1)`, which made that
  four-core runner serial, so the run evidences the serial path on a host that
  can start systemd containers. The current default
  `max(2, min(8, nproc // 4))` admits two scenarios on the same runner, a
  consequence no recorded run covers yet.
- The parallel path is evidenced locally for the eighteen scenarios that do
  not need systemd: `make test-podman MOLECULE_JOBS=3` exited `0` on the 32-CPU
  host, with eighteen `START` and eighteen `PASS` rows, eighteen distinct
  instance suffixes, and a summary block in exactly the scheduled order. The
  invocation overrides the target list, so it is supplementary evidence for the
  parallel path rather than the gate itself.
- The full nineteen-scenario parallel run has not been reproduced on that host.
  It cannot start a systemd container at all, because the per-user inotify
  instance budget is exhausted by a process outside this work and `podman run`
  fails with `inotify_init1(): Too many open files`. The gap is an
  infrastructure limitation of the host, recorded rather than reported as a
  pass; the behaviour it would exercise is covered by the eighteen-scenario
  parallel run and by the deterministic fake-runner suites.

### Saturation and scenario order on the Ubicloud shape

The worker bound moved with the lane to Ubicloud, so it was re-measured. The
tables that follow are the evidence for the two decisions the developers' guide
states: the bound stays at two, and the Makefile's scenario order stays as it
is.

Four instrumented runs on `ubicloud-standard-2` carried the same twenty
scenarios, two of them with the bound at two workers and two with it at four.
"Scenario wall" is the scheduler's own elapsed time; "job wall" includes
checkout, the tool install and the cache steps.

| Run         | Workers | Scenario wall | Job wall | Mean busy share | Peak load | Min free memory | Min free disk |
| ----------- | ------- | ------------- | -------- | --------------- | --------- | --------------- | ------------- |
| 34893160222 | 2       | 1,695 s       | 1,794 s  | 0.69            | 7.53      | 6,242 MiB       | 5.52 GiB      |
| 34899706377 | 2       | 1,806 s       | 1,977 s  | 0.72            | 7.63      | 6,483 MiB       | 5.51 GiB      |
| 34896371107 | 4       | 1,718 s       | 1,935 s  | 0.92            | 11.76     | 5,974 MiB       | 5.26 GiB      |
| 34902710407 | 4       | 1,455 s       | 1,621 s  | 0.91            | 10.48     | 5,950 MiB       | 5.42 GiB      |

Two workers leave the shape about thirty per cent idle. Four workers fill it,
raising the mean busy share from about 0.70 to 0.92, but convert the idle share
into contention rather than throughput: the per-scenario times below are 1.24
to 2.47 times their two-worker values. The four-worker pair ran 1,455 s and
1,718 s against the two-worker pair's 1,695 s and 1,806 s, a nine per cent
improvement on the means that two runs per configuration do not separate from
the spread inside each pair.

The GitHub column is a `main` run of the same twenty scenarios at the same
bound of two (run 34907653233); the Ubicloud columns are the means of the two
runs at each bound. The Ratio column is the four-worker wall time divided by
the two-worker wall time.

| Scenario                           | GitHub, 2 | Ubicloud, 2 | Ubicloud, 4 | Ratio |
| ---------------------------------- | --------- | ----------- | ----------- | ----- |
| `agent-tools`                      | 504 s     | 526 s       | 1,149 s     | 2.19  |
| `packages`                         | 293 s     | 406 s       | 503 s       | 1.24  |
| `mcp-cli`                          | 369 s     | 365 s       | 607 s       | 1.66  |
| `uv-tools`                         | 304 s     | 277 s       | 551 s       | 1.99  |
| `rust-crates`                      | 300 s     | 263 s       | 403 s       | 1.54  |
| `user`                             | 185 s     | 210 s       | 428 s       | 2.04  |
| `coderabbit-cli`                   | 134 s     | 181 s       | 345 s       | 1.91  |
| `node-packages`                    | 133 s     | 124 s       | 298 s       | 2.39  |
| `agent-tools-playwright-migration` | 106 s     | 119 s       | 176 s       | 1.48  |
| `sccache-user`                     | 111 s     | 109 s       | 226 s       | 2.06  |
| `goose`                            | 127 s     | 104 s       | 176 s       | 1.69  |
| `rustup`                           | 112 s     | 102 s       | 162 s       | 1.59  |
| `system`                           | 114 s     | 100 s       | 205 s       | 2.05  |
| `deepseek-tui`                     | 116 s     | 99 s        | 159 s       | 1.60  |
| `shellcheck`                       | 115 s     | 91 s        | 224 s       | 2.47  |
| `bash-completion`                  | 91 s      | 78 s        | 135 s       | 1.72  |
| `dafny-rocky10-update`             | 93 s      | 72 s        | 112 s       | 1.55  |
| `dafny`                            | 85 s      | 67 s        | 100 s       | 1.50  |
| `cursor-cli`                       | 79 s      | 61 s        | 118 s       | 1.94  |
| `paths`                            | 70 s      | 53 s        | 88 s        | 1.66  |
| Total                              | 3,442 s   | 3,407 s     | 6,163 s     | 1.81  |

At two workers this shape runs the scenarios in the time the GitHub-hosted one
did: 3,407 s of scenario work against 3,442 s, with no scenario materially
adrift. At four, the total rises to 6,163 s. The disk floor also tightens from
5.5 GiB to 5.3 GiB, and free disk is the binding constraint on this shape
rather than memory, because each additional worker is another Rocky container
with its own DNF cache. Every reading stayed between 5.26 GiB and 5.52 GiB
free, and available memory never fell below 5,950 MiB (5.8 GiB) of 7.9 GiB, so
neither reading supports a larger shape.

### The run-to-run spread, and the profiling baseline

Logged 2026-10-14. The conclusion drawn from these readings is in the
developers' guide, "The run-to-run spread is large"; the per-run identifiers
are recorded here so the guide carries the policy and this record carries the
numbers.

Six ordinary required runs of the `Molecule` workflow, each on the same
23-scenario inventory at a worker bound of two on `ubicloud-standard-2`
(`processor_count` 2). Two are `push` runs on `main`; four instrumented
observations are `pull_request` runs on this branch before subsequent merges.
The event differs because the branch did not exist when the two baseline runs
were taken, and it is recorded here rather than glossed, because `main` runs
carry no branch-specific change. The first instrumented observation is distinct
from the later
[recorded comparison baseline](../developers-guide.md#profiling-molecule-scenarios)
(run 38567421352 in the site repository). "Scenario step" is the workflow's
`Run Molecule scenarios` step; "job span" and "run span" include checkout, tool
install, cache steps and teardown.

| Observation  | Event          | Commit                            | Run         | Scenario step | Job span | Run span | Artefact |
| ------------ | -------------- | --------------------------------- | ----------- | ------------- | -------- | -------- | -------- |
| Before       | `push` to main | `c38a0996`                        | 38194229553 | 3,470 s       | 3,513 s  | 3,532 s  | 138 kB   |
| Earlier      | `push` to main | `9f24a9b3`                        | 38048892372 | 2,740 s       | 2,795 s  | 2,813 s  | 135 kB   |
| Instrumented | `pull_request` | `82cd4023` (merges as `946da2fa`) | 38287375166 | 3,573 s       | 3,633 s  | 3,665 s  | 233 kB   |
| Instrumented | `pull_request` | `ac3edfc7`                        | 38484907792 | 3,100 s       | 3,175 s  | 3,197 s  | 235 kB   |
| Instrumented | `pull_request` | `99fb9395`                        | 38509637677 | 3,011 s       | 3,061 s  | 3,124 s  | 232 kB   |
| Instrumented | `pull_request` | `6d820c35`                        | 38515567373 | 2,965 s       | 3,019 s  | 3,083 s  | 232 kB   |

The two uninstrumented runs differ by 730 s of scenario step time with nothing
added or removed, and 22 of the 23 scenarios were slower in the later one. That
is runner and network drift, not a repository change. The same drift means the
instrumented run's 103 s over the base cannot be attributed to the callback:
the change sought is smaller than the variation already present without it.

**Four instrumented runs make the comparison a distribution rather than a
pair.** Their scenario steps are 3,573 s, 3,100 s, 3,011 s and 2,965 s — a span
of 608 s on an unchanged tree — against the uninstrumented pair's 3,470 s and
2,740 s, a span of 730 s. Three of the four instrumented steps fall inside the
uninstrumented range; the first exceeds its upper end by 103 s, and the fastest
sits 225 s above the lower end and 505 s below the upper. One property follows
without depending on the sample size being large: a gap of 473 s between two
runs occurred with the callback present in both, so no whole-run difference of
that size can be attributed to it. The same spread is why whole-run comparison
cannot resolve the callback's own runtime cost at this sample size, and no
bound for that cost is quoted anywhere in this record. The artefact accounting
below is the direct measurement.

The four instrumented runs also bound the artefact cost tightly: 233, 235, 232
and 232 kB against 138 and 135 kB uninstrumented. Against the earlier of the
two uninstrumented runs the added bytes are 97, 99, 97 and 96 kB; against the
later, 95, 97, 94 and 94 kB. The increment is therefore bounded between 94 and
99 kB whichever baseline is used, and it does not track scenario duration — the
fastest run added the fewest bytes. The profiling step itself took under a
second in all four. Those are direct measurements of the feature's output and
of the reporting step; they are not a measurement of what the callback costs
the scenarios to run.

The first instrumented run is the baseline for the profiling work (issue #287).
Its `TASKS RECAP` blocks and per-task lines are the first task-level evidence
this lane has produced. The measured task time concentrates sharply: seven
scenarios account for 77% of it.

| Scenario         | Measured task time | Share of the run |
| ---------------- | ------------------ | ---------------- |
| `admission`      | 1,127 s            | 17.6%            |
| `deepseek-tui`   | 870 s              | 13.6%            |
| `mcp-cli`        | 768 s              | 12.0%            |
| `uv-tools`       | 657 s              | 10.3%            |
| `agent-tools`    | 618 s              | 9.6%             |
| `packages`       | 486 s              | 7.6%             |
| `rust-crates`    | 405 s              | 6.3%             |
| All 23 scenarios | 6,405 s            | 100%             |

The slowest single tasks in the first instrumented run are `deepseek_tui`'s
converge-time package installer (769 s) and `packages`' RPM install (390 s), so
a future optimization issue should start there rather than from the scenario
totals. Both are package installs whose duration is set by the network and the
RPM mirrors rather than by the playbook, and the later runs show how far that
varies: across four instrumented runs the same `deepseek_tui` installer took
769 s, 103 s, 1,191 s and 1,150 s — an 11.6× spread between two runs of an
unchanged step. The spread is not monotonic: the two most recent runs agree
within 4% (1,191 s and 1,150 s), so a nearby pair can look reproducible while a
pair four runs apart differs by an order of magnitude. The two slowest tasks
were 18.1%, 8.0%, 27.2% and 27.0% of measured task time across the four.

That the ranking is unstable is now the well-supported reading rather than a
caution, and the inversion is in the *leader*, not merely the margins. The
`deepseek_tui` installer is the slowest task in three of the four runs (769 s,
1,191 s, 1,150 s) but only second in the second run, where `packages`' RPM
install took 350 s against the installer's 103 s. The margin between first and
second moves from 379 s to 247 s to 976 s to 941 s. **A single run's
slowest-task ranking is a hypothesis about where the time goes, not a
measurement of it**; the optimization issues that act on this should establish
the bottleneck from their own observations first, and should expect a single
pair of runs to be dominated by this spread.

The `Summarize Molecule profiling` step that renders these figures ran in one
second in the first two runs and under a second in the third and fourth. The
callback's output — in the first run 4,449 lines across the five shapes it
emits, accounting for 376,863 bytes of the 377,085-byte growth in the retained
logs, or 99.94%; in the second 4,553 lines and 385,283 bytes of 387,107, or
99.53% — is a direct measurement of the bytes and lines the feature adds.
**Whole-run comparison cannot resolve the callback's runtime overhead**,
because the spread between runs of an unchanged tree exceeds every difference
between them. It was therefore measured directly, away from the gate, with the
locked ansible-core 2.20.5 and `ansible.posix` 2.2.0. The per-task hook took a
median of 19 µs across seven in-process passes of 4,000 tasks. Enabling the
callback added a median of 36 ms to a one-task playbook across 183 alternated
pairs, whose differences have a standard deviation of 204 ms, a standard error
of about 15 ms. Run `42323925503` ran 213 actions and 2,814 tasks, so these
figures scale to about 8 s: 7.7 s of load and recap, and 0.05 s of hooks. For
scale, its scheduled scenario work was 8,958 s and its duration 2,680 s.

This is a scoped estimate of controller-side cost, not a measurement of CI
overhead and not an upper bound on it. It was taken on the 6-core development
host under a load average above 15, not on a CI runner, and it scales the
one-row recap of the one-task playbook rather than measuring a 20-row recap.

Ordinary CI runs do not settle the question either. Twelve successful Molecule
runs on `main`, which has no callback, spent 1,980 s to 3,362 s in the scenario
step between 28 October and 7 November, with a median of 2,526 s. Twelve on
this branch spent 2,052 s to 3,318 s between 30 October and 7 November, with a
median of 2,655 s. The latest four medians reverse that order, at 2,781 s and
2,710 s. The two sets ran different trees and their ranges overlap, so they
show no increase distinguishable from run-to-run spread, and they do not
establish that none exists.

Whether this evidence satisfies the requirement to avoid materially increasing
normal gate runtime is therefore a judgement for the issue's owner. No figure
here shows the overhead to be material.

Those two tasks are also why the recap-row reader is worth a note here. The
callback pads a summary row's name to a fixed width and right-aligns the
duration in a field beside it, so the dashes between the two are fill and
either field overflowing consumes them: a name wider than its field leaves one
dash, and a duration of 100 seconds or more leaves none. Both of the slowest
tasks above carry exactly one. A reader that required a run of dashes would
drop them, undercount the summary, and report the callback as having truncated
a summary it printed in full — losing precisely the rows a reader consults the
recap table for.

**That defect reached CI on both instrumented runs, and its published artefacts
carry it.** The `profile.json` each run uploaded flags those two `converge`
actions as truncated and records 1,574 preview rows; re-reading the same
retained logs returns both rows and clears both flags. It is worth reading as a
caution about the limitation note rather than only as a parser bug: a
`truncated` flag that can be raised by the reader's own overflow is
indistinguishable at the point of use from the callback's genuine
`output_limit` truncation, and both fire on `converge` actions, so no single
run separates them. Both runs agree — 213 actions each, 21 genuinely over the
20-task cap, the same two false flags — which is what makes the corrected
reading a measurement rather than a fix confirmed on its own example. The
genuine flags stand: the recap is a slowest-tasks view bounded per play, and
the complete per-task evidence is the timestamped lines the summary reports
separately.

### The order measurement

The scenario order was measured separately. It follows the Makefile list with
the longest scenario, `admission`, last. A longest-first order looks better on
paper: simulated on the median scenario times with two workers, it cuts the
scheduler wall from 2,678 s to 2,371 s. Heavy scenarios slow each other down
when they run side by side, and longest-first is the order that pairs them.

The baseline is the five most recent successful `main` runs when the order was
measured (37876515828, 37884599571, 37927645225, 37977146542 and 37992165269):
job walls of 2,652 s, 2,623 s, 2,738 s, 4,328 s and 2,901 s, median 2,738 s.

Those five runs carry the current twenty-three scenarios at two workers (the
twenty-scenario tables above predate the three scenarios added since,
`admission` among them). Their median scheduler wall is 2,688 s, the median job
wall 2,738 s, and the median scenario times are:

| Scenario                               | Median  |
| -------------------------------------- | ------- |
| `admission`                            | 697 s   |
| `mcp-cli`                              | 635 s   |
| `agent-tools`                          | 554 s   |
| `uv-tools`                             | 486 s   |
| `packages`                             | 332 s   |
| `rust-crates`                          | 306 s   |
| `user`                                 | 190 s   |
| `coderabbit-cli`                       | 141 s   |
| `node-packages`                        | 129 s   |
| `deepseek-tui`                         | 124 s   |
| `goose`                                | 121 s   |
| `rustup`                               | 105 s   |
| `sccache-user`                         | 104 s   |
| `agent-tools-playwright-migration`     | 102 s   |
| `shellcheck`                           | 94 s    |
| `system`                               | 88 s    |
| `guildmaster`                          | 83 s    |
| `agent-tools-rocky10-codegraph-daemon` | 81 s    |
| `bash-completion`                      | 79 s    |
| `cursor-cli`                           | 77 s    |
| `paths`                                | 56 s    |
| `dafny-rocky10-update`                 | 56 s    |
| `dafny`                                | 51 s    |
| Sum of medians                         | 4,691 s |

The longest-first branch ran at two workers three times:

| Run         | Job wall | Scheduler wall | Mean busy share | `admission` |
| ----------- | -------- | -------------- | --------------- | ----------- |
| 38008228463 | 3,304 s  | 3,245 s        | 0.727           | 1,331 s     |
| 38008226423 | 3,053 s  | 3,005 s        | 0.757           | 1,232 s     |
| 38015146692 | 2,644 s  | 2,598 s        | 0.663           | 1,190 s     |

The first two ran at the same time as each other, which may have added noise;
the third ran alone. Its job wall is 94 s under the median and inside the
baseline spread, so longest-first showed no saving. `admission` took 583 s to
697 s in Makefile order, where it runs at the tail beside lighter scenarios,
and 1,190 s to 1,331 s when longest-first paired it with `mcp-cli` or
`agent-tools`. The scenario sum rose from 4,691 s to between 5,158 s and 6,445
s, so the idle time the order removed was paid back as contention. At two
workers on this shape the Makefile order is already close to the best measured,
and the heavy scenarios (`admission`, `mcp-cli`, `agent-tools`, `uv-tools`)
must not be paired. The three-worker bound was not tried, for the same reason.

## Addendum: local worker default and CI bound

Logged 2026-10-29. This addendum supersedes the original local worker formula;
the benchmark and CI measurements above remain historical evidence for the
configurations they describe.

The Makefile and scheduler now default to `max(2, min(10, nproc // 3))`. This
selects eight workers on a 24-CPU host and ten on a 32-CPU host, while
retaining a minimum of two and a cap of ten. The CI workflow uses an explicit
default of four workers; its workflow dispatch input remains available for
sizing runs. The CI value is a policy default, not a new measurement result.
