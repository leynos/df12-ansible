# Migrating to 0.2.0: the Cargo lease and rustup's self-update

## Who should read this

Operators of hosts where `rust_cleanup_lease_cargo` is `true`. With the
variable at its default, `false`, nothing changes.

Before this change, installing a Rust toolchain could remove the lease shim.
Rustup's automatic self-update put its own `cargo` proxy back, and builds then
ran without a lease. The role now prevents that and repairs what still slips
through. The
[ADR 0029 addendum](adrs/adr-0029-replace-rustup-cargo-proxy-for-build-tree-lease.md)
gives the reasons.

## Impact at a glance

| Priority          | Area                 | What to do                                            |
| ----------------- | -------------------- | ----------------------------------------------------- |
| Required          | Python on the host   | Have `python3` 3.11 or newer.                         |
| Required          | Custom `RUSTUP_HOME` | Set `rust_cleanup_rustup_home` to the same directory. |
| Review if enabled | Updating rustup      | Update rustup with `rustup self update`.              |
| Optional          | The new journal line | Watch for it to see when the shim was put back.       |

*Table: What operators of leasing hosts have to do.*

## 1. Check the host's Python

The role reads rustup's settings with the host's `python3`. It needs Python
3.11 or newer. On an older host the role stops before it lays the shim.

## 2. Name a custom rustup home

`rust_cleanup_rustup_home` must equal the `RUSTUP_HOME` that builds use. The
default is `~/.rustup`, as rustup's is. If the two differ, toolchain installs
read other settings and still remove the shim. A single build or toolchain
install with a temporary `RUSTUP_HOME` does so too: that home has its own mode,
`enable` unless set. The next sweep that runs repairs the entry, and
`--no-self-update` on that command avoids it.

## 3. Run provisioning

The role sets rustup's `auto-self-update` to `disable` while leasing is on. It
records the earlier mode first. It also installs a repair that
`rust-cleanup.service` runs before each sweep.

## 4. Update rustup by hand

Under that rustup home, rustup no longer updates itself when it installs a
toolchain. To update it, run:

```bash
rustup self update
```

That command removes the shim. The next sweep that runs restores it. Builds in
between run without a lease. To close that window sooner, rerun provisioning,
or have a sweep run the repair. A start request made while a sweep is already
running joins that run, which is past its repair step, so wait for it to end
first:

```bash
while [ "$(systemctl --user is-active rust-cleanup.service)" = activating ]; do
  sleep 30
done
systemctl --user start rust-cleanup.service
grep -xF '# rust-cleanup-lease cargo shim: managed by Ansible, do not edit' \
  ~/.cargo/bin/cargo
```

`~/.cargo/bin/cargo` is the default entry. If `rust_cleanup_cargo_shim_path`
names another one, check that path instead.

The start command returns when that sweep has finished. `grep` prints the
marker line when the shim is back, and prints nothing and fails when the entry
is anything else. Make that check: the service ignores a failed repair, so a
successful start proves nothing.

When the repair puts the shim back, the service logs one line at warning
priority:

```text
rust-cleanup: restored the cargo lease shim at <path>: rustup had put its proxy back
```

A repair that cannot do its work names the cause:

```text
rust-cleanup: cargo lease shim not restored at <path>: the repair could not get its lock <lock>
rust-cleanup: nothing restored at <path>: the shim copy <copy> is gone, as when leasing is switched off
```

The first is a warning: something else held the lock for 60 seconds, and the
next sweep tries again. The second is information only. It is normal while
leasing is being switched off; if the copy was lost some other way, the
service's next check warns that builds run without a lease.

## Switching leasing off

Set `rust_cleanup_lease_cargo` to `false` and run provisioning. The role
removes the repair, restores rustup's proxy and restores the earlier
`auto-self-update` mode. A mode other than `disable` that somebody set since is
kept.

An empty `repair.lock` stays in `~/.local/libexec/rust-cleanup`. A repair may
already have it open, and a later switch-off must wait on that same file. This
also applies when switching off to roll the change back.

## What does not need to change

Hosts without leasing are not touched. The launcher, the unleased-run journal,
the sweep and the timer behave as before.

## Migration checklist

- [ ] `python3 --version` on each leasing host reports 3.11 or newer.
- [ ] `rust_cleanup_rustup_home` matches the builds' `RUSTUP_HOME`.
- [ ] Provisioning has run.
- [ ] Where new rustup releases are wanted, the maintenance routine includes
      `rustup self update`.

## Common errors and fixes

`rust_cleanup_lease_cargo needs python3 3.11 or newer on the host to read
rustup's settings; this python3 is <version>`:
Install a newer `python3`, or leave leasing off on that host.

`cannot read <path>: <reason>`: Rustup's `settings.toml` is not valid TOML, or
holds a mode rustup does not know. Correct the file and run provisioning again.

`rust-cleanup: WARNING: cargo lease shim replaced at <path>: builds run without
a lease; rerun provisioning`:
The `cargo` entry is not the shim and the repair did not restore it. See what
is at `<path>`, then run provisioning.
