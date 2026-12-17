# Migrating to 0.2.0: Codex project instruction limit

## What changed

The `agent_tools` role gains `agent_tools_codex_project_doc_max_bytes`. It sets
how many bytes of a project's `AGENTS.md` files Codex reads, through the
top-level integer `project_doc_max_bytes` in `~/.codex/config.toml`.

Codex reads 32768 bytes by default. It cuts off longer instructions and reports
that it loaded only part of them.

## Who is affected

No host changes by default. The setting defaults to `0`, and zero or a negative
number leaves `project_doc_max_bytes` as it is, whether or not the file already
has it.

## Operator actions

To raise the limit:

1. Set `agent_tools_codex_project_doc_max_bytes` to a larger number, for example
   `65536`.
2. Run the role.
3. Start a new Codex session in a project whose instructions were cut off, and
   confirm that the message no longer appears.

Setting the variable back to `0` stops the role from managing the limit, but
keeps the last value it wrote. To return to Codex's own default, also remove
`project_doc_max_bytes` from `~/.codex/config.toml`.

## Further reading

- [Users' guide](users-guide.md#agent-configuration), section "Agent
  Configuration".
