# Migrating to 0.2.0: admission readiness checks

## What changed

The `df12.buildlimits.admission` role now treats an unsuccessful
`build-limits-status --json` query as a provisioning failure after a bounded
readiness wait. Transient startup failures can recover during that wait. If the
query remains unsuccessful, provisioning stops at the readiness task and
reports the final return code, stdout and stderr, supervisor service
properties, and up to 50 journal lines. It no longer continues into process or
credential checks after readiness fails.

The wait is controlled by two role variables:

- `admission_status_retries` defaults to `15` retries after the initial
  attempt.
- `admission_status_delay` defaults to `2` seconds between attempts.

The defaults allow at most 16 command attempts; command execution time adds to
the elapsed wait. Override either variable when configuring the admission role
if the host needs a different bounded startup wait.

After a successful query, the role reports malformed JSON, missing required
fields, unhealthy status, and a cache-mode mismatch separately. It checks
service state and the running PID before credentials. A stopped, restarting, or
vanished supervisor receives a service-state diagnosis. The device-group
diagnosis applies only when a running supervisor's actual credentials lack the
configured group.

## Who is affected

Operators provisioning hosts with `df12.buildlimits.admission` are affected. No
configuration migration is required: the new retry variables have defaults.
Provisioning now fails at readiness when the status command cannot query a
running, healthy supervisor, instead of potentially reporting a later process
or credential error.

## Operator actions

When readiness fails, use the reported command output, service properties and
journal tail to identify the startup problem. For current service details, run
these commands as the build-limits owner with that user's systemd runtime
environment:

```bash
systemctl --user status buildlimits-supervisor.service
journalctl --user --unit buildlimits-supervisor.service
```

Failure output may contain request labels and working directories from status
JSON or journal entries. Restrict access to retained playbook output
accordingly. After addressing the reported startup cause, rerun provisioning.

For a status-query or service-state failure, inspect the reported error and
journal first. If they show that the supervisor cannot access the configured
device because it has stale group credentials, group membership reaches a
process only when it starts; at a quiet point, restart the owner's
`user@<uid>.service` or reboot, then rerun provisioning. If the supervisor is
running but its actual credentials lack the device group, the role reports that
membership failure separately.
