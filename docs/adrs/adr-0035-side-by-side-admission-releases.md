# ADR 0035: Install admission releases side by side

## Status

Accepted on 2027-01-01. This supersedes the decision of
[ADR 0022](adr-0022-adopt-standalone-buildlimits.md) that the `admission` role
installs the package as a uv tool in uv's own tool directory. The rest of that
decision stands.

## Context

The role moved to a new pin with `uv tool install --reinstall --force`. uv
removes the tool environment and its links, then builds and links the new one.
Cargo runs `build-limits-rustc` for every compiler invocation, so a compile
that started during the install failed because the command was not there. A
measurement with uv 0.11.21 found a window of 0.35 to 1.9 seconds for each
upgrade or rollback (issue 157).

## Decision

Each build is installed in its own directory, named for the first 12 digits of
the commit and the Python version, under `admission_releases_dir` (by default
`buildlimits-releases` in the XDG data directory). uv is given a tool directory
and a private bin directory inside it, so it never touches the public links.

Those links go through one `current` link. Moving to another release is a
single rename. A console script's first line names its own release's
interpreter, so a running process stays on the release it started from.

The name is short for that interpreter line. uv 0.11.21 writes it directly only
while it is at most 127 characters, with no space (`format_shebang` in
`crates/uv-install-wheel/src/wheel.rs`); otherwise each script is a `/bin/sh`
wrapper and every compile starts a shell first. The role warns when that
happens. The receipt records the full commit, so two commits with one prefix
take different directories.

A release is switched to only after its `build-limits-status --help` has run.
It is built with `--compile-bytecode`: measured on the pinned package, a first
start of the compiler adapter took 104 ms against 141 ms without, for 7 MB more
per release.

A removal deletes the uv receipt first, so one that is stopped part way never
leaves a release that looks whole. The role removes nothing outside
`admission_releases_dir`, apart from the environment an earlier version of the
role made in uv's tool directory.

A first run that moves off uv's tool directory and changes the pin would retire
the only install of the old commit. The role builds that commit as a release
first and records it as previous; where it cannot, it keeps the old environment
and says so.

The release that the links lead to is the active one; a release that is merely
present says nothing. A release is never rebuilt while a link leads into it or
a process runs from it. After the restarted supervisor has been verified, the
role keeps the current and previous releases and removes the others that
nothing runs from.

## Consequences

- `uv tool list` and `uv tool dir` no longer show the package.
- A rollback to the previous release needs no build and no network.
- The layout is an on-disk format that later role versions must read.
- A host keeps two installs, and more while a long compile holds an old one.
- The first run on an existing host moves it to the layout and restarts the
  supervisor once, even at an unchanged pin.

## Alternatives considered

- Keeping uv's tool directory and installing under another tool name: uv derives
  the name from the package.
- Copying or renaming a built environment into place: the scripts record
  absolute paths, so a moved environment does not run.
- Stopping builds for the install: a pin bump would then need a quiet host.
- Switching each public link separately: a stop part way would leave the
  commands on different releases.
