# Migrating to the locked Molecule toolchain

## What changes

`make molecule` and `make test-podman` no longer run Molecule and
`ansible-galaxy` from whatever the host or an unpinned `uv run --with`
resolved. Both now run them from two repository-owned uv projects, each with a
committed `uv.lock`:

- `tools/molecule` holds ansible-core 2.20.5, Molecule and the driver plugins.
  It serves the scenario runner and `ansible-galaxy`. Its `podman` and `docker`
  extras are mutually exclusive.
- `tools/molecule-bdd` holds ansible-core 2.18.6 and the pytest and pytest-bdd
  test set. It serves the bash-completion acceptance suite, the
  `test-bdd-compatibility` smoke, `make test` and `make typecheck`.

Every entry point runs `uv run --locked --project <path>`. A manifest that has
drifted from its lock makes the run fail with uv's
``The lockfile at `uv.lock` needs to be updated, but `--locked` was provided``
rather than resolving new versions behind the run.

## Who is affected

- Contributors who ran `make molecule` with a host-installed `molecule` and
  `ansible-galaxy` on `PATH`. Those commands are no longer used by default.
- Anyone passing `MOLECULE_PLUGINS_EXTRA`. The variable is retired, and `make`
  now refuses a non-empty value while it parses the Makefile.
- Scripts or shell profiles that set `MOLECULE_TOOLCHAIN_EXTRA` to a value that
  disagrees with `MOLECULE_DRIVER`. That combination is refused in the same way.

Hosts provisioned by the site playbook are unaffected: this change concerns the
repository's own test tooling, not managed-host configuration.

## Operator actions

Make sure the host provides the four prerequisites: `uv`, one working OCI
runtime (Podman or Docker), `rsync`, and a host `python3`, which runs the
toolchain report. Molecule itself needs no separate installation. The scenario
scheduler originally ran on the host `python3` too; the
[task profiling migration](migration-issue-287-molecule-task-profiling.md)
moved it to a uv-selected interpreter.

Remove any stale override from shell profiles, CI configuration or wrapper
scripts:

```bash
unset MOLECULE_PLUGINS_EXTRA MOLECULE_TOOLCHAIN_EXTRA
```

Select a driver with `MOLECULE_DRIVER` alone; the matching extra follows it.
Then materialize the locked environments, install the pinned collections, and
run the gate:

```bash
make molecule-toolchain
make molecule-dependencies
make test-podman
```

`make molecule-toolchain` prints a fingerprint summary of what each project
resolved. `make molecule-dependencies` runs it first anyway, so the explicit
call is only needed to inspect the toolchain on its own.

To run a host-installed Molecule deliberately, override the command rather than
relying on `PATH`:

```bash
make molecule MOLECULE=molecule ANSIBLE_GALAXY=ansible-galaxy
```

## Updating a locked dependency

Edit the project's `pyproject.toml`, regenerate its lock with
`uv lock --project tools/molecule` or `uv lock --project tools/molecule-bdd`,
and commit both files together. The developers' guide section
[The Molecule toolchain](developers-guide.md#the-molecule-toolchain) describes
the procedure and the checks that keep the locks honest.
