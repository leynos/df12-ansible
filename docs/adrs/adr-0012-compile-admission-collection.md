# ADR 012: Provision compile admission from a reusable collection

## Status

Accepted on 2026-09-27. This refines the Ansible integration in
[RFC: Transparent concurrent Cargo compilation limits](../rfc-concurrent-build-limits.md),
which proposed two site-local roles, and applies
[ADR 002](adr-0002-collection-boundary.md) to it.

**Update (2026-10-19):** the package this decision concerns now lives in
[leynos/buildlimits](https://github.com/leynos/buildlimits) and is installed
from there at a pinned commit; see
[ADR 0022](adr-0022-adopt-standalone-buildlimits.md). The collection boundary
below is unchanged; the `admission` role no longer stages a vendored package,
and the `python/build_limits` directory named under Decision has been replaced
by the external package.

## Context

The RFC placed all provisioning in site-local `build_limits_host` and
`build_limits_user` roles and said no new configuration module was needed. The
implementation separated three kinds of work.

- Installing a pinned guildmaster package, setting its capacity and verifying
  the running daemon depends on nothing in this site's inventory.
- Running an owner's admission supervisor and managed sccache server needs
  only a package source, an owner and a few settings.
- Handing compiler wrappers over and giving them back needs a record of each
  setting's earlier value, a refusal to drop unknown wrappers, and a
  restoration that leaves settings changed since alone. Expressing that record
  in playbook logic would spread one invariant across many tasks.

Only the choice of owner, agents, files and enablement flags belongs to this
site.

## Decision

Add the `df12.buildlimits` collection for development-host primitives that are
neither agent configuration nor package management.

- The `guildmaster` role installs the pinned package, sets the capacity,
  authorizes clients through `guild`, and activates and verifies the service.
  It restarts the daemon only after draining the pool's users.
- The `admission` role installs the adapters and runs the owner's supervisor
  and managed sccache server as user services, verifying that the running
  supervisor holds the device group.
- The `handover` role applies the handover plan with the existing
  `df12.agent_configs` structured modules, so every shared file keeps one
  writer, and owns the environment files it writes.
- The `guildmaster_info` module reports the pool without opening its device.
  The `compiler_wrappers` module plans the handover and keeps its record, but
  writes no configuration file.

The site-local `build_limits_host` and `build_limits_user` roles remain, as the
RFC named them. They supply the owner, the agents' settings files, the
environment files and the flags, `dev_env_build_limits_provision` and
`dev_env_build_limits_enabled`. The package pins live with the `guildmaster`
role, because they describe the reviewed release rather than this site.

The collection is named `buildlimits` rather than `build_limits`. Its directory
would otherwise share a name with the `python/build_limits` package, and the
Skylos dead-code gate resolves module names by path; the name also matches the
`buildlimits` unit names.

## Consequences

- The collection depends on `df12.agent_configs` for the structured
  modules, as `df12.packaging` already does.
- `make ansible-lint-site` covers only site-local roles, so the collection's
  roles and scenarios are linted directly with `ansible-lint`, as for other
  collection roles.
- The `guildmaster` scenario cannot run a pool in a rootless container, which
  cannot expose CUSE. It checks installation, configuration and the refusals
  instead. The running pool remains covered by the guildmaster-rpm guest tests
  and by the RFC's host acceptance gate.
- A new wrapper value on a host stops the takeover until it is added to
  `build_limits_user_replaceable_wrappers`. That is deliberate: dropping an
  unknown wrapper would change what the owner's builds run.

## Addendum: stale user-manager recovery (2026-11-30)

Site issue 252 showed that the first provisioning run could not complete on a
host whose owner already had a lingering user manager. The grant of `guild`
changes the account database, but the running `user@UID.service` keeps the
credentials it started with, and every service it starts inherits them. The
admission supervisor then failed with `Permission denied: '/dev/guild'`, and
only an operator restart of the manager recovered the host.

The boundary below is unchanged, but the roles now own two consequences of it.

- The `guildmaster` role decides from the running manager's process
  credentials, never from the account database or from the grant's `changed`
  result. It gains a `clients` task entry point that grants the group and then
  replaces a stale manager exactly once, draining the client's configured user
  units and proving the replacement manager's credentials and readiness before
  returning. A manager that already holds the group is never restarted, and
  check mode reports the change without interrupting a build.
- The `admission` role refuses a manager whose credentials lack the device
  group before it installs any unit, and reports the automatic recovery for
  callers that use the privileged role and the manual restart for standalone
  callers. Both roles share one credential predicate through the
  `user_manager_info` module and the `process_has_group` filter, which accept
  the filesystem GID or a supplementary group, which a Linux file access check
  uses.

Restarting the manager replaces every service it runs, so the drain and
holder-scan policy already required for a pool restart applies to it as well.
Enabled user units return with the new manager; transient and manually started
units outside the configured drain list are terminated with it. Interactive SSH
sessions are separate scopes and are not ended. The role never changes linger
state, which remains the `user_linger` role's responsibility.

## Addendum: opt-in priority admission (2026-12-17)

Admission stays first-in, first-out by default. The `admission` role now lets a
host opt in to a second policy, `gating`, through `admission_priority`. Under
it, procedural-macro and build-script compiles may overtake queued work,
because other crates must wait for their output and holding them back leaves
compile slots idle later in the same build.

Overtaking is bounded for each request. A request that has been overtaken
`admission_priority_max_bypass` times is protected from any further overtaking,
so ordinary work cannot starve. The bound is a whole number from 1 to 1000 and
defaults to `4`, as the package's own does.

The role renders the two keys only while the policy is `gating`, because a
supervisor that predates them refuses to start on an unknown key. A host must
therefore run a package pin that includes leynos/buildlimits#121 before it
turns the policy on. The collection boundary is unchanged: the package owns the
queue and the classification of compiles, and the role only carries the host's
choice.

## Addendum: bounding the sccache server's memory (2027-01-01)

Cache-miss compiles run inside the managed sccache server's unit, so a host can
opt in to `MemoryHigh`, `MemoryMax`, `MemorySwapMax` and `OOMPolicy` for it.
Every setting is unset by default, because the right figures depend on the slot
count and the crates built, and a wrong ceiling fails builds. The role does not
choose an `OOMPolicy`: systemd's default, `stop`, takes the server and every
compile it holds down, while `continue` leaves the choice of what dies to the
kernel. An operator who sets a ceiling chooses between them.

The settings live in a drop-in, not in the unit template. A template change
queues the graceful supervisor restart, and a memory limit can be applied to a
running unit without one.

systemd 257 reports a drop-in's new values after a `daemon-reload` without
writing them to the running unit's control group. The role reconciles this with
`systemctl --user set-property --runtime`, removes the runtime drop-ins that
command writes, and reloads. The kernel keeps the limits, and nothing is left
to override later changes. The values are recorded in the same runtime
directory before they are written, so that a process killed in between does not
leave limits in force that no run can recognize as the module's own. Ownership
rests on the value, so the same value set again by an owner with `set-property`
after such a kill is taken for the module's; that limit is accepted, and a
persistent drop-in avoids it.

`buildlimits.slice` is not bounded. It also holds the supervisor, and the
kernel could choose the supervisor as the victim of a limit on the slice.
Admitted compiler groups run in their own scopes with their own ranking.

Four rules govern how the role applies the settings:

1. With every setting unset and no drop-in of the role's own, it does nothing:
   no query, reload or kernel write. A run with `admission_activate: false`
   therefore neither writes nor removes the drop-in.
2. An override wins. When the manager reports something other than a requested
   value, the run fails and names it; the role does not remove another party's
   setting, and withdraws its own.
3. The rule for whether a running server fits a new `MemoryMax` is stated once,
   in the module. A unit whose memory cannot be read does not fit.
4. Reading is separate from writing: check mode only reads.

Because the first rule leaves the drop-in as the only record of what the role
manages, a withdrawal empties the file, reconciles the kernel and removes the
file last. A drop-in that an interrupted run left unloaded is checked against
the running server before the role's first reload of the manager; a reload by
anyone else in that gap cannot be prevented.
