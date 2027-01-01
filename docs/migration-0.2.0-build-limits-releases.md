# Migration: admission releases installed side by side

The `df12.buildlimits.admission` role no longer installs the `buildlimits`
package into uv's tool directory. It installs each commit into its own
directory and switches the links in `~/.local/bin` between them, so that an
upgrade or a rollback does not remove the compiler adapters while builds are
running. See [ADR 0035](adrs/adr-0035-side-by-side-admission-releases.md).

## What happens on the first run

On a host that already has the package, even at the pinned commit, the role
builds the release beside the installed tool, moves the links to it and
restarts the supervisor gracefully. Builds may keep running: a process started
from the old environment keeps using it. Once the supervisor is verified, the
role removes the `buildlimits` directory from uv's tool directory. If a process
still runs from it, it stays until a later run.

Check mode reports the change without making it.

## What to change

- `uv tool list` and `uv tool dir` no longer show `buildlimits`. Anything that
  reads the environment or its receipt there must follow
  `<releases>/current/tools/buildlimits` instead, where `<releases>` is
  `admission_releases_dir`, by default `~/.local/share/buildlimits-releases`
  (`$XDG_DATA_HOME/buildlimits-releases` when that is set).
- Do not run `uv tool install` or `uv tool uninstall` for `buildlimits` on a
  managed host: either one takes over or deletes the links the role manages.

## Roll back

Set `admission_package_rev` to the earlier commit and run the play. If that
release is still installed, only the links move. The limits of the older
package itself still apply; see
[the adoption note](migration-standalone-buildlimits.md#roll-back).

To return to an earlier version of the role, run it: it installs the package as
a uv tool again and takes over the links. That version removes the command
links while it does so, so do it at a quiet point. Then delete the releases
directory.
