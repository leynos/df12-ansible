# Migrating to 0.2.0: Claude Code prompt denial

## What changed

The `agent_tools` role gains `agent_tools_claude_deny_instead_of_prompting`. It
writes `permissions.denyInsteadOfPrompting` into the owner's Claude Code
`settings.json`, so that a call that would wait on a permission prompt is
denied.

## Who is affected

No host changes by default: the setting defaults to `false`, which leaves the
file as it is.

## Operator actions

To turn it on:

1. Check that the owner's Claude Code is 2.1.319 or later.
2. Set `agent_tools_claude_deny_instead_of_prompting: true`.
3. Preview with `--check --diff`, then run the role.
4. Answer the workspace trust and project MCP server approvals once before
   leaving a session unattended.

The setting is user-scoped, so it changes interactive sessions too. Setting the
variable back to `false` stops the role from writing the key but does not
remove it.

## Further reading

- [Users' guide](users-guide.md#unattended-claude-code-sessions), section
  "Unattended Claude Code sessions".
