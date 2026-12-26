# Migrating to 0.2.0: shared path modes

## What changed

More than one role creates some of the same files and directories, and two of
them used different modes, so every run changed those paths twice. Both now use
the private mode, `0700`:

- the skills directory of every enabled agent in `agent_tools_agents`, which
  `agent_tools` made `0755` and the goose role makes `0700`; and
- `~/.local/bin/notdeadyet`, which `sccache_user` made `0755` and `agent_tools`
  makes `0700`.

`sccache_user` also has its own setting, `sccache_user_agent_helper_checkout`,
for the `agent-helper-scripts` checkout that it copies `notdeadyet` from. The
default is `~/git/agent-helper-scripts`, as before.

## Who is affected

A host provisioned by an earlier release is tightened once, on the next run of
`agent_tools` or `sccache_user`, which reports a change.

Other users, including members of the owner's group, can no longer list or read
those skills directories, or read or run `~/.local/bin/notdeadyet`. Anything
that did so as a different account now needs another way in. The roles provide
none.

A site that moved the `agent_tools` checkout must set both variables to the new
directory:

```yaml
agent_tools_repos:
  agent_helper: /srv/agent-helper-scripts
sccache_user_agent_helper_checkout: /srv/agent-helper-scripts
```

Otherwise the two roles replace each other's copy of `notdeadyet` on every run,
or `sccache_user` fails when nothing is at the default path.

## Operator actions

1. If the site sets `agent_tools_repos.agent_helper`, or
   `agent_tools_git_root`, set `sccache_user_agent_helper_checkout` to match.
2. Run the roles.
3. Check the result:

   ```bash
   stat -c '%a %n' ~/.agents/skills ~/.local/bin/notdeadyet
   ```

   The output is `700` for both.

## Further reading

- [Users' guide](users-guide.md#shared-path-modes), section "Shared path
  modes".
