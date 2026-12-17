# Migrating to 0.2.0: Codex tool-shell environment from `sccache_user`

## What changed

Codex does not pass its top-level `[env]` table to the tool shells it starts,
and it warns about the table in every session. The `sccache_user` role used to
write `RUSTC_WRAPPER`, `RUSTC_HEARTBEAT_SECS`, `SCCACHE_DIR` and
`SCCACHE_CACHE_SIZE` there, so none of them reached a tool shell.

The role now writes those values under `shell_environment_policy.set` in
`~/.codex/config.toml`, the table Codex passes to tool shells, and removes the
top-level `[env]` table. Each value is written as text, because Codex refuses
to start when a tool-shell variable is a number, so `RUSTC_HEARTBEAT_SECS` is
written as `"45"`, not `45`.

## Who is affected

Every host that runs the `sccache_user` role and has a `~/.codex/config.toml`.
The next run removes the whole `[env]` table, including entries added by hand
and entries other tools wrote. The role also writes its four values under
`shell_environment_policy.set`, replacing any value already there under those
names. Other keys in the file are kept.

## Operator actions

1. Before the next run, print everything the `env` mapping holds. The command
   parses the file, so it also finds an inline table (`env = { ... }`), dotted
   keys (`env.NAME = 1`) and a table of any length. It prints `{}` for each
   part when there is no `env` table.

   Releases before this one wrote the sccache values as a block between
   `# BEGIN ANSIBLE MANAGED BLOCK - sccache env` and the matching `# END`
   comment. A file that also holds an `[env]` table of its own is invalid TOML
   with that block in it, and the role removes the block before it reads the
   file. The command does the same, then prints both parts, so values from
   either place can be kept:

   ```bash
   python3 - ~/.codex/config.toml <<'PY'
   import json, pathlib, re, sys, tomllib

   text = pathlib.Path(sys.argv[1]).read_text()
   block = re.compile(
       r"\n?# BEGIN ANSIBLE MANAGED BLOCK - sccache env\n(.*?)"
       r"# END ANSIBLE MANAGED BLOCK - sccache env\n?",
       re.DOTALL,
   )
   managed = {}
   for part in block.findall(text):
       managed.update(tomllib.loads(part).get("env", {}))
   own = tomllib.loads(block.sub("\n", text)).get("env", {})
   print(json.dumps({"managed_block": managed, "env": own}, indent=2))
   PY
   ```

2. Set the role's own four variables through the role, not by hand. A value
   moved by hand to `shell_environment_policy.set` under one of those names is
   overwritten on the next run. Each entry of `sccache_user_env_vars` has a
   `key` and a `value`; to change one, set the whole list in the inventory,
   keeping the entries that are still wanted. `RUSTC_WRAPPER` is left alone when
   `sccache_user_manages_rustc_wrapper` is false, as described below.

3. Move each other value that is still wanted to
   `shell_environment_policy.set`, as text:

   Before:

   ```toml
   [env]
   MOLD_JOBS = 1
   ```

   After:

   ```toml
   [shell_environment_policy.set]
   MOLD_JOBS = "1"
   ```

4. Provision as usual. A value in `shell_environment_policy.set` that the role
   does not manage stays as it is.

A host whose `RUSTC_WRAPPER` is written by another role (the site sets
`sccache_user_manages_rustc_wrapper` to false while build limits are enabled)
keeps that other role's value; `sccache_user` still removes the old table.

## Further reading

- [Users' guide](users-guide.md), section "Sccache Environment".
- [Developers' guide](developers-guide.md), section "Site roles and ownership of
  keys".
- [Codex compile-admission migration note](migration-issue-332-codex-shell-environment-policy.md),
  which covers the same table for the `build_limits_user` role.
