# Migrating guildmaster capacity verification to command-line evidence

## Who should read this

Anyone who runs `make site` against a host with the guildmaster token pool, and
anyone who reads `df12.buildlimits.guildmaster_info` results. The role no
longer requires the daemon's start-up journal line. It reads the capacity from
the `--tokens` value in the running process's own command line, and treats the
journal line as optional corroboration.

This note supersedes the evidence rule in the
[invocation-bound evidence migration note](migration-issue-422-guildmaster-journal-evidence.md),
which still describes the invocation binding correctly. It carries no version
bump of its own; the change ships in whatever release follows `0.1.0`. The
[rationale](rfc-concurrent-build-limits.md#2026-12-05-verify-capacity-from-the-main-process-argument-vector)
cites the daemon source.

## Impact at a glance

| Priority           | Area                                      | What to do                                                                            |
| ------------------ | ----------------------------------------- | ------------------------------------------------------------------------------------- |
| None               | Hosts whose pool has run since a rotation | Rerun `make site`; no drain or restart is needed                                      |
| Required if called | Playbooks reading `guildmaster_info`      | Compare `argv_capacity`, and treat a non-null `logged_capacity` as corroboration only |
| Review if enabled  | Recovery notes that restart on this error | Remove the restart step for the old missing-line failure; it no longer occurs         |

*Table 1: Obligations when adopting command-line capacity evidence.*

## 1. Stop restarting a healthy pool to restore a journal line

On 5 December 2026 `make site` failed on a pool that had run since 15 November
because the journal no longer held its start-up line. The role now verifies
that pool without a restart.

### Before: a rotated journal stops every deploy

```console
fatal: [host]: FAILED! => {"msg": "guildmaster.service is active on invocation
4c1d... and its readable journal holds no 'token pool capacity N' line. ..."}
```

The task `Fail when the retained journal holds no capacity line` ended the run,
and the advice was to drain the pool and restart it.

### After: the command line decides

The run passes while the process's command line shows the configured capacity:

```console
$ tr '\0' ' ' < /proc/$(systemctl show -p MainPID --value guildmaster.service)/cmdline
/usr/bin/guildmaster --tokens=4
```

The task and its restart advice are gone. Do not drain or restart a pool only
because its start-up line has rotated.

## 2. Read the new return fields

The module reports `argv_capacity`, `argv_error` and `argv`. `logged_capacity`
keeps its meaning but is no longer the evidence.

### Before: the journal line as the only evidence

```yaml
- name: Require the configured capacity
  ansible.builtin.assert:
    that:
      - pool.active_state == 'active'
      - pool.logged_capacity == 2
```

### After: the command line, corroborated by the journal

```yaml
- name: Require the configured capacity
  ansible.builtin.assert:
    that:
      - pool.active_state == 'active'
      - pool.argv_capacity == 2
      - pool.logged_capacity is none or pool.logged_capacity == 2
    fail_msg: >-
      capacity {{ pool.argv_capacity }} ({{ pool.argv_error }}) on invocation
      {{ pool.invocation_id }}
```

Every null `argv_capacity` comes with a non-empty `argv_error`, including the
cases where the unit has no `InvocationID`, is not active, or changed
invocation during the observation, so a failure message that quotes it always
names a cause. A null `logged_capacity` is normal for a long-running pool.

## What does not need to change

- The strict comparison. A process started with a capacity that differs from
  `guildmaster_tokens` still fails, and a stopped or failed unit still fails.
- The invocation binding. A changed `InvocationID`, or a changed `MainPID`,
  during the observation still withholds the evidence and fails.
- The check-mode deferral. `make check` still skips verification of a start or
  restart it has not applied.
- The absence of an automatic restart, and the drain consumers of `holders`.

## Migration checklist

- [ ] Rerun `make site` on any host that stopped at the missing-line failure.
- [ ] Update playbooks that read `guildmaster_info` to use `argv_capacity`.
- [ ] Remove automation that restarts the pool when the start-up line is gone.
- [ ] Keep the drain-and-restart recovery for pools started without `--tokens`
      or with the wrong capacity.

## Common errors and fixes

- **Error:** `Fail when the argument vector establishes no capacity`
  - **Fix:** read the quoted reason. A pool started without `--tokens`, or whose
    process cannot be read, needs a drain and restart at a quiet point. A
    changed main PID means the unit restarted mid-check: rerun.
- **Error:** `Require the configured capacity`
  - **Fix:** the process was started with another capacity than
    `guildmaster_tokens`, for example before the setting changed. Drain and
    restart at a quiet point.
- **Error:** `Require a retained journal line to agree with the command line`
  - **Fix:** the journal and the command line name different capacities.
    Inspect both before restarting; neither is trusted.
