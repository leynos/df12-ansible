# Migrating to 0.2.0: private Codex configuration

## What changed

`~/.codex/config.toml` can hold MCP server definitions and the environment
policy that Codex passes to tool shells. The `agent_tools` and `sccache_user`
roles wrote it with mode `0644`, which any local user could read. They now
leave the file `0600` and the `~/.codex` directory `0700`.

The change applies on every run, not only when the file is created: a file or
directory that an earlier release left at `0644` or `0755` is tightened.
`agent_tools` does this even when none of its settings would change the file.
A host with no `~/.codex/config.toml` gets none from this change.

## Who is affected

Hosts provisioned by an earlier release have a world-readable file. The next
run of `agent_tools` or `sccache_user` fixes it, and reports a change once.

Anything that reads `~/.codex/config.toml` as a different user, or through
group access, now needs another way in. The roles provide none.

## Operator actions

1. Run the roles.
2. Check the result:

   ```bash
   stat -c '%a %n' ~/.codex ~/.codex/config.toml
   ```

   The output is `700` for the directory and `600` for the file.

Other files in `~/.codex`, such as `AGENTS.md` and the `agents` directory, keep
their modes. The directory's `0700` mode already keeps other users out of them.

## Further reading

- [Users' guide](users-guide.md#agent-configuration), section "Agent
  Configuration".
