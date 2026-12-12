# Migrating to the validated Molecule run identity

## What changes

`make molecule` and `make test-podman` now validate the run identity while
`make` parses the Makefile, before any recipe line runs.

- `MOLECULE_INSTANCE_SUFFIX` may contain only letters, digits, `.`, `_` and
  `-`, and may not be `.` or `..`. An empty value is accepted. Any other value,
  including one carrying a quote, a semicolon, whitespace, a newline or
  `$(...)` syntax, stops the run with an error that names the variable. Length
  is not checked there, so the guard itself accepts a long identity; keep it
  short anyway, because the value names the log directory and each worker's
  container, and those names are subject to filesystem and runtime limits. The
  scheduler caps each derived worker suffix at 40 characters, truncating a
  longer identity and appending an eight-hex-digit digest of the whole value,
  which makes a collision unlikely rather than impossible.
- `MOLECULE_EPHEMERAL_DIRECTORY` belongs to the scheduler. A command-line
  assignment, typed at the prompt or inherited through `MAKEFLAGS`, is refused
  for `make molecule`, `make test-podman` and any private scenario target the
  scheduler started.
- Each worker receives its derived suffix and the scheduler's ownership marker
  as assignments on the child Make's own command line, so an outer
  `MOLECULE_INSTANCE_SUFFIX` no longer reaches the workers. Concurrent workers
  keep distinct platform names, fact caches and ephemeral directories.

Neither refusal weakens a test or changes scenario behaviour. They stop an
invocation that would otherwise reach the shell or share another worker's state.

## Who is affected

- Anyone who sets `MOLECULE_INSTANCE_SUFFIX` to a value the scheduler would
  never produce, such as one with a space, a slash, a semicolon or a `$`. That
  value is now refused before a container is created.
- Anyone who passes `MOLECULE_EPHEMERAL_DIRECTORY` on the command line to name
  a shared state directory. It previously displaced the scheduler's per-worker
  directory; leave it unset and let the scheduler name each worker.
- Anyone running `make molecule-profile` or `make molecule-fingerprint` by
  hand: the suffix rules apply to those targets too, because the check runs
  while the Makefile is parsed.

Hosts provisioned by the site playbook are unaffected: this concerns the
repository's own test tooling, not managed-host configuration.

## Operator actions

Keep an explicit suffix to the safe alphabet, and export it once for the gate
and the reports that read its logs:

```bash
export MOLECULE_INSTANCE_SUFFIX=local-profile-1
make test-podman
make molecule-profile molecule-fingerprint
```

If a refused value came from a shell alias, a wrapper script or an exported
variable in your profile, remove it there. A private scenario target takes the
same alphabet.

Do not set `MOLECULE_EPHEMERAL_DIRECTORY`; the scheduler gives each worker its
own directory and removes it with the scenario.

The [users' guide](users-guide.md#retained-logs-and-progress) describes the
retained log layout and the profiling targets. The
[developers' guide](developers-guide.md) explains why the check is written with
make string functions rather than a shell probe.
