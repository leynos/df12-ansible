# Migrating to 0.2.0: Claude subagent MCP grants

## What changed

For a Claude subagent with an explicit `tools` list, the deployer adds an
`mcp__<server>__*` grant for each server declared in
`extra_frontmatter.mcpServers`. See
[MCP server tools](users-guide.md#mcp-server-tools) for the full rules.

## Who is affected

Managed Claude subagents that declare both `tools` and `mcpServers` receive the
grants. A narrow entry such as `mcp__context_pack__read` gains a wildcard for
all tools on that server, subject to Claude's permission rules.

## Operator actions

Review the expanded server access before running the normal `agent_tools`
convergence to regenerate the managed subagent files. No manual edits to their
tool lists are needed.
