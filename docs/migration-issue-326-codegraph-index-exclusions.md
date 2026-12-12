# Migrating existing hosts to CodeGraph index exclusions

## What changes

The `agent_tools` role now passes one `--exclude <name>` argument per entry of
`agent_tools_codegraph_daemon_exclude_dirs` on the resident engine's
`ExecStart`, after `--serve --socket /run/codegraph/cg-engine.sock`. The
defaults are `target`, `node_modules`, `.git`, `dist`, `build`, `.venv`, `venv`,
`__pycache__`, `.uv-cache`, `.cache`, `.cargo`, `site-packages`, `.hypothesis`,
`.pytest_cache`, `.ruff_cache` and `.mypy_cache`. CodeGraph 0.20.1 skips any
directory with one of those names when it first indexes a worktree.

**The exclusions do not reduce inotify watches.** The engine's file watcher
still adds one watch for every directory of each attached worktree, excluded or
not. Files written under an excluded name after attachment are also still
indexed unless the name is one of the engine's own hard-coded watcher skips.
The watch bound is tracked in site issue 327; ADR-008 holds the measurements.

## Who is affected

- Hosts that manage the resident daemon (`agent_tools_manage_codegraph_daemon`
  true, the default) receive the new arguments and a restart.
- Hosts that release the daemon to another supervisor are unaffected. The role
  neither validates nor renders the list for them; the external unit needs its
  own `--exclude` arguments.

## Operator actions

Apply the updated site playbook with the normal inventory and privilege
configuration:

```bash
make site
```

The changed unit is rewritten, the user manager is reloaded, and an active
daemon is restarted once. Agent sessions connected to the old engine lose their
connection and must reconnect after the five-second restart delay. An unchanged
second run does nothing.

To change the list, override the whole variable in inventory, starting from the
defaults. Ansible replaces lists rather than merging them. Keep `.uv-cache`,
`site-packages` and `.hypothesis` in an override: the engine's built-in list
does not cover them. An empty list renders no `--exclude` argument and leaves
only the built-in exclusions. The role rejects anything but a list of bare
names made of letters, digits, `.`, `_` and `-`, not starting with `-` and not
`.` or `..`, with `[codegraph-daemon-invalid-exclude-dirs]`, before it writes
the unit.

Verify the arguments the running engine received, and the watch count:

```bash
systemctl show codegraph-engine.service -p ExecStart
pid=$(systemctl show -p MainPID --value codegraph-engine.service)
sudo sh -c "grep -h '^inotify wd:' /proc/$pid/fdinfo/* | wc -l"
sysctl fs.inotify.max_user_watches
```

Expect the watch count to stay roughly where it was before the change. Removing
generated trees from worktrees is the only way to lower it while the engine
keeps running; stopping the engine releases all of its watches.
