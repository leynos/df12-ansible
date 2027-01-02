# Migrating to the buildlimits OOM ranking settings

## What changes

The `df12.buildlimits.admission` role gains two variables that rank its control
plane services below compiles for the kernel's out-of-memory killer:

- `admission_supervisor_oom_score_adjust`
- `admission_sccache_oom_score_adjust`

Both are unset by default, and each takes a whole number from 0 to 799.

## What to do

Nothing, unless a host should rank a service. With both variables unset the
role writes no drop-in and changes no process.

## What setting a variable does

The role writes `10-oom.conf` beside the service's unit in
`~/.config/systemd/user/`, reloads the user manager and re-scores the running
main process in place. No service is restarted. Unsetting the variable removes
that file only, and a running process keeps its score until the service next
restarts.

Read
[Memory pressure and OOM ranking](users-guide.md#memory-pressure-and-oom-ranking)
before lowering the sccache server's score.
