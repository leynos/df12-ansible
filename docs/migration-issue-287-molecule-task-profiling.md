# Migrating to Molecule task profiling

## What changes

Every Molecule scenario now enables the `ansible.posix.profile_tasks` callback,
so each retained scenario log carries a duration line per task and a
`TASKS RECAP` table per play. Two targets turn a finished gate's logs into a
report:

- `make molecule-profile` prints the profiling summary and writes
  `profile.json` beside the logs.
- `make molecule-fingerprint` writes `environment-fingerprint.json` beside the
  logs.

In CI, the Molecule workflow runs both after the gate, appends the summary to
the run page, and uploads the two JSON files with the logs.

The gate's result does not change: neither target can fail it, and both exit
zero whatever they can read.

The scenario scheduler and both reporting targets no longer run on the host
`python3`. They run under `uv run --no-project --python $(PYTHON_VERSION)`,
Python 3.12 by default, which uv provides when the host lacks it, because the
scripts use Python 3.12 syntax. The host `python3` still runs the toolchain
report.

## Who is affected

- Anyone reading or parsing a retained scenario log. The logs now hold the
  callback's timestamp lines and recap tables between the playbook output.
- Anyone adding a Molecule scenario. Its `molecule.yml` must enable the
  callback as the existing scenarios do, or its tasks report no timings.
- Anyone whose host `python3` is older than 3.12, or who pinned the scheduler
  to it by overriding `MOLECULE_SCHEDULER_PYTHON`. Override `PYTHON_VERSION` to
  select another interpreter instead.
- Anyone running the reporting targets by hand. Each reads the log directory of
  the gate it describes, so it needs the same `MOLECULE_INSTANCE_SUFFIX`.

Hosts provisioned by the site playbook are unaffected: this change concerns the
repository's own test tooling, not managed-host configuration.

## Operator actions

Install the pinned collections so that `ansible.posix` resolves. Without it,
the callback does not load and the run prints only a warning:

```bash
make molecule-dependencies
```

Then give the gate and its reports one explicit suffix. The Makefile's default
suffix includes its process ID, so a later invocation without one reads a
directory no gate wrote:

```bash
export MOLECULE_INSTANCE_SUFFIX=local-profile-1
make test-podman
make molecule-profile molecule-fingerprint
```

The [users' guide](users-guide.md#task-profiling) explains how to read the
figures. The
[developers' guide](developers-guide.md#profiling-molecule-scenarios) explains
how to compare two runs.
