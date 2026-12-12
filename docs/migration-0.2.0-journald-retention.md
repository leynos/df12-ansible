# Migrating to 0.2.0: journald retention

## Who should read this

Anyone who runs `make site` against a host with the `system` role, and anyone
who relies on the journal for crash or compile-admission evidence. The role now
persists journald disk-usage limits in
`/etc/systemd/journald.conf.d/60-dev-env-retention.conf` and restarts an active
`systemd-journald` (or starts a failed one) when that file changes.

## Impact at a glance

| Priority             | Area                       | What to do                                                             |
| -------------------- | -------------------------- | ---------------------------------------------------------------------- |
| Required             | Hosts with a journal cap   | Expect up to 32 GiB of journal use instead of the previous 4 GiB cap   |
| Required             | First provisioning run     | Allow one `systemd-journald` restart when the drop-in first appears    |
| Review if customized | Existing journald drop-ins | Rename a later-sorting file if it must not override the managed limits |
| Review if measured   | Retention assumptions      | Confirm three days of history after normal build load                  |

_Table 1: Obligations when moving to the managed journald retention limits._

## 1. Allow the larger disk budget

The stock limit is 10% of the journal's file system, capped at 4 GiB, for the
default journal namespace; a journal configured by a separate
`journald@NAMESPACE.conf` reads its own drop-ins and is not bounded by this
managed value. The managed drop-in raises `SystemMaxUse` to `32G`, sets
`SystemKeepFree=100G`, pins `SystemMaxFileSize=1G` and leaves `SystemMaxFiles`
at 100. On a host with the observed rate of about 6.3 GB per day, that is
roughly five days of history instead of about sixteen hours. The journal can
therefore occupy up to 28 GiB more than before.

The file limits are part of the change. systemd's default `SystemMaxFileSize`
is one eighth of `SystemMaxUse`, capped at 128 MiB, and `SystemMaxFiles`
defaults to 100; together those defaults would vacuum archived history at about
12.5 GiB, or roughly two days at the observed rate, even with a 32 GiB
`SystemMaxUse`. The managed `1G` file size leaves the size budget in charge.

journald enforces whichever limit is reached first, so `SystemKeepFree` can
shorten retention on a busy disk. Check the journal's file system before the
first run:

```bash
df -h /var/log/journal
journalctl --disk-usage
```

Change `system_journald_max_use`, `system_journald_keep_free` or
`system_journald_max_file_size` in host or group variables when the default
budget is unsuitable. The size values accept a positive decimal size of at most
five digits with an optional `K`, `M`, `G` or `T` suffix, using binary units. A
bare number is bytes; give a unit for these limits. `system_journald_max_files`
is a positive integer from 1 to 100000. `system_journald_max_use` must be at
least `1M` and at least twice `system_journald_max_file_size`; journald raises
a smaller budget to twice its 512 KiB file minimum.
`system_journald_max_file_size` must be between `512K` and `4G`; journald
raises a smaller file size to 512 KiB and caps a compact-mode file at 4 GiB.
journald also rounds both sizes up to the system page size before applying the
two-file rule. The effective file size can be up to one page larger than
requested, and the effective total can be up to two pages larger when journald
raises it to twice the aligned file size; on 4 KiB pages the `1026K`/`513K`
pair grows by 6,144 bytes. The `4G` cap is one byte below 4 GiB.

## 2. Expect one journald restart

journald reads this configuration only at start-up. The role's handler restarts
`systemd-journald` when the drop-in changes, the service is active, and check
mode is off. The first run that creates the file therefore restarts the daemon
once; later unchanged runs do not. The restart does not interrupt SSH sessions
or running builds.

To defer the restart, set `system_journald_apply: false`. The drop-in is still
written, and the running daemon keeps its old limits until it next starts. On a
host where journald is stopped, the handler leaves it stopped. A unit in the
`failed` state is started and confirmed active, even when the failure predates
the change: the role treats a failed journal daemon as a fault to recover, not
as an operator stop. The role records the drop-in checksum in a
pending-activation marker before every write and clears it when the write
changes nothing, so a completed no-op does not restart journald. An outstanding
write is recorded as `pending`; a run stopped before the outcome is recorded
therefore schedules one activation, because the role cannot prove the template
was a no-op. If the template changes the drop-in, including a mode-only repair,
it records a `changed` outcome that the next run retries even when the checksum
and timestamp match. The handler marks the marker `activating` before touching
the service and clears it only after a confirmed activation, while a
last-restart stamp records success. If an attempted restart fails, the play
stops and leaves the marker, so the next run retries the activation even though
the drop-in is unchanged. If the failed restart left the unit `failed`, that
retry starts the unit instead of restarting it. A metadata-only repair or a
change without a newer timestamp is still recovered from the marker. A restart
that returns success but leaves the unit `failed` is caught by a fresh probe
and also fails the play; a recovery start that does not confirm `active` fails
the play.

## 3. Check existing drop-ins for precedence

journald sorts every drop-in by filename across `/etc`, `/run`,
`/usr/local/lib` and `/usr/lib`, and the last assignment of a single-valued
option wins. The managed file is named `60-dev-env-retention.conf`:

- A file sorted before it, such as `10-operator.conf`, is overridden by the
  managed limits.
- A file sorted after it, such as `90-operator.conf`, overrides the managed
  limits and makes the persisted values differ from the effective ones.

The role never edits another drop-in or the vendor
`/etc/systemd/journald.conf`. Rename or remove a later-sorting file that sets
`SystemMaxUse` or `SystemKeepFree`, or put the intended values in the role
variables instead.

## 4. Confirm retention after normal build load

After the host has run its normal build workload for three days, run as the
owner:

```bash
journalctl --user -n +1 -o short-iso
```

The printed timestamp is the oldest retained user-journal entry. A timestamp
more than three days old shows the retained window reaches back that far, but
one old entry does not prove the intervening history is continuous. After
normal build load, record the oldest and newest timestamps and the entry count
for the window, and report any gaps; that window is the acceptance evidence.
Repeat after a busy period: the cap bounds space, not time, so a higher log
rate shortens the window.

Three related checks show the source configuration, the file set and the
current footprint:

```bash
systemd-analyze cat-config systemd/journald.conf
journalctl --disk-usage
journalctl --header
```

`cat-config` proves which assignment is last in the merged sources, not which
values the running daemon consumed. `--disk-usage` reports the combined
footprint of active and archived files; it does not distinguish runtime from
persistent storage. `--header` lists the journal files, their paths and their
timestamps; an old file under `/var/log/journal` does not prove that new
entries are written there.

## What does not need to change

- `Storage=` and `Compress=` are unchanged. The role sets neither. Persistent
  storage must already be enabled, or be enabled by the operator, for these
  limits to retain history; the role manages only the four retention limits.
- The vendor `/etc/systemd/journald.conf` and other drop-ins are untouched.
- Existing journal files are not deleted. A smaller cap takes effect as
  journald vacuums archived files.
- Per-user journal splitting and file permissions are unchanged.
- Compile-admission metrics keep their existing trust and history caveats;
  journald rate limits and vacuuming can still lose records.

## Migration checklist

- [ ] Check free space on the journal's file system.
- [ ] Decide whether the default `32G` and `100G` limits suit the host.
- [ ] Inspect existing journald drop-ins for later-sorting overrides.
- [ ] Run `make site` and allow the one-time `systemd-journald` restart.
- [ ] Confirm `systemd-analyze cat-config systemd/journald.conf` shows the
      managed values last.
- [ ] Confirm `Storage=` is `auto` or `persistent` and that the newest file
      under `/var/log/journal` is current, or follow the persistent-storage
      repair in "Common errors and fixes".
- [ ] After three days of normal build load, record the oldest and newest
      user-journal timestamps and the entry count for the window.
- [ ] Confirm the window reaches back at least three days and report any gaps.
- [ ] Record the retention result alongside other host acceptance evidence.

## Common errors and fixes

- **Error:** the role refuses the value before writing anything:

  ```text
  [system-journald-invalid-size] system_journald_max_use must be a positive
  decimal size of at most five digits, with an optional K, M, G or T suffix; got '0'.
  ```

  - **Fix:** Correct the value. A bare `0`, a leading zero, a decimal point, a
    lowercase unit, or more than five digits is refused. Use a value such as
    `32G`.
- **The journal shows only runtime data:** `journalctl --disk-usage` reports a
  combined total, not separate runtime and persistent sections. New entries do
  not reach a persistent file, or the newest file under `/var/log/journal` is
  stale. An old file can remain after storage changes to `volatile`, so its
  existence alone is not proof of current persistent logging.
  - **Fix:** Read `systemd-analyze cat-config systemd/journald.conf` for
    `Storage=` regardless of whether a file exists. With `Storage=none`,
    storage is disabled, so no retention limit can keep history; set
    `Storage=auto` or `persistent` in an operator-owned drop-in sorted after
    the file that assigns `none`. With `Storage=volatile`, entries live only
    in `/run`; set `Storage=auto` or `persistent` the same way. After choosing
    `Storage=auto`, create the directory when it is missing, or correct an
    existing but unwritable directory:

    ```bash
    sudo install -d -o root -g systemd-journal -m 2755 /var/log/journal
    ```

    With persistent storage configured, restart the daemon, flush the runtime
    entries and confirm the newest persistent file is current:

    ```bash
    sudo systemctl restart systemd-journald.service
    sudo journalctl --flush
    ls -lt /var/log/journal/*/system.journal | head -1
    ```

    A restart alone does not reliably move volatile entries to disk.
- **The effective value differs from the role variables:** A drop-in sorted
  after `60-dev-env-retention.conf` assigns the same option.
  - **Fix:** Read `systemd-analyze cat-config systemd/journald.conf`, then
    rename or remove the later-sorting file.
- **The daemon did not restart:** The service was inactive when the drop-in
  changed, or `system_journald_apply` is false.
  - **Fix:** Start the service, or restart `systemd-journald` when convenient.
    A failed restart leaves the pending marker, and the next run retries it.
- **The play failed at the restart step:** `systemctl try-restart` returned
  non-zero and journald is still active.
  - **Fix:** Correct the service fault, then rerun the playbook. The pending
    marker remains, so the next run retries the restart even though the
    drop-in is unchanged. To roll back the live limits, keep
    `system_journald_apply: true`.
- **The play failed at the restart step and journald is not running:**
  `try-restart` stopped the unit and its new start failed, so the unit can be
  `failed`.
  - **Fix:** Repair the service fault. The next run starts a unit left
    `failed` and confirms it is active before clearing the marker. If that
    start fails, run `sudo systemctl start systemd-journald.service` and
    confirm `systemctl is-active systemd-journald.service` before rerunning.
    `try-restart` does not start a non-running unit.
- **History is shorter than expected:** The log rate is higher than the
  measurement, entries are larger, or `SystemKeepFree` is being reached.
  - **Fix:** Review `journalctl --disk-usage`, `journalctl --header`, the file
    system's free space and the build-limits metrics volume before raising the
    cap.
