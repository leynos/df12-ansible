# rust_glancer

The `rust_glancer` role installs the
[Rust Glancer](https://github.com/rust-glancer/rust-glancer) language server
for one managed user and registers it with Claude Code, so a new Claude Code
session answers go-to-definition and find-references for Rust files through
Rust Glancer instead of the rust-analyzer plugin. It is a language server for
Claude Code's own `LSP` tool, not an MCP server.

The role is off until you choose a provider. Adding it to a play, or upgrading
the collection, changes nothing on its own.

## What it changes

With `rust_glancer_provider: rust_glancer` the role:

1. resolves the upstream release for the host's operating system and
   architecture, and its audited SHA-256;
2. adds the `rust-src` component to each toolchain in
   `rust_glancer_rust_toolchains` that lacks it, and to no other;
3. downloads the release tarball, verifies its SHA-256, extracts only the
   `rust-glancer` executable, checks that it reports the pinned version and
   installs it at `~/.local/bin/rust-glancer` (mode `0755`) by renaming a copy
   into place;
4. writes a local Claude Code marketplace holding one plugin: a
   `marketplace.json`, a `plugin.json` and a `.lsp.json` that starts
   `rust-glancer lsp` for `.rs` files;
5. edits `~/.claude/settings.json`, keeping every other key: it registers the
   marketplace under `extraKnownMarketplaces`, sets the Rust Glancer plugin to
   `true` under `enabledPlugins`, and sets the rust-analyzer plugin to `false`
   when the user has it enabled.

The settings change last, so a failure in any earlier step leaves the current
executable and the current settings as they were. A failed checksum, an
unsupported platform, a named toolchain that is not installed, or a missing
`rustup` stops the run before anything on the host changes.

The role never runs `claude`, never restarts a daemon or a Claude Code session,
never installs a Rust toolchain, and never writes Claude Code's own state files
(`~/.claude/plugins/*`). Claude Code reads a directory marketplace in place,
and records its own state from the settings entries the first time it starts,
so the settings are the whole registration. Because the plugin files are read
in place, a changed `.lsp.json` reaches new sessions without a plugin
reinstall, even at an unchanged plugin version. A session that is already
running keeps the server it started: the executable is replaced by rename, so
that server's open file is undisturbed, and the new release is used by the next
session.

## Rolling back

With `rust_glancer_provider: rust_analyzer` the role edits settings only:

- it sets the Rust Glancer plugin to `false` when its entry is enabled;
- it sets the rust-analyzer plugin (`rust_glancer_rust_analyzer_plugin`) to
  `true` when the user's settings already have an entry for it that is disabled.

It does not enable a plugin the user never had: with no entry for the
rust-analyzer plugin, nothing is added, because an entry for a plugin that was
never installed would only dangle. A plugin the user disabled by hand before
the role ever ran looks the same as one the role disabled, so choosing
`rust_analyzer` re-enables it; choose `unmanaged` to stop managing the host
instead. Rollback leaves the executable, the marketplace files and the
marketplace registration in place, so choosing Rust Glancer again is a settings
change, not a download. Neither provider touches the rust-analyzer binary or
any other editor.

The role manages the user scope only. A plugin enabled in a project's
`.claude/settings.json` or in managed settings is outside it.

## Variables

Each variable is documented in `meta/argument_specs.yml`
(`ansible-doc -t role df12.workstation.rust_glancer`).

| Variable                            | Default                                     | Purpose                                                          |
| ----------------------------------- | ------------------------------------------- | ---------------------------------------------------------------- |
| `rust_glancer_provider`             | `unmanaged`                                 | `unmanaged`, `rust_glancer` or `rust_analyzer`.                  |
| `rust_glancer_version`              | `0.5.3`                                     | Upstream release to install.                                     |
| `rust_glancer_sha256`               | empty                                       | Checksum for a release the role does not pin, or for a mirror.   |
| `rust_glancer_download_base_url`    | the upstream GitHub release download URL    | Where `v<version>/rust-glancer-<target>.tar.gz` is fetched from. |
| `rust_glancer_download_timeout`     | `30`                                        | Request timeout, in seconds, for the download.                   |
| `rust_glancer_download_retries`     | `3`                                         | Retries after a failed attempt, a checksum mismatch included.    |
| `rust_glancer_download_delay`       | `5`                                         | Seconds between attempts.                                        |
| `rust_glancer_home`                 | `HOME` from the gathered environment        | The managed user's home directory.                               |
| `rust_glancer_executable`           | `<home>/.local/bin/rust-glancer`            | Where the executable is installed; the plugin names this path.   |
| `rust_glancer_data_dir`             | `<home>/.local/share/rust-glancer`          | The role's own files.                                            |
| `rust_glancer_marketplace_dir`      | `<data dir>/claude-marketplace`             | The local marketplace.                                           |
| `rust_glancer_claude_config_dir`    | `<home>/.claude`                            | Claude Code's user configuration directory.                      |
| `rust_glancer_marketplace_name`     | `df12-local-lsp`                            | Marketplace name; letters, digits, `-` and `_`.                  |
| `rust_glancer_plugin_name`          | `rust-glancer-lsp`                          | Plugin name, with the same character rule.                       |
| `rust_glancer_rust_analyzer_plugin` | `rust-analyzer-lsp@claude-plugins-official` | The plugin kept mutually exclusive with Rust Glancer.            |
| `rust_glancer_rust_toolchains`      | `[]`                                        | Rustup toolchains that get `rust-src`.                           |
| `rust_glancer_rustup`               | `<home>/.cargo/bin/rustup`                  | The `rustup` executable, used only when toolchains are named.    |
| `rust_glancer_rustup_home`          | empty                                       | `RUSTUP_HOME` for toolchains outside the default location.       |

*Table 1: Variables of the `rust_glancer` role.*

The role pins the SHA-256 of release `0.5.3` for Linux on x86-64
(`x86_64-unknown-linux-gnu`) and on aarch64 (`aarch64-unknown-linux-gnu`). Any
other platform fails with the list of supported ones; the role has no unpinned
download. To install a release that is not pinned, audit its tarball and set
`rust_glancer_version` and `rust_glancer_sha256` together. To use a mirror, set
`rust_glancer_download_base_url`; the checksum is verified however the tarball
is fetched.

## Requirements

- Linux on x86-64 or aarch64, with `tar` and `gzip` on the managed host.
- Network access to the download URL, or a mirror.
- For `rust_glancer_rust_toolchains`: `rustup` at `rust_glancer_rustup`, and
  each named toolchain installed. The role adds `rust-src` to a toolchain; it
  does not install one.
- Claude Code with LSP plugin support on the managed user's account. The role
  does not need the `claude` command on its `PATH` and does not run it.
- The executable's glibc requirement is the upstream build's; the staged file is
  run once with `--version` before it replaces anything, so an unusable build
  fails the run with the installed one still in place.

## Example

```yaml
- hosts: rust_developers
  roles:
    - role: df12.workstation.rust_glancer
      vars:
        rust_glancer_provider: rust_glancer
        rust_glancer_rust_toolchains:
          - stable
```

To roll the same hosts back, set `rust_glancer_provider: rust_analyzer` and run
the play again.

## Check mode

Check mode reports the download that would happen and the settings that would
change, and writes nothing. The staging directory the download uses lives under
`rust_glancer_data_dir` and is removed whether the run succeeds or fails.
