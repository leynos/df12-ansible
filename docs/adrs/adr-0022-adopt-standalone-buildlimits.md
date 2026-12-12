# ADR 0022: Install compile admission from the standalone buildlimits package

Renumbered from 0015 on 2026-11-23 (duplicate number).

## Status

Accepted on 2026-10-19. This supersedes the packaging parts of
[ADR 011](adr-0011-sccache-under-compile-admission.md), [ADR 012](adr-0012-compile-admission-collection.md)
and [ADR 013](adr-0013-compile-admission-metrics.md) that place the package at
`python/build_limits` and stage it from the controller. Their decisions about
cache accounting, the collection boundary and metrics stand.

## Context

The compile-admission supervisor began in this repository as the vendored
package `python/build_limits`, with import name `build_limits` and distribution
`build-limits`. The `admission` role rsynced that tree from the controller to
`~/.local/src/build-limits` and ran `uv tool install` on it. The package has
since been extracted to
[leynos/buildlimits](https://github.com/leynos/buildlimits), with import name
`buildlimits`, distribution `buildlimits` and a Python 3.14 floor. Development
continues there: stale-drain recovery and the deadline for visible roots (its
pull requests 10 and 12), a graceful supervisor restart (pull request 14, its
ADR 001) and clearer status wording (pull request 15) landed after the import
(pull request 9).

Two copies cannot both be authoritative. The vendored copy no longer receives
fixes, and the staging machinery existed only to move it. On 2026-10-19 the
host was moved to the standalone package by hand, from a staged tree of one
commit. Provisioning must own that install so that a role run reproduces it and
does not regress it.

## Decision

Install the package from its own repository, at one pinned commit.

- The `admission` role runs
  `uv tool install --python 3.14 --reinstall --force "buildlimits @
  git+https://github.com/leynos/buildlimits@<commit>"`.
  The commit is the role's `admission_package_rev` default, the only place the
  repository names it, and it must be a full 40-digit lower-case commit.
- uv's receipt in the tool environment records the requirement and the
  interpreter, and the role compares against it. A matching install with every
  console script resolving changes nothing; any other state reinstalls and
  notifies the supervisor restart.
- The restart handler runs
  `systemctl --user restart buildlimits-supervisor.service`. From the pinned
  release that is graceful, so the handler replaces the assert-only guard that
  required an operator to stop both services first. Two refusals stay, before
  the restart: starting admission over a live cache while the supervisor is not
  running, and switching to direct mode under a live cache.
- The role removes the vendored package's `build-limits` tool environment and
  its staged source after the supervisor is verified on the new code. It
  removes the environment as a directory, never with uv's tool removal, because
  the old and new receipts name the same six console-script paths and the
  removal command would delete the links the new tool owns.
- The units keep the contract that buildlimits documents for its graceful
  restart. The repository pins it with a rendered-template test
  (`tests/test_buildlimits_unit_contract.py`).
- The controller-to-host `rsync` machinery is retired with the staging it
  served: the role's preflight and transfer, the `rsync` tool prerequisites in
  the Makefile, the host package, the `ansible.posix` dependency of the
  collection and their tests.
- The vendored package and the gates built for it are removed in a follow-up
  change, so that the behaviour change and a 220-file deletion are reviewed
  separately.

## Consequences

- Bumping the package is a one-line change and a role run. The developers'
  guide records the procedure, including reading the release's unit-file notes.
- The managed host needs `git` and network access to GitHub when the pin
  changes. The controller needs neither `rsync` nor a checkout of the package.
- The first restart off a host that still runs a release from before the
  graceful restart is that release's own disruptive stop. Operators pause
  builds for that restart only.
- The unit contract is now owned in two places, buildlimits' tests and this
  repository's. A change to the contract upstream must be mirrored here; the
  users' guide of the pinned release is the authority.
- Provisioning tests of the package's behaviour move upstream. This repository
  keeps the role contract, the harness behaviour tests of the install decisions
  and the Molecule scenario, which runs the real package under real systemd.

## Addendum: cache-outcome retention and a seventh console script (2026-12-06)

The standalone package now exposes `build-limits-outcome-archive` and the
`cache_outcomes_max_age_days`, `cache_outcomes_max_bytes`,
`cache_outcomes_max_records`, `cache_outcomes_archive_headroom_bytes` and
`cache_outcomes_archive_preset` settings. The vendored receipt's six paths
remain a strict subset of the new package's seven console scripts, so the
retirement decision and its directory-based removal still hold.

The admission role installs the archive oneshot and its daily timer disabled by
default. It enables them only when recording, sccache mode and a segmented byte
budget are configured, after the running supervisor reports the rendered
retention policy. The reference host enables them with a 30-day,
15,000,000,000-logical-uncompressed-byte, uncapped policy. The original
decision is otherwise unchanged.
