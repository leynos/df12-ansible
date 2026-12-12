# Migrating to 1.2.7: private CodeRabbit CLI credentials under default ACLs

## What changed

The `coderabbit_cli` role previously relied on `umask 077` alone to create
`~/.coderabbit/auth.json` with owner-only permissions. That is not sufficient
on a host whose home directory carries a permissive POSIX default ACL: `chmod`
on `.coderabbit` sets the directory's access ACL but leaves its default ACL in
place, and a default ACL overrides the umask for files created inside it.

The role now probes that inheritance before it authenticates. It creates a
temporary file under `umask 077` and reads the mode it was given, clears the
inherited default entries with `setfacl --remove-default` when the command is
available, and probes again. If the second probe still reports group or other
access, the role stops with a `[coderabbit-cli-auth-acl]` diagnostic instead of
creating a readable credential. The probe file is deleted after each
measurement.

On hosts without a permissive default ACL, or whose probe is already private,
the role behaves as before and reports no change.

## Who is affected

Operators whose managed home directory has a default ACL granting group or
other access. Where the `acl` package (which provides `setfacl`) is installed,
the role clears the inherited entries itself and converge proceeds normally.
Where `setfacl` is missing, the role cannot clear them and stops before it
authenticates, rather than leaving a transiently readable credential; install
the package and rerun.

Hosts with no permissive default ACL are unaffected.

## Apply the migration

Check the managed home directory for a default ACL:

```bash
getfacl -p ~ | grep '^default:'
```

If entries grant group or other access, choose one of these remedies:

- Install the `acl` package, then clear the inherited default ACL on the
  auth directory and rerun the role:

  ```bash
  sudo dnf install -y acl
  setfacl --remove-default ~/.coderabbit
  ```

- Remove the permissive default ACL from the home directory instead:

  ```bash
  setfacl --remove-default ~
  ```

Then rerun the site playbook and confirm the result:

```bash
make site
getfacl -p ~/.coderabbit
stat -c '%a %n' ~/.coderabbit/auth.json
```

`auth.json` must report mode `600`, and a file created in the directory under
`umask 077` must also be owner-only. Default ACL entries that grant nothing to
group or other may remain; the guarantee is the creation mode, not the absence
of every default entry. The role's own probe makes the same check before it
runs the CLI, so a successful converge is the primary evidence.
