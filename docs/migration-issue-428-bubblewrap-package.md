# Migrating hosts to the provisioned `bubblewrap` package

## What changes

The `packages` role now installs `bubblewrap` from the Rocky 10 BaseOS
repository. The package provides `/usr/bin/bwrap`, a low-level unprivileged
namespace sandbox.

Before this change nothing in the repository named `bubblewrap` or `bwrap`, and
no installed package depends on it. A host therefore had `bwrap` only if
somebody installed it by hand, and nothing detected its removal. The reference
host is that case: `bubblewrap-0.10.0-5.el10_2` came from a manual
`dnf install` on 20 November 2026, transaction 30 in `dnf history` (site issue
428).

## Who should read this

- Operators of existing managed hosts, who must run the playbook once and
  confirm that `bwrap` runs. Convergence adopts the declaration; it does not
  rewrite an earlier manual DNF transaction, and section 2 covers the one host
  whose audit requirement is that it must.
- Operators of fresh hosts, who need to do nothing beyond the normal
  provisioning run.
- Anyone who wrote a local check for `bwrap`, which the Rocky 10 `packages`
  Molecule scenario now performs.

## Impact at a glance

| Priority                       | Area               | What to do                                                    |
| ------------------------------ | ------------------ | ------------------------------------------------------------- |
| Required                       | Every managed host | Run `make site`; confirm `bwrap --version` reports a version. |
| Required on the reference host | Reference host     | Remove the manual package first so DNF records this install.  |
| None                           | Fresh host         | Provision normally; the playbook installs `bubblewrap`.       |

_Table 1: Obligations when adopting the `bubblewrap` declaration._

## 1. Run the playbook on an existing host

The role declares the package with `state: present`. Convergence is what adopts
the declaration: on a host that lacks the package it installs it, and on a host
that already has it DNF sees the package as satisfied and reports no change.

Before the first `make site` on a host that has not yet adopted it, complete
the operator preparation in the
[issue #426 CodeGraph memory-ceiling guide](migration-issue-426-codegraph-engine-memory-ceiling.md#operator-actions);
that convergence applies the engine's memory ceiling and drop-in.

Run this from the control environment. The target drives `ansible-playbook`
against `ansible/inventory.ini`, so one invocation can affect every host the
inventory targets, not only the machine you run it on:

```bash
make site
```

On the managed host, confirm that the executable runs, which is the outcome the
declaration exists to guarantee:

```bash
rpm -q bubblewrap
bwrap --version
```

If `bwrap` was previously installed by hand, that earlier manual transaction
stays the recorded provenance. Convergence is still sufficient for normal
migration. A new DNF transaction is only needed when the audit requirement is
specifically that the playbook, not a person, be recorded as the installer;
section 2 covers that case.

## 2. Replace a manual install on the reference host

The reference host carries the package from a manual transaction (transaction
30). Its audit requirement is that the playbook becomes the recorded installer,
and a no-op `state: present` run cannot honestly replace that history record:
DNF reports no change and leaves the manual transaction in place. Remove the
package first and let the playbook install it.

First confirm that nothing requires it. Run this query and inspect its output
before deciding to continue; it prints no package when the removal is safe:

```bash
dnf repoquery --installed --whatrequires bubblewrap
```

Stop any session using `bwrap` before removing it, because the binary
disappears from under that session. Then remove the package:

```bash
sudo dnf remove bubblewrap
```

`dnf remove` also warns that no package depends on `bubblewrap`; that is
expected.

Then run the playbook. This block runs on the control environment; the command
itself drives Ansible against the inventory. If the reference host has not yet
converged since the issue #426 memory ceiling landed, complete the preparation
in section 1 first:

```bash
make site
```

Finally, run these checks on the reference host itself.
`dnf history list bubblewrap` should now show a new `Install` transaction after
transaction 30, at the time `make site` ran:

```bash
rpm -q bubblewrap
dnf history list bubblewrap
```

`dnf mark` and a manual reinstall are not substitutes: neither records the
playbook as the installer.

The reference host's host variables enable build limits and the Lody storage
migration, and a user-manager restart can interrupt a running build. Pick a
quiet window and avoid running this step while a build is in flight.

## What does not need to change

Nothing else about a managed host changes. The package installs no service, no
configuration file and no `PATH` entry beyond the standard `/usr/bin`. No role
depends on `bwrap`, so no other role's behaviour, ordering or variable contract
changes. The agent instructions gain a `bwrap` entry, which describes the
command rather than requiring an agent to use it.

## Migration checklist

- [ ] Before the first `make site` on a host not yet converged since the issue
      #426 memory ceiling landed, complete that guide's operator preparation.
- [ ] On the reference host, run
      `dnf repoquery --installed --whatrequires bubblewrap` and
      confirm it prints nothing before removing anything.
- [ ] On the reference host, stop sessions using `bwrap`, then remove the
      manually installed
      package during a quiet window.
- [ ] From the control environment, run `make site`. It targets every host in
      `ansible/inventory.ini`.
- [ ] On each managed host, confirm `rpm -q bubblewrap` succeeds and
      `bwrap --version` reports a bubblewrap version.
- [ ] On the reference host, confirm `dnf history list bubblewrap` shows a new
      install
      transaction after transaction 30.

## Common errors and fixes

- **Error:** `package bubblewrap is not installed`
  - **Fix:** The playbook has not run against this host since the change. Run
    `make site`, then confirm with `rpm -q bubblewrap`.
- **Error:** `/usr/bin/bwrap did not report a bubblewrap version`
  - **Fix:** The command exited successfully, but its output did not contain
    `bubblewrap`. Check the reported output and the installed version with
    `rpm -q bubblewrap`, then reinstall only if that output is wrong for the
    installed version.
- **Error:** the bwrap probe task fails before its assertion, for example
  `No such file or directory`, `Permission denied` or a non-zero exit status
  - **Fix:** The command could not start or did not exit cleanly, so the
    assertion was never reached. Confirm the package is installed with
    `rpm -q bubblewrap`, check that `/usr/bin/bwrap` exists and is executable,
    and reinstall `bubblewrap` if the binary is absent or broken.
- **Error:** `No match for argument: bwrap`
  - **Fix:** `bwrap` is the binary, not the package name. Request
    `bubblewrap`.
- **Error:** `bwrap: setting up uid map: Permission denied`
  - **Fix:** This is a kernel policy matter, not provisioning. Bubblewrap needs
    unprivileged user namespaces; check
    `sysctl user.max_user_namespaces` and any restriction that disables them.
