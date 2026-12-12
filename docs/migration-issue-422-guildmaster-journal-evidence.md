# Migrating guildmaster capacity verification to invocation-bound evidence

> **Superseded in part.** The evidence rule below, which requires the start-up
> line and fails when it is missing, was replaced on 2026-12-05. See the
> [command-line evidence migration note](migration-guildmaster-argv-capacity-evidence.md).
> The invocation binding and the diagnostics other than the missing-line one
> still apply.

## Who should read this

Anyone who runs `make site` against a host with the guildmaster token pool, and
anyone who reads `df12.buildlimits.guildmaster_info` results. The role still
accepts only the start-up line that the *current* invocation logged, and still
fails when that evidence is missing. What changes is how it reports the failure
and what the module returns alongside the capacity.

This note covers the change from collection version `0.1.0` to its next patch
release. It carries no version bump of its own; the change ships in whatever
release follows `0.1.0`. See site issue 422 and the
[rationale](rfc-concurrent-build-limits.md#2026-11-30-verify-capacity-only-from-the-current-invocations-journal).

## Impact at a glance

| Priority           | Area                                            | What to do                                                                                           |
| ------------------ | ----------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| Required           | Operators hitting a verification failure        | Read the diagnostic to learn which evidence is missing, then follow the matching remedy              |
| Required if called | Playbooks reading `guildmaster_info`            | Treat a null `logged_capacity` as one of three cases, using `invocation_id` and `invocation_changed` |
| Review if enabled  | Recovery automation around a failed `make site` | Confirm it does not restart the pool automatically; the role still never does                        |

*Table 1: Obligations when adopting invocation-bound capacity evidence.*

## 1. Read the diagnostic instead of the old retry message

A failed capacity check used to end with an exhausted-retry message that did
not say why the wait had given up. Each outcome now has its own task and
message.

### Before: an undifferentiated failure

A driver script could only see that the play failed:

```console
fatal: [host]: FAILED! => {"msg": "The task includes an option with an undefined variable."}
```

### After: a classified diagnostic

The failure names the evidence that was missing:

```console
fatal: [host]: FAILED! => {
    "msg": "guildmaster.service is active on invocation 4c1d... after 15 retries
    within 30s, and its readable journal holds no 'token pool capacity N' line.
    Expected capacity: 4 (configured, not observed). ..."
}
```

Use `journalctl --system _SYSTEMD_INVOCATION_ID=<id>` with the invocation the
message quotes. If the pool has no current invocation, or its invocation
changed during the check, the message says so instead and the remedy differs.

## 2. Read the new return fields

The module reports `invocation_id` and `invocation_changed`. A null
`logged_capacity` now has three meanings, and these fields distinguish them.

### Before: a bare capacity comparison

```yaml
- name: Require the configured capacity
  ansible.builtin.assert:
    that:
      - pool.logged_capacity == 2
```

### After: identity alongside the capacity

```yaml
- name: Require the configured capacity
  ansible.builtin.assert:
    that:
      - pool.active_state == 'active'
      - pool.logged_capacity == 2
    fail_msg: >-
      capacity {{ pool.logged_capacity }} on invocation
      {{ pool.invocation_id }}
      {{ '(changed during the check)' if pool.invocation_changed else '' }}
```

A null capacity means the unit has no invocation, its readable journal holds no
capacity line, or the invocation changed during the observation. It never means
the pool is healthy at the configured capacity.

## What does not need to change

- The strict assertion. A live capacity that differs from `guildmaster_tokens`
  still fails, and a stopped or failed unit still fails.
- The check-mode deferral. `make check` still skips verification of a start or
  restart it has not applied, and never accepts an unknown capacity in its
  place.
- The absence of an automatic restart. The role reports missing evidence; it
  does not restart the pool to recreate it. The drain-and-restart recovery in
  the [users' guide](users-guide.md#when-capacity-verification-fails) is still
  an operator action at a quiet point.
- The drain consumers. `restart.yml` reads `holders` and `holders_complete`,
  which keep their behaviour.

## Migration checklist

- [ ] Read the four diagnostic messages and the remedy for each.
- [ ] Update any playbook that reads `guildmaster_info` to use
      `invocation_id` and `invocation_changed` when `logged_capacity` is null.
- [ ] Confirm any recovery automation does not restart guildmaster
      automatically after a failed verification.
- [ ] Apply the change at a quiet point and rerun `make site`.

## Common errors and fixes

- **Error:** `Fail with the module's query error`
  - **Fix:** `systemctl show` or `journalctl` failed. Read the quoted command
    and error; fix the query failure, then rerun. Nothing is known about the
    pool.
- **Error:** `Fail when the active unit reports no invocation`
  - **Fix:** the unit is active but reports no `InvocationID`. Starting an
    active unit is a no-op that keeps the missing invocation, so investigate
    the unit's state and journal; drain and restart the pool only if the unit
    must be replaced.
- **Error:** `Fail when the unit never became active`
  - **Fix:** the unit stayed `activating` for the whole timeout. Inspect its
    status and journal, including the exit status; exit status 2 means the
    daemon rejected `--tokens`.
- **Error:** `Fail when the invocation changed during verification`
  - **Fix:** the pool restarted mid-check. Confirm the invocation settles and
    rerun the playbook.
- **Error:** `Fail when the retained journal holds no capacity line`
  - **Fix:** drain at a quiet point, restart `guildmaster.service`, confirm the
    new invocation logs the configured capacity, then rerun `make site`. Do not
    restart while work or `/dev/guild` holders remain.
