# ADR 0028: Set the PSI kernel argument through grubby

## Status

Accepted on 2026-12-16.

## Context

The EL10 6.12 kernel builds Pressure Stall Information (PSI) in but disables it
by default, so enabling it takes the kernel argument `psi=1` and a reboot. The
`system` role has to change every boot entry, keep later kernel installs
consistent, and never reboot the host.

## Decision

Update the boot entries with `grubby --update-kernel=ALL`, adding `psi=1` or
removing only `psi=1`, and edit `/etc/kernel/cmdline` and the
`GRUB_CMDLINE_LINUX` assignment only when they already exist. The role skips
the whole step on a host that has no `grubby`, instead of failing the run. The
skip carries a warning only when `system_psi_enabled` is true; with PSI off the
skip is silent, because a warning on every host that never asked for PSI is
noise.

## Evidence

Real grubby 8.40-83.el10 was run in a Rocky 10 container against a scratch BLS
directory (`--bls-directory`) holding two entries, one carrying `psi=0 foo=1`.
It confirmed the semantics that the test double,
`molecule/rocky10/files/fake-grubby.sh`, mimics:

- `--update-kernel=ALL --args=psi=1` adds the argument and replaces `psi=0`.
- Repeating it leaves every entry file byte-identical.
- `--remove-args=psi=1` removes only that argument and leaves `foo=1` and a
  `psi=0` alone.
- `--info=ALL` prints one quoted `args="..."` line per entry, which is what
  `tasks/psi.yml` parses.

## Consequences

- Entries stay consistent for both BLS and legacy GRUB layouts, because grubby
  owns the format.
- The fake can drift from real grubby; this record is the reference for what it
  must reproduce.
- A host without `grubby` gets no PSI argument, and the rest of the `system`
  role is unaffected. With `system_psi_enabled` true the skip is visible as a
  warning. With it false the skip is silent, so silence does not show that
  `psi=1` was removed: a host that gained it earlier keeps it until `grubby`
  is present for a run with PSI off.
- The reboot marker is written and cleared only inside `psi_boot.yml`, so a
  host without `grubby` never updates it. A marker left by an earlier run
  stays until the next reboot clears `/run`.
