# Migrating to 0.2.0: memory-lean rust-analyzer configuration

## What changed

The `agent_tools` role gains `agent_tools_configure_rust_analyzer`. It manages
a few memory settings in the owner's user-level `rust-analyzer.toml`.

## Who is affected

No host changes by default: the switch defaults to `false`. It is useful where
editors or agents start rust-analyzer; a host that uses Rust Glancer instead
does not need it.

## Operator actions

To turn it on:

1. Set `agent_tools_configure_rust_analyzer: true`.
2. Preview with `--check --diff`, then run the role. An existing file that
   already holds the same values is left unchanged.
3. Restart the language server in editors that are already running. New
   instances read the file when they start.

Setting the switch back to `false` stops the role from managing the keys but
does not remove them.

## Further reading

- [Users' guide](users-guide.md#memory-lean-rust-analyzer), section
  "Memory-lean rust-analyzer".
