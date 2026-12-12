# df12.buildlimits.guildmaster

Install, configure and activate a capacity-limited guildmaster token pool from
the reviewed [guildmaster-rpm](https://github.com/leynos/guildmaster-rpm)
release. The pool is machine-wide; clients open `/dev/guild` through membership
of the `guild` group.

## What it does

1. Checks the platform (x86_64 EL 10 or Fedora 43). When activating, it checks
   that the running kernel has the `cuse` module, installs
   `kernel-modules-extra` for that kernel if not, and refuses to continue if
   the module is still missing.
2. Downloads the pinned binary RPM and installs it only if its SHA-256 matches
   the pin. The RPMs are unsigned, so the checksum is the integrity control.
3. Writes `GUILDMASTER_OPTS="--tokens=N"` to `/etc/sysconfig/guildmaster`.
4. Adds each client account to `guild`. It never adds anyone to
   `guildmaster`, whose members can open `/dev/cuse`.
5. When activating, gives a stale client user manager the new group. A manager
   that started before the grant keeps the credentials it started with, and
   every service it starts inherits them. For each client the role reads the
   running `user@UID.service` manager's process credentials and restarts the
   manager only when they lack `guild`; a manager that already holds it is left
   alone. A stopped manager is started only when linger is enabled, because
   only a lingering account keeps one running. Linger state is never changed.
6. When activating, enables and starts the service, then reads the capacity
   from the main process's own command line and checks that it is the
   configured capacity. `systemctl start` alone cannot show this, because the
   unit is `Type=exec`.

### How capacity is verified

The accepted evidence for the running pool is the `--tokens` value in the
command line of the unit's main process, read from `/proc/<MainPID>/cmdline`.
The unit expands the sysconfig file into that command line when it starts, so
it records what this process was started with, and the daemon exits with status
2 before it creates the pool when the value is invalid, so a running process
holds the value it names. Both `--tokens N` and `--tokens=N` count, and the
last occurrence wins, as it does for the daemon. A command line with no
`--tokens` (the daemon then sizes the pool from the processor count at start),
a malformed value, or a form the verifier does not model fails closed.

The `guildmaster_info` module reads the unit's `InvocationID` and `MainPID`,
then the process's command line and start time, then the unit again. It
withholds the reading unless both unit reads agree and the unit is still
active, so a restart in between never attributes one process's command line to
another. The recheck narrows that race without removing it, because systemd may
still replace the invocation after the last read.

The start-up line `token pool capacity N` that the current invocation wrote to
the system journal is optional corroboration. A pool that has run for weeks has
had it rotated out, so its absence is normal and never fails verification; a
line that is present must agree with the command line.

Nothing else establishes the running capacity. The configured `--tokens` value
says what was asked for, not what runs; `build-limits-status` reports the
supervisor's own setting; a read from `/dev/guild` takes a token; and the
device's `poll` reports availability only. The failure names which evidence was
missing:

| Diagnostic                                                       | Meaning                                                          | Remedy                                                                                      |
| ---------------------------------------------------------------- | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `Fail with the module's query error`                             | `systemctl show` or `journalctl` failed                          | Fix the query failure it quotes; nothing is known about the pool                            |
| `Fail when the active unit reports no invocation`                | the unit reports no current `InvocationID`                       | Investigate the unit's state and journal; a start is a no-op while it is active             |
| `Fail when the unit never became active`                         | the unit stayed `activating` for the whole timeout               | Read the observed state and exit status; exit status 2 means the daemon rejected `--tokens` |
| `Fail when the invocation changed during verification`           | the pool restarted mid-check                                     | Confirm the invocation settles, then rerun the playbook                                     |
| `Fail when the argument vector establishes no capacity`          | the command line gave no capacity, or could not be read or bound | Read the reason it quotes; drain and restart only if the pool needs a new process           |
| `Require the configured capacity`                                | the process was started with another capacity                    | Drain at a quiet point and restart the pool                                                 |
| `Require a retained journal line to agree with the command line` | the journal and the command line name different capacities       | Inspect both before restarting                                                              |

_Table 2: Terminal verification diagnostics._

A pool whose journal has merely rotated needs no recovery. Where a new process
is needed (a pool started without `--tokens` or with the wrong capacity), stop
the managed cache, stop the supervisor, wait for its work to drain, confirm
nothing holds `/dev/guild`, restart `guildmaster.service`, confirm the new
process's command line carries the configured capacity, then start the
supervisor and restore the cache. The
[build-limits users' guide](../../../../../../docs/users-guide.md) carries the
operator procedure in full.

A capacity change or a package upgrade needs a restart, and a restart replaces
the pool: handles on the old device go dead. The role therefore drains first.
It stops each running user service in `guildmaster_drain_user_units` list
order, waits until nothing holds the device, restarts the daemon, verifies it,
and starts those services again in reverse order. List the managed cache before
admission so admission becomes ready before the cache starts. The explicit
start loop skips previously inactive user units. A stopped pool service is
started with the new settings.

Owner-service operations run under the owner account: the role invokes
`runuser -u <owner> -- env XDG_RUNTIME_DIR=/run/user/<uid> systemctl --user`,
so the user-unit stop, start, probe and readiness commands execute with the
owner's identity against the owner's manager. Only the system-manager action
that replaces `user@UID.service` runs as root. Each client-side stop,
replacement and readiness query is bounded by
`guildmaster_client_manager_timeout`; a job that cannot finish inside that
bound may still be queued in systemd, and the readiness proof is what decides
success.

A user-manager restart follows the same policy. Restarting `user@UID.service`
replaces every service the manager runs, so the role stops the drain units that
belong to that client first, waits for a complete and empty holder scan while
the pool is active, replaces the manager, proves the new process holds the
group and answers through `systemctl --user`, and starts the units that were
running again. Enabled units return with the new manager; units outside the
drain list, including transient scopes and manually started jobs, are
terminated with it. Check mode reports the restart it would make without
stopping or replacing anything.

## Variables

| Variable                             | Default                      | Meaning                                                |
| ------------------------------------ | ---------------------------- | ------------------------------------------------------ |
| `guildmaster_tokens`                 | `2`                          | Pool capacity                                          |
| `guildmaster_clients`                | `[]`                         | Accounts added to `guild`                              |
| `guildmaster_release`                | `v0.1-20251202git463382b-1`  | Release tag                                            |
| `guildmaster_packages`               | el10 and fc43 pins           | `file` and `sha256` per platform                       |
| `guildmaster_download_dir`           | `/var/cache/guildmaster-rpm` | Download location                                      |
| `guildmaster_manage_kernel_modules`  | `true`                       | Install `kernel-modules-extra` when `cuse` is missing  |
| `guildmaster_activate`               | `true`                       | Enable, start and verify the service                   |
| `guildmaster_start_timeout`          | `30`                         | Seconds to wait for the unit to settle                 |
| `guildmaster_drain_user_units`       | `[]`                         | `{user, unit}` services stopped around a restart       |
| `guildmaster_drain_timeout`          | `600`                        | Seconds to wait for the device to have no holders      |
| `guildmaster_client_manager_timeout` | `120`                        | Seconds to wait for a replacement manager to be ready  |
| `guildmaster_analysis_roots`         | host paths                   | Where manager credentials and runtime sockets are read |

_Table 1: Role variables; `meta/argument_specs.yml` holds the full contract._

The verification is strict for every variable below: `guildmaster_tokens` is an
expectation, and only the running pool's own command line satisfies it. A
`make check` run defers verification of a planned start or restart, because the
dry run has applied neither; it never accepts an unknown capacity. The wait
makes at least one retry even at `guildmaster_start_timeout: 0`, so an
exhausted or failed wait always passes through the classified diagnostics. A
stopped unit or a live capacity mismatch still settles the wait and is decided
by the assertion.

Moving a pin means taking both checksums from the new release's published
`SHA256SUMS`, never from bytes just downloaded.

## Operator actions

- If the kernel has no `cuse` module and no matching `kernel-modules-extra`
  exists, update the kernel together with `kernel-modules-extra`, reboot, and
  run the playbook again.
- Adding an account to `guild` does not change processes already running. The
  role restarts a stale user manager itself; a caller that runs only the
  `clients` entry point with `guildmaster_activate: false` leaves it to the
  admission role's preflight, which names the manual restart.
- If the manager restart or its readiness proof fails, the role stops with the
  manager's status, a bounded journal, the account identity, the previous and
  new process identifiers and the credential fields. It starts the drain units
  it stopped again before reporting and names any that would not start; the
  owner's admission activation starts those services on the next provisioning
  run once the manager holds the group.
- A manager refresh requires the token device to have no holders, the same
  barrier a pool replacement uses. The role drains only the refreshed client's
  units, so a pool shared by several client accounts must be refreshed at a
  quiet point when another client holds the device. The site role in this
  repository configures one client.

## Example

```yaml
- name: Provide a two-slot pool for the owner's builds
  hosts: servers
  become: true
  roles:
    - role: df12.buildlimits.guildmaster
      vars:
        guildmaster_tokens: 2
        guildmaster_clients: [dev]
        guildmaster_drain_user_units:
          - user: dev
            unit: buildlimits-sccache.service
          - user: dev
            unit: buildlimits-supervisor.service
```

## Tests

The `rocky10` Molecule scenario installs and configures the pool in a systemd
container, checks idempotence, and checks that activation refuses to proceed
without CUSE and that a checksum mismatch stops the installation. Rootless
containers cannot provide CUSE, so a running pool is exercised by the
guildmaster-rpm guest tests, not here.

The scenario also runs the production verifier against simulated evidence: a
retained matching capacity, a rotated start-up line, a journal that disagrees
with the command line, a command line with another capacity or none, and a
failed journal query. Read-only command doubles and idle processes whose
command lines carry the capacity supply that evidence and record what they were
asked, and the cases assert which task decided each outcome. These are
controlled simulations of the verifier's decisions, not CUSE or pool coverage,
and the scenario labels them as such.

The `admission` role's `rocky10-manager-refresh` scenario exercises the client
authorization and manager recovery against a real lingering user manager. It
starts the manager before the grant, requires exactly one replacement whose
credentials and supervisor hold the group, and requires a second unchanged run
to leave the manager and an unrelated user service running. It then recreates
stale credentials after admission is installed and checks that recovery
restores the enabled units and terminates a transient unit in
`buildlimits.slice`.
