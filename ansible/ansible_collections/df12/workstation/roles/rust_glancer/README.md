# rust_glancer

The `rust_glancer` role installs the
[Rust Glancer](https://github.com/rust-glancer/rust-glancer) language server
for one managed user and registers it with Claude Code, so a new Claude Code
session answers go-to-definition and find-references for Rust files through
Rust Glancer instead of the rust-analyzer plugin. Rust Glancer replaces
rust-analyzer: a new session has exactly one Rust language server, and it is
Glancer. It is a language server for Claude Code's own `LSP` tool, not an MCP
server.

The role is off until a provider is chosen. Adding it to a play, or upgrading
the collection, changes nothing on its own.

## What it changes

With `rust_glancer_provider: rust_glancer` the role:

1. resolves the upstream release for the host's operating system and
   architecture, and its audited SHA-256;
2. downloads the release tarball, verifies its SHA-256, extracts only the
   `rust-glancer` executable, checks that it reports the pinned version and
   installs it at `~/.local/bin/rust-glancer` (mode `0755`) by renaming a copy
   into place;
3. adds the `rust-src` component to each toolchain in
   `rust_glancer_rust_toolchains` that lacks it, and to no other;
4. writes a local Claude Code marketplace holding one plugin: a
   `marketplace.json`, a `plugin.json` and a `.lsp.json` that starts
   `rust-glancer lsp` for `.rs` files;
5. edits `~/.claude/settings.json`, keeping every other key: it registers the
   marketplace under `extraKnownMarketplaces`, sets the Rust Glancer plugin to
   `true` under `enabledPlugins`, and sets every other plugin that could serve
   Rust to `false` (see below).

The settings change last. A failure before the executable is installed leaves
the current executable and the current settings as they were: a failed
checksum, an unsupported platform, a named toolchain that is not installed, a
missing `rustup`, or an enabled plugin that cannot be identified stops the run
with the toolchains, the executable and the settings as they were. The
`rust-src` component is added only after the executable is installed, so a
failed checksum adds nothing to any toolchain.

A failure after the executable is installed but before the settings edits
begin, such as a failed `rust-src` addition or a failed marketplace
publication, leaves the new executable in place and the settings as they were.
The role keeps no copy of the previous executable, so it cannot restore it. The
settings are written by separate tasks (the marketplace registration, the Rust
Glancer plugin, then the plugins it displaces), so a failure during them can
leave the earlier edits in place. Running the role again finishes the job.

## Replacing rust-analyzer

Claude Code starts one language server for `.rs` files: the first enabled
plugin that declares it. Two plugins that both declare `.rs` do not share the
work, and the settings editor sorts keys, which would put a plugin named
`rust-analyzer-...` ahead of `rust-glancer-...`. The role therefore switches
off every plugin that could serve Rust, in three ways:

- The identifiers in `rust_glancer_rust_analyzer_plugins` are always written
  `false`, whether the user had them enabled, disabled or not at all. The
  default covers the rust-analyzer plugin under both names Claude Code gives
  its marketplace: `rust-analyzer-lsp@claude-plugins-official` (a marketplace
  the user added) and `rust-analyzer-lsp@anthropic-plugin-directory` (Claude
  Code's built-in directory).
- Any other enabled plugin whose language server declaration maps `.rs` is
  found and switched off. The role reads the declaration where Claude Code
  keeps it: the plugin's installed copy (`plugin.json` or `.lsp.json`, located
  through `plugins/installed_plugins.json`) and the marketplace entry the
  plugin came from (`marketplace.json`, whether a marketplace Claude Code
  cloned or a directory named in the settings).
- An enabled plugin whose declarations the role cannot see in full might serve
  Rust, so the run stops before it changes anything and names it. Install or
  fetch it; or add it to `rust_glancer_rust_analyzer_plugins` if it serves
  Rust; or add it to `rust_glancer_unrelated_plugins` if it is known not to.
  The role cannot see a plugin in full when its marketplace entry is missing (a
  plugin may declare its servers only there, as the official rust-analyzer
  plugin does, so an installed copy that declares none proves nothing), when a
  manifest or language server file is present but cannot be read, or when a
  named language server file is missing. Claude Code's record of an install
  (`entryDeclarations` in `installed_plugins.json`) counts as the entry.

The role records what each entry was before it first switched it off in
`<data dir>/displaced-plugins.json`, so rollback can restore exactly that.

The rust-analyzer executable stays installed: other tools use it, and the role
never touches it.

### Settings the role does not manage

The role edits the user scope only. A repository's `.claude/settings.json` or
`.claude/settings.local.json`, and managed settings, take precedence over the
user's and can switch a plugin back on. This was verified against Claude Code
2.1.351: a project that enables `rust-analyzer-lsp@...` starts rust-analyzer
again in spite of the user's `false`. The role does not edit repositories. To
find such a repository, run the role's helper over the user's settings and the
repository's:

```sh
python3 -I files/rust_lsp_plugins.py --config-dir ~/.claude \
  --settings ~/.claude/settings.json \
  --settings path/to/repo/.claude/settings.json \
  --settings path/to/repo/.claude/settings.local.json
```

The `serving_rust` list in the report is the enabled plugins that serve Rust.
After the role has run, any plugin listed there other than
`rust-glancer-lsp@df12-local-lsp` (or the identifier your marketplace and
plugin names make) is one the repository switched back on. Run it from the
role's directory, or give the script's full path. A missing settings file is
read as empty. A settings file that exists but is not valid JSON, or whose
`enabledPlugins` is not an object, makes the command exit 1 with a message
naming the file and print no report, so a clean report is never the result of
settings that could not be read. A plugin whose manifest cannot be read, whose
marketplace entry cannot be seen, or with a recorded installation whose copy is
missing, is listed under `unidentified`, with the reason in `problems`.
Reinstall or update such a plugin in Claude Code. The record of a project whose
directory has been deleted is disregarded.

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

With `rust_glancer_provider: rust_analyzer` the role restores what the role
changed, and nothing else:

- it sets the Rust Glancer plugin to `false` when its entry is enabled;
- for each plugin the role recorded when it first switched it off, if the entry
  still reads `false`: it sets it back to `true` when the user had it enabled,
  removes the entry when the user never had it, and leaves it `false` when the
  user had disabled it themselves;
- it then forgets the record, so the next switch-on takes a fresh look at what
  the user has.

An entry the user changed since the role ran is not overwritten. A host that
never ran the role has no record, and rollback changes nothing about
rust-analyzer there: it does not enable a plugin the user never had. Rollback
leaves the executable, the marketplace files and the marketplace registration
in place, so choosing Rust Glancer again is a settings change, not a download.

Rollback restores the user's own choices, so a user who had rust-analyzer
disabled, or never had it, is left with no Rust language server. The role then
prints a message that names the entries to enable
(`rust_glancer_rust_analyzer_plugins`) and the settings file to edit. It stays
silent when a rust-analyzer entry was enabled again. Neither provider touches
the rust-analyzer binary or any other editor. Choose `unmanaged` to stop
managing the host instead.

A host where the Rust Glancer trial was set up by hand, with the rust-analyzer
plugin already disabled by hand, is adopted without a change to its settings;
the role records that plugin as the user's own disabled entry, so rollback
leaves it disabled. Enabling that entry, or removing its `false`, returns such
a host to rust-analyzer.

## Variables

Each variable is documented in `meta/argument_specs.yml`
(`ansible-doc -t role df12.workstation.rust_glancer`).

| Variable                             | Default                                           | Purpose                                                          |
| ------------------------------------ | ------------------------------------------------- | ---------------------------------------------------------------- |
| `rust_glancer_provider`              | `unmanaged`                                       | `unmanaged`, `rust_glancer` or `rust_analyzer`.                  |
| `rust_glancer_version`               | `0.5.3`                                           | Upstream release to install.                                     |
| `rust_glancer_sha256`                | empty                                             | Checksum for a release the role does not pin, or for a mirror.   |
| `rust_glancer_download_base_url`     | the upstream GitHub release download URL          | Where `v<version>/rust-glancer-<target>.tar.gz` is fetched from. |
| `rust_glancer_download_timeout`      | `30`                                              | Request timeout, in seconds, for the download.                   |
| `rust_glancer_download_retries`      | `3`                                               | Retries after a failed attempt, a checksum mismatch included.    |
| `rust_glancer_download_delay`        | `5`                                               | Seconds between attempts.                                        |
| `rust_glancer_home`                  | `HOME` from the gathered environment              | The managed user's home directory.                               |
| `rust_glancer_executable`            | `<home>/.local/bin/rust-glancer`                  | Where the executable is installed; the plugin names this path.   |
| `rust_glancer_data_dir`              | `<home>/.local/share/rust-glancer`                | The role's own files.                                            |
| `rust_glancer_marketplace_dir`       | `<data dir>/claude-marketplace`                   | The local marketplace.                                           |
| `rust_glancer_claude_config_dir`     | `<home>/.claude`                                  | Claude Code's user configuration directory.                      |
| `rust_glancer_marketplace_name`      | `df12-local-lsp`                                  | Marketplace name; letters, digits, `-` and `_`.                  |
| `rust_glancer_plugin_name`           | `rust-glancer-lsp`                                | Plugin name, with the same character rule.                       |
| `rust_glancer_rust_analyzer_plugins` | both official `rust-analyzer-lsp@...` identifiers | Plugins always switched off in favour of Rust Glancer.           |
| `rust_glancer_unrelated_plugins`     | `[]`                                              | Enabled plugins asserted not to serve Rust.                      |
| `rust_glancer_rust_toolchains`       | `[]`                                              | Rustup toolchains that get `rust-src`.                           |
| `rust_glancer_rustup`                | `<home>/.cargo/bin/rustup`                        | The `rustup` executable, used only when toolchains are named.    |
| `rust_glancer_rustup_home`           | empty                                             | `RUSTUP_HOME` for toolchains outside the default location.       |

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
