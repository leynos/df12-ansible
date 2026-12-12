# df12.packaging

An Ansible collection of package-manager modules for development hosts. It
installs and converges tools with uv, `cargo-binstall` and Bun, and it owns the
shared helpers that `df12.agent_configs` re-exports for its established import
paths.

| Module                 | Purpose                                                    |
| ---------------------- | ---------------------------------------------------------- |
| `bun_global`           | Manage Bun global packages.                                |
| `cargo_binstall`       | Install Cargo packages with `cargo-binstall` or Cargo Git. |
| `uv_tool`              | Manage uv-installed tools.                                 |
| `uv_tool_links`        | Link uv tool files into a user directory.                  |
| `uv_tool_receipt_info` | Read uv tool receipts.                                     |

*Table 1: Modules in `df12.packaging`.*

Every module supports check mode and reports a change only when the installed
state differs from the requested state. Each module's `DOCUMENTATION` block
carries its options and examples; read it with
`ansible-doc df12.packaging.<module>`.

## Requirements

- Ansible core 2.14 or later on the controller.
- A Python interpreter on the managed host that Ansible supports.
- The package manager a module drives (`uv`, `cargo-binstall` or `bun`) is
  installed on the managed host before the module runs; the collection does not
  install it.

## Dependencies and layout

The collection depends on no other collection. `df12.agent_configs` depends on
this one, so the dependency never runs the other way: package-manager
primitives must not import agent configuration code. Shared module utilities
live in `plugins/module_utils/` and are tested under `tests/unit/`.

## Installation

The collection is consumed from Git. No Galaxy release is planned.

## Licence

ISC. See `LICENSE`.
