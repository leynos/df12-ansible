# RFC: Transparent concurrent Cargo compilation limits

- **Status:** Implemented; host activation awaits the acceptance gates in
  [Validation and rollout](#validation-and-rollout).
- **Date:** 2026-09-21; revised 2026-09-26 with findings from packaging and
  testing guildmaster; implemented 2026-09-27, as recorded in the
  [decision log](#decision-log).
- **Audience:** dev-env-rocky maintainers and development-host operators.
- **Package location:** the Python package this RFC describes as
  `python/build_limits` is now developed in
  [leynos/buildlimits](https://github.com/leynos/buildlimits) and installed
  from there at a pinned commit; see
  [ADR 0022](adrs/adr-0022-adopt-standalone-buildlimits.md). References below
  to the vendored path record the design as implemented on 2026-09-27.

## Summary

Use guildmaster as a machine-wide admission pool, with admission attached
automatically to Cargo's compiler interface. Agents continue to run ordinary
`make test`, `make lint`, and Cargo commands. No project Makefile changes,
command prefixes, aliases, or instructions to remember a wrapper are required.

Ansible installs the service and configures `RUSTC_WRAPPER` and `RUSTDOC` for
the managed owner. An installed adapter requests admission from a managed
supervisor, which holds one guildmaster token until the compiler group's
processes have exited. Cargo scheduling, dependency downloads, cache locks, and
ordinary test execution remain outside admission. Start with two admitted
compiler groups on this six-core, 64 GiB host, then tune from measurements.

This uses guildmaster's token accounting as a semaphore. It deliberately does
not advertise its device as Cargo's jobserver. This separation avoids both
unaccounted implicit job slots and dependence on projects' parallelism flags.
It limits compiler groups, not Cargo command count, operating-system threads,
or resident memory. Rustdoc can run several compiler children within one group;
this is an explicit unit of accounting, not a claim of two `rustc` processes or
two occupied CPU cores.

The recommendation requires a guildmaster capacity option and a tested
admission adapter. Installing unmodified guildmaster alone is insufficient. The
capacity option now exists: the `leynos/guildmaster-rpm` packages carry a
reviewed `--tokens N` patch, and their test tiers established the service,
device and accounting behaviour that this RFC relies on (see
[Findings from the guildmaster packages](#findings-from-the-guildmaster-packages)).
The admission adapter and supervisor remain to be built. The first version
uses direct compilation with heartbeat output; transparent sccache reuse
remains disabled until compiler lifetime accounting through its daemon is
proven. That cache-performance cost is the principal trade-off.
[ADR 011](adrs/adr-0011-sccache-under-compile-admission.md) has since
superseded this: admitted compilers run through a managed sccache server whose
work is accounted for.

## Requirements and boundary

- Share one admission pool across all managed agents, repositories and
  worktrees on the machine, including simultaneous test and lint compilation.
- Preserve command arguments, working directory, toolchain selection, input,
  output, output file permissions, compiler diagnostics and exit status.
- Cover the actual Cuprum and Netsuke routes, including nextest, Clippy,
  Whitaker, Maturin, rustdoc and their development toolchain configurations.
- Keep the shared Cargo home and package cache. Separate target directories
  used by projects remain separate; no isolated Cargo caches are introduced.
- Integrate through provisioning, including non-login agent subprocesses.
  Shell startup files alone are insufficient.
- Admit no compiler when the pool or supervisor is unavailable. Queueing must
  remain cancellable and visible without polluting machine-readable stdout.

This is cooperative development-host policy, not a sandbox against an agent
that deliberately removes configuration. Unmanaged users, containers without
the integration, direct compiler calls, build-script execution and native
compilation launched by build scripts are outside the initial guarantee.
Compilation of the build script itself is covered. Test runtime concurrency and
formal verification tools retain their project-specific controls.

## Evidence and alternatives

### Existing projects and provisioning

The inspected Cuprum Makefile uses `CARGO_BUILD_JOBS`, explicit Cargo job
arguments, nextest test-thread arguments, and pinned toolchains. Its Maturin
route already uses a repository-owned Cargo executable adapter to add a
configuration file. Its Rust lint target runs rustdoc, Clippy and Whitaker.[^1]

Netsuke distinguishes `BUILD_JOBS`, `NEXTEST_BUILD_JOBS` and
`NEXTEST_TEST_JOBS`. Its Makefile exports `CARGO` and selects development
toolchains through `RUSTUP_TOOLCHAIN` and Cargo configuration fragments.[^2]
Replacing `CARGO` with a multiword prefix would break these executable
contracts. Reinterpreting nextest's `-j` as compilation parallelism would also
change test behaviour.

Locally, `ansible/site.yml` provisions `rustup`, `rust_crates`, `paths`,
`agent_tools` and `sccache_user`. The last role writes
`RUSTC_WRAPPER=~/.local/bin/notdeadyet` into Codex and Claude configuration.
The inspected installed `notdeadyet` selects sccache when cache environment
variables are present. Its name alone does not imply direct compilation. The
`paths` role and Claude-specific PATH settings also differ in precedence, so a
PATH-only Cargo shim would be a fragile integration boundary.

Cargo documents a compiler wrapper receiving the compiler executable as its
first argument, and nests it outside `RUSTC_WORKSPACE_WRAPPER`. `RUSTDOC` is a
replacement executable, not the same wrapper interface. These separate
contracts drive the two adapter entry points.[^3]

### Candidate comparison

| Candidate                      | Useful capability                                                    | Gap for this requirement                                                                       | Decision                                                           |
| ------------------------------ | -------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| guildmaster                    | CUSE-backed token accounting with recovery when client handles close | Explicit `gm-run` launcher; capacity only through a downstream patch; lifetime work needed     | Use its pool behind automatic compiler admission                   |
| busybee                        | Queue, leases, monitoring and jobserver/static task classes          | Explicit command prefix; ambient mode unfinished; implicit slots and flag overrides documented | Do not deploy for this RFC                                         |
| Ambient `MAKEFLAGS` alone      | No command changes for cooperating jobserver clients                 | Each root has an implicit slot; overrides can escape; no root admission                        | Reject as a concurrency bound                                      |
| Per-process Cargo jobs setting | Easy to provision                                                    | Every concurrent Cargo receives its own budget                                                 | Retain project settings, but do not treat them as the shared limit |
| Cargo or Make PATH shim        | Intercepts ordinary command names                                    | Absolute executables, toolchain paths and subprocess integrations can bypass it                | Prefer Cargo's documented compiler interface                       |

**Addendum, 2026-12-22 (Cargo shim candidate).** The rejection above stands for
compile admission. The `rust-cleanup` build-tree lease is a separate, opt-in
decision with a different requirement:
[ADR 0029](adrs/adr-0029-replace-rustup-cargo-proxy-for-build-tree-lease.md)
replaces rustup's `cargo` entry rather than adding a `PATH` shim, and does not
change how admission is attached.

Guildmaster implements a FIFO-like node using Character Device in Userspace
(CUSE), part of FUSE. At revision `463382ba5b47625a9355832cd792a164c54237f9`,
it creates `/dev/guild` and initializes the pool to online processors plus one.
Its implementation groups handles by the opening process identifier and returns
the remaining balance on final release. The README's simpler file-description
explanation must not replace tests of the actual implementation.[^4] The
packaged tests now pin that behaviour down; see the next section.

`gm-run` acquires a token, appends jobserver authentication to `MAKEFLAGS`,
forks, waits and returns the token. The inspected implementation does not
provide the descendant-lifetime supervision required here. Reuse the server, not
`gm-run` unchanged.[^4]

Busybee's inspected revision is `2c42cba2971d6e19721c9328d7f8e53844d13e20`. Its
documented jobserver budget is pool size plus one untokened job per admitted
task. It also documents explicit job-count overrides, an unfinished ambient
mode, and unfinished memory-aware admission. Its static class could reserve
slots for whole Cargo commands, but would retain them during test execution and
still need automatic interception.[^5] Neither upstream currently provides this
complete policy.

An automatic compiler adapter could instead request busybee's static class with
one core per compiler. That avoids its jobserver-specific flag problem and is
the strongest alternative. However, its broker design specifies combined task
output and a minimum implicit slot even when token draining collects
nothing.[^7] Compiler integration needs separate stdout/stderr and strict
admission when the pool is empty, as well as inherited descriptors. Adopting
busybee therefore also requires upstream work. Prefer guildmaster's smaller
token interface with an explicit execution contract here; this trades reuse of
busybee's queue and monitor for control over compiler execution.

GNU Make's implicit slot is part of the protocol, not a guildmaster defect.
Without admission, many independent one-job builds can exceed a shared
jobserver's token count.[^6] Compiler-boundary admission accounts for each root
explicitly, even when Cargo receives `-j1`, `-j32` or a different
`CARGO_BUILD_JOBS` value.

## User-manager credentials

Group membership is an account-database fact, not a process fact. A systemd
user manager that is already running keeps the supplementary groups it started
with, and every service it starts inherits them, so adding the owner to `guild`
does not by itself let the admission supervisor open `/dev/guild`. A daemon
reload does not change a process's credentials either; only replacing the
manager does.

Provisioning therefore treats the running manager, not the account, as the
authority. It restarts `user@UID.service` when, and only when, that manager's
process credentials lack the device group, and leaves an already-current
manager running so a routine convergence interrupts nothing. The restart uses
the same drain policy as a pool replacement: configured user services stop
first and the device must have no holders before the manager goes, because a
manager restart terminates every process it runs, including admitted compiler
groups and transient scopes. Enabled units return with the new manager and the
units recorded as active are started again.

The implementation lives in the `guildmaster` role's `clients` entry point and
the `admission` role's credential preflight, with the shared predicate in the
`user_manager_info` module and `process_has_group` filter.

## Findings from the guildmaster packages

`leynos/guildmaster-rpm` packages revision
`463382ba5b47625a9355832cd792a164c54237f9` for Rocky Linux 10 and Fedora 43.
Release `v0.1-20251202git463382b-1` was tested in rootless systemd containers
and in fresh KVM guests with enforcing SELinux.[^8] Its findings change or
sharpen this design:

- **Capacity.** The downstream patch adds `--tokens N` and `--tokens=N`. It
  accepts positive decimal integers up to `ULLONG_MAX` and rejects zero,
  negative, non-decimal, overflowing and missing values with exit status 2,
  before opening `/dev/cuse`. Without the option, capacity remains upstream's
  online processors plus one.
- **Accounting.** Measured against the real device: tokens are accounted per
  process that opened the device, across all of that process's handles, not per
  open file description. Killing a holder returns its tokens and admits a
  waiter. Writes without a matching read never add tokens. A handle inherited
  across `fork` keeps the account open until the last copy closes, so a token
  survives its taker's death while a child still holds the inherited handle.
- **Service and devices.** The package ships a hardened, preset-disabled
  `guildmaster.service` running as the `guildmaster` account, which alone can
  open `/dev/cuse` (`root:guildmaster 0660`). Clients open `/dev/guild`
  (`root:guild 0660`) through membership of the `guild` group. Capacity is read
  from `GUILDMASTER_OPTS` in `/etc/sysconfig/guildmaster`, an operator-owned
  `%config(noreplace)` file. The unit restarts on failure after two seconds,
  except after exit status 2.
- **Kernel module.** On both Rocky Linux 10 and Fedora 43, `cuse.ko` is in
  `kernel-modules-extra`, which minimal and cloud images omit. It must match
  the running kernel, so a host may need a kernel update and a reboot first.
  The package loads the module on demand and at boot.
- **SELinux.** Under enforcing SELinux on Rocky Linux 10.2 with
  `selinux-policy-42.1.18-4.el10`, the service ran as `unconfined_service_t`,
  and `/dev/cuse` and `/dev/guild` were labelled `tty_device_t` and `device_t`.
  The full guest suite passed without a custom policy module.
- **Observability.** The daemon logs its capacity once at start-up, and each
  connection, disconnection and final balance. It reports no free, held or
  waiting counts, and a non-blocking read to probe the pool takes a token.
- **Upgrades and restarts.** A package upgrade never restarts the running
  daemon. A restart removes `/dev/guild` and creates a new, full pool; handles
  on the old device are dead and uncounted. Draining means waiting until
  nothing has `/dev/guild` open.
- **Test environment.** Rootless Podman could not expose CUSE, as this RFC
  anticipated, so device behaviour was tested in fresh KVM guests through tmt's
  virtual provisioner on a user-session libvirt connection. On GitHub-hosted
  runners the Rocky Linux 10 guest also needed a display adapter, which tmt
  omits, before its bootloader would start the kernel.

## Proposed architecture

The execution path is:

1. An unchanged Makefile starts Cargo, directly or through Maturin or nextest.
2. Cargo starts the configured compiler adapter with the original compiler
   argument vector, or starts the separate rustdoc adapter.
3. The adapter submits the invocation to the owner's admission supervisor
   over a private Unix socket, passing standard-stream file descriptors. The
   supervisor queues requests and reads one token for each admission.
4. Once admitted, it starts the compiler in a dedicated systemd user scope
   beneath a common build slice, preserving the original process environment
   and standard streams.
5. The supervisor retains the token until the unit's control group is empty,
   then returns exactly that token and reports the compiler result.

The guildmaster service is system-wide. One admission supervisor and all
compiler units run as the managed owner; they do not execute repository code as
root. A private socket, restricted to that owner, authenticates callers by peer
credentials. Its versioned request contains an argument vector, working
directory, environment and standard-stream descriptors; none are evaluated as
shell text. Requests have distinct identities and cancellation state.

The compiler is forked by the long-lived supervisor, not by Cargo, so it would
otherwise inherit the supervisor's process attributes instead of the caller's.
The request therefore also carries the caller's umask, resource limits and
scheduling priority, and the launch child applies them before executing the
compiler. A caller running under `umask 077` must get the same output file
permissions as a direct Cargo invocation. Reject a request whose attributes
cannot be applied rather than running the compiler with the supervisor's.

The supervisor is the only configured reader of `/dev/guild`. It owns one
handle and explicitly returns a byte for each completed group. Guildmaster
accounts for its total outstanding balance, and final close recovers that
balance after a crash. Final close happens only when no copy of the handle
remains, so open it with `O_CLOEXEC` and close it in every forked launch child
before that child waits on its barrier. A compiler or launch child that
inherited the handle would keep the supervisor's account, and its tokens, alive
after a supervisor crash. Other tools must not join this pool independently.
This single admission authority is necessary for the restart barrier below. The
initial deployment supports the site's single managed owner; supporting
multiple owner accounts requires a shared admission authority, not one
independent supervisor per user.

Use non-blocking device reads and event-driven waiting so an empty pool cannot
prevent cancellation or processing compiler exits. Keep the request queue in
arrival order. A request disconnected before admission is removed without
starting a unit. The adapter only relays the result; the supervisor owns
compiler lifetime independently of that connection.

Pass inherited Cargo jobserver pipe descriptors as well as standard streams;
environment strings naming descriptor numbers cannot transfer those handles.
Recreate their original descriptor numbers in the child before execution, or
rewrite the associated authentication strings consistently. FIFO jobservers
retain their original path. Reject invalid authentication instead of silently
falling back to unconstrained scheduling. Test both pipe and FIFO inheritance.

The Linux wire contract carries at most 253 descriptors per frame, matching
`SCM_MAX_FD`. Receive ancillary capacity is calculated with `CMSG_LEN` for the
remaining rights and `MSG_CMSG_CLOEXEC` is passed to `recvmsg`; do not use
Python 3.12's `socket.recv_fds`, which does not pass receive flags. The frame
reader applies one `REQUEST_READ_TIMEOUT` deadline across its header and body,
and closes all partially received rights immediately on `MSG_CTRUNC`. It
finishes the bounded body under that same deadline before classifying the
truncation. A complete, valid compile declaration can receive a final
`descriptors` refusal only when its socket and declared rights exceed a known
nonzero total budget; other truncated bodies receive retryable `busy`. A
complete intact frame with a genuine descriptor-count mismatch is `bad-request`.

Queued descriptor retention has a budget independent of compiler-token
capacity. Derive it from the effective soft `RLIMIT_NOFILE` and the sampled
open-descriptor baseline, reserving 16 control descriptors and two launch
descriptors per configured slot. Bound an unlimited soft limit by
`MAX_FDS * 128`; an unavailable descriptor sample cannot increase the budget. A
complete, valid compile declaration whose socket and declared rights exceed a
known nonzero total budget receives a final `descriptors` refusal before
recording. Current-headroom pressure, a declaration that fits the policy budget
despite kernel truncation, and truncated incomplete, malformed or non-compile
bodies remain retryable `busy`; an unknown or zero budget also cannot establish
permanent overage. An intact genuine descriptor-count mismatch remains
`bad-request`, and intact malformed frames keep the existing protocol-error
handling. Retry `busy` refusals with bounded backoff under the adapter's
existing availability deadline. Preserve queue progress and cancellation after
recording. On accept-time `EMFILE` or `ENFILE`, pause only the listener watch
and retry after a tick; retain the listener and backlog, keep other control
watches live, and leave compiler health and tokens unchanged.

The supervisor forks a child that waits on a launch barrier, registers that
child in its dedicated transient scope, then releases it to execute. No
compiler runs before scope registration succeeds. This preserves the passed
descriptors without relying on a systemd service to inherit the adapter's file
table. If scope creation fails, terminate the child, return the token and
report the failure.

### Admission invariants

For configured capacity `N`, require all of the following:

- At most `N` top-level managed compiler groups are live concurrently.
- In healthy operation, every live group has exactly one held token,
  including its first compiler. Recovery admits no new work until old groups
  are gone, even when their tokens have already been reclaimed.
- A waiting request starts no compiler and holds no token.
- A token is returned only after the associated control group is empty.
- Cancellation eventually removes the invocation's descendants and restores
  its token; unrelated builds remain untouched.
- Restart cannot admit work from a fresh pool while old compiler groups
  survive.

Do not export `/dev/guild` in `MAKEFLAGS` or `CARGO_MAKEFLAGS`. Preserve
Cargo's existing local jobserver environment. Otherwise all admitted compilers
could hold one token while waiting for extra tokens from the same exhausted
pool. The admission pool must have no such dependency on Cargo's internal pool.

Nested compiler adapters already inside an admitted group reuse that group's
admission. Check actual control-group membership and its live supervisor; an
inherited environment boolean alone is insufficient. This avoids rustdoc or
nested tooling acquiring a second admission token. Such children remain within
the parent's accounting unit. Tests must distinguish reuse within a group from
a separate root that copied the same environment.

### Managed cache drain and restart

A cached request can leave accepted work in sccache after its client
disconnects or is cancelled. sccache 0.14.0 can detach a task that is waiting
for a Cargo jobserver token before it spawns a compiler. Therefore a live
server with zero visible compiler children is not proof that its work has ended.

Return a killed or cancelled cached build's `SERVER_DRAIN` token by
attribution. Each cached group that is still running or draining may own one
visible compiler tree in the live server. Once the server shows no compiler
work beyond what the remaining cached groups can own, the supervisor returns
the excess tokens, oldest first, on the next poll. The cache is not stopped, so
other cached builds keep their server and their results. A token stays held
while the server shows work that no cached group can own, and while that work
cannot be counted; a failed manager or cgroup query gives no count to
attribute. Attribution is a capacity decision, not proof that no accepted
request remains. A running cached group that has not yet spawned a compiler can
cover an orphan's visible root, so a token can return while that orphan still
runs. Attribution is therefore never the proof that the cache is empty.

Keep the stricter rule wherever that proof is needed: the restart barrier, the
start-up accounting and the recovery transaction. They return a token, or open
the pool, only after the manager verifies `MainPID=0`, the unit is `inactive` or
`failed`, and its service cgroup is empty. Missing, malformed or unreadable
state is unknown and keeps the token held. The `starved` policy opens a
recovery transaction for a live-work drain fault while a request waits, once
the probe finds no visible compiler root with no cached group moving, or once
the drain has held a token for 300 seconds without a break.

Before opening the token pool or requester listener, the supervisor must pass
the old-cache accounting check. A live or unverified cache raises a sticky
startup refusal with exit status 2; `RestartPreventExitStatus=2` prevents an
automatic retry. Restore manager-query connectivity if needed, coordinate a
quiet stop of the owned cache, verify the stopped and empty service, leave it
stopped, and explicitly restart the supervisor. The notifying supervisor sends
`READY=1` only after the pool, listener and control watches are ready; systemd
orders sccache after that notification.

For a running unhealthy drain, retain tokens while the cache state is unknown.
`TimeoutStopSec=infinity` prevents systemd from killing the supervisor after a
fixed stop deadline and reclaiming an unaccounted pool. Bounded retries surface
an operator action without authorizing an early exit. Stop the owned cache at a
quiet point and leave it stopped until the supervisor verifies the empty drain.
The accounted unhealthy supervisor exits with status 1; `Restart=always` may
then start a fresh instance through the same startup barrier. Do not kill
active or unrelated compiler groups.

### Compiler and rustdoc contracts

The compiler adapter preserves the first executable and all following arguments
as an argument vector; it never constructs an evaluated shell command. This
preserves Cargo's workspace-wrapper nesting, including lint drivers. Do not
infer the toolchain from the current default when Cargo has already supplied an
executable.

The rustdoc adapter receives no real-executable argument. Resolve the active
toolchain's rustdoc using the rustup executable installed by provisioning,
respecting `RUSTUP_TOOLCHAIN` and directory overrides. Invoke the resolved
absolute executable; never look up the adapter itself recursively. A custom
`RUSTDOC` requires an explicit downstream executable in the role contract.
Reject unresolved custom tools during activation rather than silently switching
their toolchain.

Initially admit version and metadata probes too. An optimization that bypasses
admission for probes needs a proven argument classifier and is unnecessary for
correctness. Preserve stdin, including Cargo's source-from-stdin probes, stdout
JSON, stderr and normal/signal exit semantics. Emit a waiting heartbeat to
stderr every 45 seconds; retain equivalent compilation heartbeat output.

Clippy and Whitaker compatibility is an acceptance condition, not established
by Cargo's wrapper documentation alone. If a driver replaces the outer wrapper
or launches an unobserved compiler, activation remains blocked until the
provisioning integration covers it without Makefile changes.

### Cache composition

[ADR 011](adrs/adr-0011-sccache-under-compile-admission.md) supersedes the
initial mode below. The deployed configuration composes admitted compilers with
a managed sccache server and accounts for the server's work; this section
records the original reasoning.

Do not simply compose `admission -> notdeadyet -> sccache -> rustc` and claim
crash-safe admission. A cache miss can compile in the existing sccache daemon,
outside the requesting client's control group, and survive client death. The
group can then empty before compilation finishes.

For the initial enabled mode, replace the managed `notdeadyet` wrapper value
with the admission adapter and execute the supplied compiler directly. Provide
the heartbeat inside the supervisor. Preserve existing cache files and cache
configuration for rollback, but do not route managed compilation through
sccache. Cargo's normal incremental and target artefact reuse remain. Reject an
unknown pre-existing compiler wrapper instead of dropping it.

Restoring sccache is a separate acceptance gate: demonstrate that a cache-miss
compiler retains admission until it and its descendants exit, including
requester death, server restart and fallback compilation. A cache hit should
release admission immediately. Do not enable a composition based only on a
successful normal-exit test. No change to sccache is included in this RFC.

## Ansible integration

[ADR 012](adrs/adr-0012-compile-admission-collection.md) refines this section:
the reusable parts live in the `df12.buildlimits` collection, and the
site-local roles below supply the owner, the agents' files and the flags.

Add site-local `build_limits_host` and `build_limits_user` roles, following
[ADR 002](adrs/adr-0002-collection-boundary.md). The host role owns packages,
kernel support, device permissions and the service. The user role owns Cargo
keys, agent environments, user units and owner-specific activation. Reuse
existing structured TOML/JSON modules; no new general configuration module is
needed. The adapter is a narrowly scoped managed executable, not a second build
CLI.

The host role runs after owner creation in the privileged play. It installs the
published guildmaster RPM for the host's distribution rather than building from
source. Pin the package version and each RPM's SHA-256 in role defaults, taken
from the reviewed release, never from bytes just downloaded. The RPMs are
unsigned, so these checksums are the integrity control. Install only the binary
package; the debuginfo, debugsource and source packages are not needed on the
host. The package already supplies the `--tokens` patch, the service account,
the `guild` client group, the udev rules and the module-load entry, so the role
does not recreate them.

Install `kernel-modules-extra` for the running kernel before enabling the
service; if that version is no longer available, update the kernel and its
modules together and reboot. Write `GUILDMASTER_OPTS="--tokens=N"` to
`/etc/sysconfig/guildmaster`, add the managed owner to `guild`, and enable the
service.

Adding the owner to `guild` does not change the supplementary groups of
processes already running. The owner's systemd user manager is kept alive by
lingering, so services it starts, including the admission supervisor, would
still lack access to `/dev/guild` after new login sessions see the group.
Restart the owner's user manager (`user@UID.service`), or reboot, at an
operator-selected quiet point before starting the supervisor. Activation then
verifies that the running supervisor's own credentials include `guild`, not
merely that the account is listed in the group, and fails otherwise.

Never add clients to the `guildmaster` group: access to `/dev/cuse` allows the
creation of arbitrary character devices. The package changes the group of
`/dev/cuse` for the whole host, so any other CUSE program needs the same
account or root.

Verify the service after every start. The unit is `Type=exec`, so
`systemctl start` can report success even when an invalid capacity makes the
daemon exit with status 2. Check its active state and main exit status, and
confirm the journal's `token pool capacity N` line matches the configured
value. Keep SELinux enforcing. The package tests needed no policy module for
the daemon or for an unconfined client, but the supervisor's actual context
must still pass the enforcing-SELinux deployment test. This host has
`/dev/cuse` and `CONFIG_CUSE=m`; that observation is not a substitute for that
test.

The user role runs before `sccache_user` and before activation of new managed
sessions. It owns these selected keys, preserving all unrelated configuration:

- Cargo home `config.toml`: `build.rustc-wrapper` and `build.rustdoc`.
- Managed process environment: absolute `RUSTC_WRAPPER` and `RUSTDOC` paths.
- Codex and Claude: replace their existing wrapper entries through the same
  structured modules used by `sccache_user`.
- Lody and other enabled systemd user launchers: explicit environment
  drop-ins; interactive shells: a managed environment fragment.

Give each wrapper key one writer. When admission is enabled, `sccache_user`
must delegate wrapper-key ownership to `build_limits_user` while retaining its
cache-directory responsibilities. It must not write `notdeadyet` on every run
only for the later role to replace it. Record the previous values once before
first activation, and verify a second playbook run makes no changes.

The Cargo-home keys cover clients without a supported per-client environment
setting. Environment injection covers project configuration precedence where
supported, but must be verified in real child processes: a key in a client
configuration file is not evidence that the client exports it. Inventory every
enabled launcher, including Cursor, Droid and Goose, before calling coverage
complete. Custom Cargo homes and deliberate environment/configuration overrides
are reported as uncovered until explicitly provisioned.

Do not overwrite rustup proxies, set `CARGO`, change `RUSTFLAGS`, or rewrite
project configuration. These choices preserve backend selection, cache keys
apart from wrapper-related effects, release settings and the Cuprum bridge.

**Addendum, 2026-12-22 (rustup proxies).** This rule governs compile admission.
The `rust-cleanup` build-tree lease is a separate, opt-in decision, off by
default, which replaces rustup's `cargo` proxy entry with a shim while enabled
and restores it when disabled; see
[ADR 0029](adrs/adr-0029-replace-rustup-cargo-proxy-for-build-tree-lease.md).

### Variable contract

| Proposed variable                     | Default                    | Contract                                                         |
| ------------------------------------- | -------------------------- | ---------------------------------------------------------------- |
| `dev_env_build_limits_enabled`        | `false` during rollout     | Activate only after host and project acceptance gates            |
| `build_limits_slots`                  | `2`                        | Positive integer; one shared machine pool                        |
| `build_limits_wait_heartbeat_seconds` | `45`                       | Positive interval for stderr queue diagnostics                   |
| `build_limits_cancel_grace_seconds`   | `10`                       | Grace before killing only the cancelled compiler group           |
| `build_limits_package_version`        | `0.1^20251202git463382b-1` | Published guildmaster RPM, paired with per-RPM SHA-256 pins      |
| `build_limits_cache_mode`             | `direct`                   | Only initially supported mode; reject unproven cache composition |

The implemented contract differs from this proposal in three places, recorded
in the [decision log](#decision-log): `build_limits_cache_mode` defaults to
`sccache`, a separate `dev_env_build_limits_provision` flag installs the
services before enabling routes compilers through them, and the package pins
live in the `df12.buildlimits.guildmaster` role.

Put public types and constraints in `meta/argument_specs.yml`; defaults remain
in `defaults/main.yml`. Enabling must fail before changing compiler settings if
CUSE, the service, user supervision or a required integration is missing. Check
mode reports intended changes without acquiring tokens or compiling.

## Lifecycle and failure handling

The supervisor remains independent of the requesting agent's process group, so
killing the agent cannot drop admission while its compiler lives. Use a managed
user supervisor unit and a per-invocation compiler unit with control-group-wide
termination. Client disconnection cancels the invocation; send TERM, wait the
configured grace period, then KILL remaining descendants. Hold admission until
control-group emptiness is observed.

On supervisor failure, guildmaster reclaims its handle balance. No other
configured reader can take those tokens. Before opening the device or accepting
new requests, every supervisor start enumerates the dedicated compiler slice,
terminates surviving units, and waits for the slice to empty. Failure to drain
prevents startup. Use unique unit names and discover units from systemd, not
only a volatile process map lost in the crash. A supervisor singleton lock
prevents concurrent starts. Kill-injection tests must prove this restart
barrier; a systemd dependency alone is insufficient.

Service failure makes existing handles unusable. On device or service-health
failure the supervisor rejects new requests and cancels/drains all managed
compiler groups. It must not reconnect to a replacement pool before draining,
even if that pool is already available. The packaged unit restarts two seconds
after a failure, so a replacement pool normally appears before any drain
completes. Provisioning stops admission and drains before an intentional
service restart, including the restart that puts an upgraded package into use;
the package never restarts the daemon itself. Apply capacity changes only after
draining; no live resize is proposed. Rollback uses the same drain.

Waiting has no fixed timeout: a legitimate long build must not fail because
another build was admitted first. Cancellation must work both before and after
admission. The supervisor records request ID, repository directory, toolchain,
queue duration, runtime and outcome without recording full compiler arguments
or environment values. Provide an operator status command showing capacity,
waiting and active requests, and service health; agents need not invoke it to
participate. Guildmaster itself reports none of these counts, so the command
reports the supervisor's own state and the service's health, and must never
probe the pool by reading it.

Two large linkers can still exhaust memory, and a compiler can use several
threads. Measure peak memory and system responsiveness during the pilot. If a
strict CPU or memory ceiling is required, add aggregate systemd slice resource
controls with separately reviewed limits. Do not describe the token count as
either ceiling or promise freedom from out-of-memory failures.
[ADR 015](adrs/adr-0015-build-host-memory-policy.md) records the mitigation
adopted after concurrent mold links were implicated in compaction soft lockups:
the owner's mold links run one at a time under `MOLD_JOBS=1`, and the host
persists `defer+madvise` transparent huge page defragmentation.

Disabling removes only role-owned settings and restores the recorded prior
wrapper values after draining. Retain cache data. Restart managed launchers at
an operator-selected quiet point; existing process environments cannot be
changed in place. Leave the admission service available until old configured
clients have exited, so disabling cannot strand them.

## Validation and rollout

Acceptance requires observations at compiler start and final descendant exit,
not counts of Cargo parents or elapsed-time guesses. Use a controllable fake
compiler to exercise admission deterministically, followed by real project
builds. Keep test output in logs and build artefacts outside `/tmp`.

Model request states as queued, admitted, draining and complete, with a
separate unhealthy supervisor state. Generate sequences of disconnects,
completion notifications and restarts to check token conservation and
idempotent cleanup. Pair that model with process-level kill injection; a model
cannot establish kernel descriptor or control-group behaviour.

| Surface           | Required evidence                                                                                                                                                      |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Shared budget     | Start more than `N` roots from separate worktrees; observed active groups never exceed `N`, including one-job roots                                                    |
| Parallelism flags | Cargo jobs 1 and 32, `CARGO_BUILD_JOBS`, inherited Make jobservers, nextest build jobs and test jobs preserve the admission bound                                      |
| Argument fidelity | Paths with spaces, stdin probes, JSON diagnostics, compile errors, workspace wrappers, toolchain overrides and a restrictive umask preserve results                    |
| Lifetime          | Cancel while queued and running; kill client, compiler, supervisor and service; descendants drain before replacement admission                                         |
| Nested tools      | Rustdoc and nested adapters reuse verified group admission without deadlock at capacity one                                                                            |
| Provisioning      | Rocky 10, enforcing SELinux, idempotence, reboot, missing CUSE, unavailable user manager, a supervisor holding `guild` after first activation, check mode and rollback |
| Agent coverage    | Every enabled launcher reaches the adapter through a non-login child, without changing the agent command                                                               |

Use the inspected project revisions as reproducible integration fixtures. Run
unchanged Cuprum `make test-rust`, `make rust-lint`, and `make develop`, and
Netsuke `make test` and `make lint`, from independent worktrees under load.
Include development-toolchain routes, normal compilation and a warm repeat.
Record compiler and lint-driver admission; in particular, prove Whitaker
coverage rather than assuming it. Rustdoc may retain its slot while executing
doctests; ordinary test binaries launched after compilation hold none.

The rootless Podman gate cannot expose CUSE, as the guildmaster packages
confirmed, and may not expose all user-systemd capabilities. Use
`make test-podman` for supported role contracts and a dedicated Rocky 10
virtual machine with CUSE for device and failure-injection evidence. The
packages' guest tier is a working pattern: fresh, checksum-pinned cloud images
under tmt's virtual provisioner, with `kernel-modules-extra` installed in the
guest. Hosted runners need KVM, and for Rocky Linux 10 a display adapter as
noted above. A skipped device test is not a passing acceptance result. Run the
repository's full applicable Python, Ansible, syntax, dry-run and documentation
gates when the roles and adapter are implemented.

Roll out in this order: install the published capacity-capable package;
implement and validate the supervision contract; provision disabled; pass both
project fixtures; enable for a controlled owner session; measure queue time,
wall time, cache-loss cost and memory; then enable the managed owner profile.
Promote no default until all lifecycle and launcher checks pass. If supervision
or lint-driver coverage cannot meet the contract, keep activation disabled and
revise the RFC rather than substituting agent instructions or silently failing
open.

## Decision log

Decisions taken while implementing this RFC. Those with a wider blast radius
have ADRs: [ADR 011](adrs/adr-0011-sccache-under-compile-admission.md) keeps
sccache in the admitted compile path, and
[ADR 012](adrs/adr-0012-compile-admission-collection.md) places the
provisioning in a reusable collection.

### 2026-09-27: Package layout

The adapters, supervisor and status command are one uv project,
`python/build_limits`, with no runtime dependencies. The supervisor is a pure
admission state machine (`admission`) whose effects an event loop carries out
through a request table (`requesters`) and a group manager (`groups`). The
state machine is where the invariants are tested, with a Hypothesis model, free
of devices, sockets or processes.

### 2026-09-27: Pass every inheritable descriptor, not jobserver strings

The adapter passes all of its inheritable descriptors with the request, and the
launch child places each at its original number. Cargo's jobserver pipes and
FIFOs, and any other inherited descriptor a compiler relies on, therefore keep
working without the supervisor parsing `MAKEFLAGS` or `CARGO_MAKEFLAGS`.
Close-on-exec descriptors, including the adapter's connection, are never passed.

### 2026-09-27: Wait for scope membership before releasing a compiler

`StartTransientUnit` returns before systemd has moved the process. The
supervisor waits until `/proc/PID/cgroup` names the new scope before it
releases the held launch child. Without the wait, some compilers began, and
could fork, in the supervisor's own control group.

### 2026-09-27: Notice child exits through `SIGCHLD`

The uv-managed Python that runs the supervisor has no `os.pidfd_open`. The
event loop learns of exits through a `SIGCHLD` wake-up descriptor and reaps with
`waitpid(WNOHANG)`, which also works on a standard interpreter.

### 2026-09-27: Reproduce caller attributes or refuse

The launch child applies the caller's umask, niceness and resource limits. It
keeps the caller's soft limits and hard limits where the supervisor can reach
them. A request that would need a higher soft limit than the supervisor allows,
or a higher priority, is refused rather than run with the supervisor's
attributes. CrossHair checks that every planned limit is reachable.

### 2026-09-27: Read the pool on a thread

Whether guildmaster's CUSE device supports `poll` is not something the
supervisor relies on. One thread makes blocking one-byte reads while a request
waits, and wakes the event loop through a pipe, so cancellations and exits are
handled while the pool is empty.

### 2026-09-27: Heartbeat in the adapter

The adapter writes the waiting and compiling lines to its own standard error,
which Cargo shows, rather than the supervisor writing them. Compiling lines keep
`notdeadyet`'s `[rustc-heartbeat]` prefix and interval variable. The adapter
also reports there when a build meant to be cached compiles without the managed
server.

### 2026-09-27: Bounded wait for an unavailable supervisor

Waiting in the queue has no limit, as proposed. Waiting for an unreachable
supervisor does: after `BUILD_LIMITS_UNAVAILABLE_SECS` (300 seconds by default)
the adapter fails the compilation instead of compiling unadmitted. The limit
covers a supervisor restart through its barrier without leaving a build waiting
on a service that is not coming back.

### 2026-09-27: Strip a caller's own sccache layer

Callers may already wrap the compiler in sccache, for example through
`RUSTC_WORKSPACE_WRAPPER`. The supervisor removes leading sccache layers and
composes the compiler itself, so a client never talks to an unmanaged server or
starts one inside a scope.

### 2026-09-27: Separate provisioning from enabling

`dev_env_build_limits_provision` installs the pool, the owner's supervisor and
the managed sccache server; `dev_env_build_limits_enabled`, which requires it,
routes compilers through them. Provisioning verifies the running services, so a
host that cannot run admission fails before any compiler setting changes.
Disabling runs the same handover role in reverse.

### 2026-09-27: Pins live with the guildmaster role

There is no `build_limits_package_version`. The release tag and the per-RPM
SHA-256 pins are defaults of `df12.buildlimits.guildmaster`, taken from the
release's published `SHA256SUMS`, because they describe the reviewed release
rather than this site.

### 2026-09-27: Environment files for launchers and shells

Alongside the Cargo configuration and the Codex and Claude settings, enabling
writes `~/.config/environment.d/60-build-limits.conf` for user services and
`~/.bashrc.d/60-build-limits` for interactive shells. Neither reaches processes
that are already running, so launchers restart at an operator-selected quiet
point.

### 2026-09-27: Restarting the supervisor drains its groups

A changed package, configuration or unit restarts the supervisor, which
terminates its compiler groups and waits for them to empty; the new instance
passes the restart barrier. Provisioning therefore belongs at a quiet point,
like any restart of the pool.

### 2026-09-30: Give wrappers back before sccache_user writes them

`ansible/site.yml` now runs `build_limits_user` before `sccache_user` in the
owner's play. With admission disabled, `sccache_user_manages_rustc_wrapper` is
true, and `sccache_user` writes its own `RUSTC_WRAPPER`. Run before handover's
restoration, as it used to be, that write looked like a user change made after
the takeover: restoration left the key alone with a warning and discarded the
recorded prior value. Handover now restores the recorded values first, and
`sccache_user` applies its own `RUSTC_WRAPPER` policy afterwards. With
admission enabled, `sccache_user` still skips `RUSTC_WRAPPER`, so each key
keeps one writer under either order.

### 2026-09-30: Quote environment.d values

The handover role writes `environment.d` values double-quoted, escaping
backslash, double quote and backtick with a backslash and doubling `$` as `$$`,
because `environment.d` parses the file like `EnvironmentFile=` and then expands
`$VAR`/`${VAR}`. This was checked against systemd's `environment.d` generator
on Rocky 10. `environment.d` drops an empty value as invalid syntax and cannot
hold a newline, so the role refuses such a value before changing anything.

### 2026-09-30: Fail attribute capture rather than set the umask

The adapter reads the umask only from the `Umask` field of `/proc/self/status`;
setting and restoring it with `os.umask` would race with other threads. A
missing or malformed field now fails the request with an attribute-capture
error at the adapter, consistent with the RFC's rule to refuse rather than run
with guessed attributes.

### 2026-09-30: Treat an unreadable scope as occupied

`is_populated` reports a control group as empty only when reading its
`cgroup.events` fails with `ENOENT` or `ENODEV`, meaning a removed scope; any
other read error is raised. Treating an unreadable scope as empty would return
its token while its processes may still run.

### 2026-10-01: An unknown server load fails start-up and holds tokens

At that point, `ManagedSccache.active_compiles` raised `SccacheError` instead
of returning zero when the sccache unit, its control group or its processes
could not be read. The original `ServerWatch` behaviour allowed a stopped or
absent unit to report zero load. That historical contract is superseded by
[Managed cache drain and restart](#managed-cache-drain-and-restart): startup
and token release now require a verified stopped service and empty cgroup,
while a live server remains unaccounted even with no visible compiler children.

### 2026-10-01: Split the status command behind an injected transport

`status.py` now holds only `describe`, which builds the document from the
supervisor's own state. Fetching it moved to `status_client.query`, which takes
an injectable `connect` callable and raises `StatusQueryError` for every way
the query can fail; rendering moved to `status_render.render`, a pure function
pinned by snapshots; and the `build-limits-status` entry point moved to
`status_cli.main`, which now reports `StatusQueryError`'s own text instead of a
fixed "cannot reach the supervisor" message. The split lets the transport be
faked in tests without touching the document or its rendering.

### 2026-10-04: Emit bounded metrics as native journal fields

The supervisor and adapters emit bounded, identifier-free metrics as native
journal datagrams, using only the standard library. The schema fixes the event
catalogue, field vocabularies and current lifecycle measurement boundaries;
records contain no crate names, paths or request identifiers. A local
`build-limits-metrics` command queries journal history and reports when its
bounded result is truncated or unavailable. Supervisor records are trusted only
when journald identifies `buildlimits-supervisor.service`; adapter records are
self-reported. The journal is not a durable metrics store, and existing stderr
diagnostics remain unchanged. See
[ADR 013](adrs/adr-0013-compile-admission-metrics.md) for the schema and
consumer contract.

### 2026-10-09: Scope the observability exception for PR #256

For PR #256, accept the bounded, identifier-free native-journal metrics in
[ADR 013](adrs/adr-0013-compile-admission-metrics.md) without adding spans
around adapter invocation, supervisor interaction, journal emission or journal
queries. This is a scoped exception for this PR; metrics do not replace
tracing. A separate design must define the span schema, correlation and privacy
rules, consumer, transport and resource bounds, failure isolation and a guard
against recursive journal telemetry. Keep the runtime standard-library only and
ensure telemetry cannot affect token accounting, compiler output, exit status
or signal handling. See CodeRabbit's acceptance on site PR 256.

### 2026-10-09: Specify bounded descriptor-pressure observations

The follow-on schema 1 extension defines `accept_pressure` and `drain_progress`
with fixed, identifier-free vocabularies and bounded fields for retained
request descriptors, effective budget, lifetime high-water values, busy retries
and drain attempts, failures and recoveries. The `busy` refusal reason is added
without changing the `refused` outcome. `accept_pause_seconds` carries elapsed
time interpreted by `accept_state`; reports separate partial observations from
completed durations, which include only `resumed` events. An explicit zero
`fd_budget` with `fd_budget_known=false` is the effective fail-closed capacity;
an absent budget is unavailable. Counter reset, drain recovery, listener pause
and probe boundaries are specified in the addendum to
[ADR 013](adrs/adr-0013-compile-admission-metrics.md).

The extension keeps schema version, field caps, unit trust and query-cap
semantics unchanged. Its pressure section is optional, older consumers can
ignore the additive events and fields, and cumulative counters are not summed
as selected-window counts. The journal sink remains best-effort, detaches its
socket before closing it after errors, and closes on adapter completion and
service shutdown. Implementation, delivery and acceptance remain pending. This
does not broaden the separately scoped PR #256 tracing exception.

### 2026-10-27: Set compile-admission values for Codex tool shells

Site issue 332 moves the four compile-admission settings from Codex's top-level
`[env]` table to `shell_environment_policy.set`. Codex CLI does not pass the
former table in `~/.codex/config.toml` to its tool shells. The 24 October field
trace recorded in site issue 328 found values set only there absent from those
shells. The `set` entries explicitly provide `RUSTC_WRAPPER`, `RUSTDOC`,
`BUILD_LIMITS_RUSTUP` and `BUILD_LIMITS_HEARTBEAT_SECS` to tool shells,
independently of the systemd user environment. The systemd `environment.d` file
continues to provide values to user services that inherit the user manager's
environment.

When an enabled handover no longer manages a recorded setting, restore its
recorded prior value if the setting still equals the managed value. Remove the
key when that prior value was absent. Keep the record until restoration edits
succeed; if an operator changed the setting, leave it untouched, warn and drop
the record. A finishing pass rereads the files after pending edits to retire
the completed entries. This also removes the former Codex `env.*` addresses
without a separate migration step.

### 2026-11-30: Verify capacity only from the current invocation's journal

Site issue 422 records a verification failure where the pool was healthy at its
configured capacity but the current invocation's retained journal held only
recent client lines. The role failed, correctly: it had no evidence of the
running capacity. This entry records why no live substitute exists, and what
the role does instead.

The upstream CUSE server at the packaged revision keeps its free-token count
and client list in memory. Its operation table is `open`, `release`, `read`,
`write` and `poll`, with no `ioctl` and no status operation, so there is no
interface through which a caller could ask for the capacity. Each candidate
source fails for a specific reason:

- **A device read** consumes a token. `gm_read` decrements the pool for every
  successful read, so probing capacity would change it.
- **`poll`** reports availability only: it answers whether a token can be read
  now, never how many the pool holds. The supervisor does not rely on it and
  reads on a thread instead.
- **The callback table** has no status or `ioctl` entry point, so neither a
  new client nor an existing one can query the pool.
- **Buildlimits `capacity`** is the supervisor's own `settings.slots`, the
  value it loaded. It describes the supervisor's configuration, not the pool it
  draws from.
- **The configured `--tokens` value** says what was requested. A restart that
  has not happened, or one that failed, leaves it unapplied.

The role therefore kept the invocation-filtered system-journal start-up line as
the only accepted evidence. (The
[2026-12-05 entry](#2026-12-05-verify-capacity-from-the-main-process-argument-vector)
supersedes this rule: the journal line is now optional corroboration.) The
invocation binding it introduced is unchanged. `guildmaster_info` re-reads the
unit after the journal query and withholds a capacity whose `InvocationID`
changed, exposing `invocation_id` and `invocation_changed`; the recheck narrows
the race but is not atomic. Verification stays strict, and a readable journal
without the line fails with a diagnostic that names the missing evidence and
the drain-and- restart recovery rather than accepting an unknown capacity. A
query failure, a missing invocation and a changed invocation are reported
separately.

### 2026-12-05: Verify capacity from the main process argument vector

On 5 December 2026 `make site` on the reference host failed at
`Fail when the retained journal holds no capacity line`. `guildmaster.service`
had been active since 15 November and the journal no longer held the
`token pool capacity N` line for its `InvocationID`. Every full deploy then
stopped, and the only recovery was a drain and a pool restart, although the
pool was healthy at its configured capacity. A start-up line is not evidence
that survives for a daemon that can run for months, so the 30 November rule
made verification depend on something that expires.

The packaged daemon carries the downstream `0001-add-tokens-option.patch` from
[guildmaster-rpm](https://github.com/leynos/guildmaster-rpm). Its source
settles what a running process proves:

- The capacity comes from `--tokens` only: `guildmaster.c` at the packaged
  commit contains no `getenv`, and `main` sets `gm.tokens` once (line 224
  upstream; the patch's `parse_tokens` hunk replaces it).
  `ExecStart=/usr/bin/guildmaster $GUILDMASTER_OPTS` expands the sysconfig file
  when the unit starts, so `/proc/<MainPID>/cmdline` records the value this
  process was started with, which may differ from today's file.
- `--tokens N` and `--tokens=N` are both accepted, because the patch registers
  the templates `--tokens %s` and `--tokens=%s` with `fuse_opt_parse`. A
  repeated option stores each value and the daemon parses the last one.
- `parse_tokens` accepts a positive decimal integer that fits in
  `unsigned long long` and nothing else. Zero, signs, whitespace, trailing
  characters, an empty value and an out-of-range value make the daemon log
  `invalid --tokens value` and return 2 before `/dev/cuse` is opened, and
  before the pool or its `token pool capacity` line exist. A process that is
  running therefore holds an accepted value.
- Without `--tokens` the capacity is the online processor count plus one at
  start. That cannot be recovered later, so the role treats it as unproven.
- Nothing changes the capacity while the daemon runs. The operation table
  (`guildmaster.c` lines 207-213) has no resize entry point, and the pool is
  conserved: `gm_read` moves a token from `gm.tokens` to the client's balance
  and `gm_write` returns only tokens that client holds (line 183, "ignoring
  extra token"), so a client cannot add to the pool.

The role therefore derives the capacity from the main process's argument
vector, deriving it as the daemon does. `guildmaster_info` reads the unit's
`InvocationID` and `MainPID`, then the process's command line and start time,
then the unit again, and withholds the reading unless both reads agree and the
unit is still active. The journal line becomes optional corroboration: absent
is normal, present must agree with the command line, and a disagreement fails.
Forms the verifier does not model (`--`, `-o` or an attached `-ofoo` group, an
attached `--tokens5`, a dangling `--tokens`) fail closed rather than guess how
libfuse would read them. Failures for a wrong capacity, an inactive unit, no
invocation, a query error and an unreadable or unparsable command line are
unchanged in kind. The drain-and-restart recovery remains for the cases that
still need a new process.

### 2027-01-02: Repair converted values before retiring their records

Ansible can turn a text such as `"True"` or `"45"` into a boolean or a number
on its way into a file, and agents read their environment values as text. The
handover therefore treats a stored value that is a converted copy of its
recorded text as still its own: a takeover writes the managed text over it, and
a give-back puts the earlier value back, or rewrites the managed text where the
two are the same. This extends the 2026-10-27 rule for recorded settings.

- **Retention.** A setting omitted from the managed list that holds a converted
  copy stays recorded until a later run rereads the file and finds nothing left
  to restore or repair.
- **Recognition.** A value counts as converted only when it has exactly the type
  and value, at every depth, of what `ast.literal_eval` followed by a JSON
  round trip makes of the recorded text. The order of a mapping's keys is
  ignored; the order of a list's items is not. Any other value that is not text
  still stops the run.
- **Null.** A JSON `null` counts as absent, unless the recorded text is
  `"None"`, when it is a converted copy of that text.
- **Known limit.** A takeover writes the record before the caller applies the
  edits. If it changes a managed value and that write fails, the record holds
  the new text while the file keeps the old value, which the next takeover
  judges as follows. A refused value needs correcting by hand.

| Old value left in the file                     | Next takeover           |
| ---------------------------------------------- | ----------------------- |
| Key or file absent                             | Accepted                |
| JSON `null`                                    | Accepted                |
| Text equal to the new text                     | Accepted                |
| Text listed as replaceable                     | Accepted                |
| Converted copy of the new text                 | Accepted                |
| Any other text, including the old managed text | Refused as unknown      |
| Any other value that is not text               | Refused as not a string |

A disabling run instead gives the earlier value back only over the new text or
a converted copy of it. It leaves any other text, a `null` or an absent key as
it is, warning unless that already is the earlier value, and drops the record.
It stops on any other value that is not text.

## References

[^1]: [Cuprum Makefile](https://github.com/leynos/cuprum/blob/7927e529cb7ef14bdcd31a26e618c28ca2d59901/Makefile)
    and [Maturin Cargo bridge](https://github.com/leynos/cuprum/blob/7927e529cb7ef14bdcd31a26e618c28ca2d59901/tools/dev-fast/cargo),
    inspected 2026-09-21.

[^2]: [Netsuke Makefile](https://github.com/leynos/netsuke/blob/2688749db5dba41eaa68e39fc50b9467127402eb/Makefile),
    inspected 2026-09-21.

[^3]: Cargo's
      [configuration reference](https://doc.rust-lang.org/cargo/reference/config.html)
    and [environment variables](https://doc.rust-lang.org/cargo/reference/environment-variables.html),
    inspected 2026-09-21.

[^4]: Guildmaster
      [README](https://codeberg.org/amonakov/guildmaster/src/commit/463382ba5b47625a9355832cd792a164c54237f9/README.md),
    [server](https://codeberg.org/amonakov/guildmaster/src/commit/463382ba5b47625a9355832cd792a164c54237f9/guildmaster.c)
    and [launcher](https://codeberg.org/amonakov/guildmaster/src/commit/463382ba5b47625a9355832cd792a164c54237f9/gm-run.c).

[^5]: [Busybee README](https://github.com/githappens/busybee/blob/2c42cba2971d6e19721c9328d7f8e53844d13e20/README.md),
    including its accounting caveats and deferred ambient mode.

[^6]: GNU Make's
      [job-slot protocol](https://www.gnu.org/software/make/manual/html_node/Job-Slots.html).

[^7]: Busybee's
      [broker design](https://github.com/githappens/busybee/blob/2c42cba2971d6e19721c9328d7f8e53844d13e20/docs/design/bzbd.md),
    especially the client contract, static admission and short-drain behaviour.

[^8]: [guildmaster-rpm](https://github.com/leynos/guildmaster-rpm) and its
    [`v0.1-20251202git463382b-1` release](https://github.com/leynos/guildmaster-rpm/releases/tag/v0.1-20251202git463382b-1),
    including its users' guide, ADR 001 and the CUSE accounting test,
    published 2026-09-25.

### 2026-12-02: Return cached-group drain tokens by attribution

A cached group that ended by cancellation or signal could leave a compile
running in the managed sccache server, and admission held its token until the
whole server was stopped, verified empty and restarted. On the reference host
that restart ran 48 times in two days, with a median stall of about two minutes
and up to 175 queued requests. The pinned package, buildlimits `v0.1.0`
(`795c0aba`), instead returns the token once the live server shows no compiler
work beyond what the other running or draining cached groups can own. The
behaviour first shipped at `597111df`.

Attribution does not weaken the restart rule. The restart barrier, the start-up
accounting and the recovery transaction still require `MainPID=0`, an
`inactive` or `failed` unit and an empty cgroup before they release a token or
open the pool. The `starved` policy keeps its zero-root proof and now also acts
on a retained drain's age, 300 seconds without a break, because a busy queue
refills every free slot with a cached compile, so a moment with no visible root
and no cached group moving may never come. The accepted residual is a
misattribution window, recorded in the package's own decision record, in which
a token can return while an orphaned compile still runs. The pin changes the
supervisor's journal output as well; see the addendum to
[ADR 013](adrs/adr-0013-compile-admission-metrics.md).
