# Migrating to 0.2.0: Agent browser tooling

## What changed

The `node_packages` role now installs `agent-browser` through Bun at the pinned
`0.34.0` version. During the transition, the role removes the previously
role-owned Cargo installation so the managed shell resolves the Bun command. It
also installs the browser assets required by that command and can repair them
when the package is already present but the assets need to be restored.

The `agent_tools` role deploys the `agent-browser` skill from the matching
upstream `v0.34.0` tag to every supported agent. The package and skill share a
version so the installed instructions describe the command that is available on
the host.

Installed agents use `agent-browser` and `css-view` to validate local web
applications: the former supplies rendered interaction and functional checks,
and the latter supplies computed-style inspection. Remote browsing, search, and
documentation lookup use the `firecrawl-mcp` skill.

The Playwright wrapper remains installed for independently managed client
configuration. Playwright is not added to the managed agent MCP inventories.
The role also leaves Codex's
`features.multi_agent_v2.hide_spawn_agent_metadata` setting unmanaged, so Codex
defaults and user preferences survive a playbook refresh.

## Who is affected

- Hosts with the role-owned Cargo `agent-browser` executable receive the Bun
  implementation on their next convergence.
- Hosts that use the installed agent skills receive the version-matched
  `agent-browser` instructions and the local-versus-remote browsing boundary.
- Operators who manage Playwright MCP entries or Codex metadata visibility
  independently retain ownership of those settings.

## Operator actions

### Apply the migration

Run the normal site convergence, or the narrower play that applies the
`node_packages` and `agent_tools` roles. No manual package removal is required
for the role-owned Cargo installation.

### Verify the managed tools

Confirm that the managed command reports the pinned version:

```bash
~/.bun/bin/agent-browser --version
```

Run a representative local web-application check with `agent-browser` and
`css-view`. Confirm that each configured agent has the `agent-browser/SKILL.md`
file in its skill directory and that the browser assets are available to the
command.

### Verify preserved ownership

Confirm that the Playwright wrapper remains available at the configured path
(by default `~/.local/bin/playwright-mcp-podman`) for clients that manage their
own MCP entries. Inspect `~/.codex/config.toml` and confirm that the role has
not changed the Codex spawn-agent metadata visibility setting.

## Further reading

- [Users' guide](users-guide.md), sections "agent-browser", "css-view", and
  "Optional Playwright MCP wrapper".
- [Developers' guide](developers-guide.md), sections "Codex Subagents" and
  "Optional Playwright MCP wrapper".
