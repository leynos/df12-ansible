# df12.workstation

An Ansible collection of roles that provision a Rocky Linux development
workstation. The roles install system packages, language toolchains and
command-line tools, and they configure the agent tooling that runs on them.

## Roles

| Role               | Purpose                                                                                             |
| ------------------ | --------------------------------------------------------------------------------------------------- |
| `agent_tools`      | CodeGraph launcher, daemon and engine, Lody storage, the subagent manifest and the skill catalogue. |
| `bash_completion`  | Install a pinned bash-completion RPM.                                                               |
| `coderabbit_cli`   | Install and authenticate the CodeRabbit CLI.                                                        |
| `cursor_cli`       | Install the Cursor CLI.                                                                             |
| `dafny`            | Install a pinned Dafny release.                                                                     |
| `git`              | Apply global Git settings from a defaulted list.                                                    |
| `go_packages`      | Install Go packages from a list.                                                                    |
| `infra_tools`      | Install pinned TFLint and Conftest releases.                                                        |
| `lody_diagnostics` | Install the Lody session diagnostic commands into `~/.local/bin`.                                   |
| `mcp_cli`          | Manage the MCP CLI's server registry.                                                               |
| `node_packages`    | Install Bun and its global packages.                                                                |
| `packages`         | Install the system package profile.                                                                 |
| `paths`            | Manage login-shell `PATH` entries.                                                                  |
| `rust_cleanup`     | Install and schedule the `rust_cleanup` tool.                                                       |
| `rust_glancer`     | Make Rust Glancer, or rust-analyzer, Claude Code's Rust language server.                            |
| `rust_crates`      | Install Cargo crates with `cargo-binstall`.                                                         |
| `rustup`           | Bootstrap the Rust toolchain.                                                                       |
| `sccache_user`     | Configure `sccache` for a user.                                                                     |
| `shellcheck`       | Install a pinned ShellCheck release.                                                                |
| `system`           | Apply host-wide kernel, journal, hostname and package repairs.                                      |
| `user`             | Create and configure the owner account.                                                             |
| `user_linger`      | Enable systemd lingering for a user.                                                                |
| `uv_tools`         | Install uv-managed tools.                                                                           |
| `vk_watch`         | Let `vk watch` sign in as a GitHub App.                                                             |
| `weave`            | Enrol Weave's merge driver user-wide.                                                               |

*Table 1: Roles in `df12.workstation`.*

Each role declares its variables in `meta/argument_specs.yml`;
`ansible-doc -t role df12.workstation.<role>` prints them.

## Requirements

- Ansible core 2.18 or later on the controller.
- Rocky Linux 10 on the managed host; each role's `meta/argument_specs.yml`
  documents its variables.

## Dependencies and layout

The collection depends on `df12.agent_configs` and `df12.packaging`, whose
modules the roles call by fully qualified name. Roles address each other by
`df12.workstation.<role>`, and a playbook that uses them does the same.

## Installation

The collection is consumed from Git. No Galaxy release is planned.

## Licence

ISC. See `LICENSE`.
