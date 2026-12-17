# Migrating hosts to the `psi=1` kernel argument

## What changes

The `system` role now adds the kernel argument `psi=1` to every boot entry. The
EL10 6.12 kernel builds Pressure Stall Information (PSI) in but disables it by
default, so a host that has not been changed has no `/proc/pressure` and no
cgroup `*.pressure` files.

The switch is `system_psi_enabled`, and its default is `true`. A playbook run
therefore changes the boot configuration of every managed host unless the host
opts out. The role never reboots: PSI starts at the next reboot.

## Who should read this

- Operators of existing managed hosts, who must choose a reboot window and
  confirm PSI afterwards.
- Operators of hosts that must keep the stock kernel arguments, who must set
  `system_psi_enabled: false` before the next run.
- Anyone whose tooling reads `/proc/pressure`, which stays absent until the
  reboot.

## Impact at a glance

| Priority | Area                       | What to do                                           |
| -------- | -------------------------- | ---------------------------------------------------- |
| Required | Every managed host         | Run the playbook, then reboot in a chosen window.    |
| Optional | Hosts that must stay stock | Set `system_psi_enabled: false` before the next run. |
| None     | Hosts without `grubby`     | The role skips the step and prints a warning.        |

_Table 1: Obligations when adopting the PSI kernel argument._

## 1. Run the playbook

The role reads the boot entries with `grubby --info=ALL`, runs
`grubby --update-kernel=ALL --args=psi=1` only when an entry lacks the
argument, and keeps `/etc/kernel/cmdline` and the `GRUB_CMDLINE_LINUX`
assignment in step when those files exist. A second run changes nothing.

While the running kernel disagrees with the boot configuration, every run
prints a "Reboot required" warning, sets the `system_psi_reboot_required` fact
and keeps the marker file `/run/psi-reboot-required`. The reboot clears the
marker.

## 2. Reboot and verify

```bash
grep -o 'psi=1' /proc/cmdline
ls /proc/pressure
```

The second command lists `cpu`, `io` and `memory`.

## 3. Opt a host out

Set `system_psi_enabled: false` and rerun the playbook. The role removes only
`psi=1`, so an operator-set `psi=0` stays, and reports a pending reboot until
the running kernel agrees.

The users' guide describes the setting under
[Pressure Stall Information](users-guide.md#pressure-stall-information), and
[ADR 0028](adrs/adr-0028-psi-kernel-argument-through-grubby.md) records why the
role uses `grubby`.
