# Migrating to 0.2.0: the outcome archive without `PrivateTmp`

## What changed

`buildlimits-outcome-archive.service` no longer sets `PrivateTmp=yes`. In a
user manager that option runs the service in a private user namespace, where
the archiver refuses its own state directory and reports `reason: unreadable`.

A run with `admission_activate: false` now reloads the user manager when it
holds an older archive unit than the disk, so that an enabled timer stops
firing the old definition. It fails if a manager that is present cannot answer.
Check mode does not ask.

## Migration steps

1. Look for a drop-in on the host that sets a sandboxing option:

   ```bash
   systemctl --user cat buildlimits-outcome-archive.service
   ```

2. Remove any such drop-in that needs a namespace, and reload the manager.
   `RestrictNamespaces=` needs none and can stay:

   ```bash
   systemctl --user daemon-reload
   ```

3. Run the playbook. This change reloads the user manager and restarts nothing,
   and the next timer firing uses the new unit. The role can still restart the
   supervisor in the same run when other changes to its service are pending.

4. Confirm that a run reports `status: ok`, either after the next firing or at
   once:

   ```bash
   systemctl --user start --wait buildlimits-outcome-archive.service
   journalctl --user -u buildlimits-outcome-archive.service -n 20
   ```

The users' guide describes the archive under
[Retention and archiving](users-guide.md#retention-and-archiving).
