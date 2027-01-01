# ADR 0031: No namespace sandboxing in buildlimits user units

## Status

Accepted on 2027-01-01.

## Context

The `df12.buildlimits.admission` role installs its supervisor, compiler cache
and outcome archive as units of the owner's user manager. The archive service
set `PrivateTmp=yes`, as a system service would for hardening, and every run
then failed with `reason: unreadable`.

systemd.exec(5) documents that file-system namespacing is not available to user
services on its own. For options that need it, the user manager enables
`PrivateUsers=` implicitly and runs the service in a private user namespace.
That namespace maps only the owner's user id, so root-owned `/` and `/home`
appear as uid 65534. The archiver refuses a state directory below an owner that
is neither the user nor root, which is a check worth keeping.

## Decision

No buildlimits user unit sets an option that needs a mount or user namespace.
The units keep the restrictions that need none: `NoNewPrivileges=`, `UMask=`,
the scheduling settings and the control group limits. `RestrictNamespaces=`
filters system calls only, so it is allowed. A service that needs file-system
isolation is installed as a system unit instead.

## Alternatives considered

- Accept uid 65534 in the archiver's path check. Any unmapped owner appears as
  that id, so the check would then accept directories that another user
  controls.
- Keep the options and bind the needed paths back. Binding does not change the
  owner that the namespace shows for the parent directories.
- Move the archive to a system unit. It reads and writes only the owner's
  private state, under the owner's own locks, so it would gain privilege and
  cross-manager ordering for no protection that is needed today.

## Consequences

- The archive service shares `/tmp` and the owner's view of the file system. Its
  protection is its own path checks and the restrictions listed above.
- `tests/test_buildlimits_user_unit_sandboxing.py` holds the forbidden options
  and checks every rendered unit template. A systemd release that adds such an
  option needs an addition there.
- The admission role's Molecule scenario starts the archive service through the
  user manager, so a unit that renders but cannot run fails in CI.
- An owner's drop-in can still set one of these options. The
  [users' guide](../users-guide.md) says how to find and remove it.
