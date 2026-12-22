# Migrating to 0.2.0: journald flush recovery

## What changes

The `system` role now installs a timer, `df12-journald-flush-recovery.timer`,
that returns journald to disk after a low-space spell. When the file system
holding `/var/log/journal` is too full for a new journal file, journald logs to
`/run/log/journal` and deletes `/run/systemd/journal/flushed`. It looks for the
system journal again only while that flag exists, so it stays in memory even
after space is freed. The timer notices that state and runs
`journalctl --flush` once the file system has room for the effective
`SystemKeepFree` reserve, the runtime journal and one more journal file.

The switch is `system_journald_flush_recovery`, and its default is `true`. A
playbook run therefore installs a oneshot service, a timer and a small Python
program in `/usr/local/libexec/df12-journald-flush-recovery/` on every managed
host unless the host opts out. On a host with volatile storage, or with a
healthy persistent journal, each run of the service ends at its first check and
logs nothing.

## Who should read this

- Operators of existing managed hosts, who gain an automatic
  `journalctl --flush` and should know when it can run.
- Operators of hosts that must not run extra timers, who must set
  `system_journald_flush_recovery: false` before the next run.
- Operators who set `WatchdogSec` for journald, or who keep very large runtime
  journals, who should choose the oversize behaviour.

## Impact at a glance

| Priority | Area                          | What to do                                                  |
| -------- | ----------------------------- | ----------------------------------------------------------- |
| None     | Hosts with a healthy journal  | Run the playbook; the timer logs nothing.                   |
| Optional | Hosts that must not run it    | Set `system_journald_flush_recovery: false` before the run. |
| Optional | Hosts with large runtime logs | Choose `refuse` or `shed` and set the size limit.           |
| None     | Hosts with volatile storage   | The service does nothing.                                   |

_Table 1: Obligations when adopting the journald flush recovery timer._

## 1. Run the playbook

The role writes four settings into the service's command line and one into the
timer. All five are optional.

| Variable                                 | Default  | Meaning                                       |
| ---------------------------------------- | -------- | --------------------------------------------- |
| `system_journald_flush_recovery`         | `true`   | Install the timer; `false` removes it         |
| `system_journald_flush_interval`         | `5min`   | Delay after boot, and between checks          |
| `system_journald_flush_max_runtime_size` | `512M`   | The largest runtime journal flushed in one go |
| `system_journald_flush_oversize`         | `refuse` | `refuse`, or `shed` the oldest archived files |
| `system_journald_flush_backoff_seconds`  | `3600`   | Wait after a failed attempt before the next   |

_Table 2: Settings of the journald flush recovery._

The timer does not flush the moment room appears. journald caches the free
space for 30 seconds, and a flush on the old figure can delete older persistent
entries, so the first check to find room only records the time. A later check
at least 31 seconds on flushes if the room is still there. A flush therefore
follows the freeing of space within two timer intervals and two minutes, plus
the time the checks themselves take: about twelve minutes at the default
`5min`, unless a back-off is running. The two minutes are systemd's default
timer accuracy of one minute on each check. An interval shorter than 31 seconds
can add up to 31 seconds to that bound.

A second run changes nothing. A changed limit reloads systemd; a changed
interval also restarts the timer.

## 2. Choose the oversize behaviour

journald copies the runtime journal in one pass and pings its watchdog only
between passes. A flush that takes longer than `WatchdogSec` gets journald
killed. The role does not change `WatchdogSec`; it limits the size instead.

- `refuse` (the default) logs a `FAILED` line and leaves a runtime journal
  above the limit for an operator to handle. Nothing is deleted.
- `shed` deletes the oldest archived files of the default runtime journal down
  to the limit, then flushes. It never deletes the file journald is writing to
  or anything in the persistent journal. When the files in use alone are above
  the limit, shedding cannot help, so it deletes nothing and refuses. A vacuum
  that fails, or leaves the journal above the limit, ends without a flush.

Choose `shed` only when losing the oldest in-memory entries is acceptable.

## 3. Verify

```bash
systemctl status df12-journald-flush-recovery.timer
journalctl -t journald-flush-recovery
```

A line that starts `flushed` records a flush. A line that starts `waiting` says
what free space the timer needs. A line that starts `FAILED` is an error and
leaves the unit failed until the back-off passes.

## 4. Opt a host out

Set `system_journald_flush_recovery: false` and rerun the playbook. The role
stops and disables the timer, removes the units and the program, and reloads
systemd. A second run changes nothing.

The users' guide describes the settings under
[Returning journald to disk after a low-space spell](users-guide.md#returning-journald-to-disk-after-a-low-space-spell),
and the developers' guide describes the design under
[Journald flush recovery](developers-guide.md#journald-flush-recovery).
