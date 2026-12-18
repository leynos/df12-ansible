# Migrating to 0.2.0: The Rust Glancer role

## What changed

The `df12.workstation` collection gains the `rust_glancer` role. It installs
the Rust Glancer language server from a pinned upstream release and registers
it with Claude Code as a plugin in a local marketplace, so that new sessions
answer go-to-definition and find-references for Rust through Rust Glancer
rather than rust-analyzer.

The role is opt-in. Its one variable, `rust_glancer_provider`, defaults to
`unmanaged`, which changes nothing, so adding the role to a play or upgrading
the collection changes no host.

## Who is affected

- Operators who set `rust_glancer_provider` to `rust_glancer` on a host. The
  role installs `~/.local/bin/rust-glancer`, writes a marketplace under
  `~/.local/share/rust-glancer`, and edits `~/.claude/settings.json`, keeping
  every other key. It sets every other plugin that serves Rust to `false`, and
  records what each entry was.
- Hosts with a hand-made trial layout at the same paths. The role adopts it:
  an executable already at the pinned version is kept, and no duplicate entry
  is added.
- Everyone else is unaffected.

## Operator actions

### Adopt the role

Add the role to the play and choose the provider. Name the toolchains that
should get the `rust-src` component:

```yaml
- hosts: rust_developers
  roles:
    - role: df12.workstation.rust_glancer
      vars:
        rust_glancer_provider: rust_glancer
        rust_glancer_rust_toolchains:
          - stable
```

If the run stops because an enabled plugin cannot be identified, install or
fetch that plugin so Claude Code has its files on disk, add it to
`rust_glancer_rust_analyzer_plugins` if it serves Rust, or add it to
`rust_glancer_unrelated_plugins` if it does not. Nothing has changed at that
point.

A release the collection does not pin needs `rust_glancer_sha256` from an audit
of that release. Pinned releases cover Linux on x86-64 and aarch64.

### Roll back

Set `rust_glancer_provider` to `rust_analyzer` and run the play again. The role
sets the Rust Glancer plugin to `false` and restores each recorded plugin that
still reads `false`, as the user had it. It leaves the executable and the
marketplace files in place, so choosing Rust Glancer again is a settings
change. When no rust-analyzer plugin ends up enabled, the run says which
entries to enable.

Setting `rust_glancer_provider` back to `unmanaged` stops the role managing the
host and changes nothing.

### Verify

In a new Claude Code session in a Rust project, confirm that the `LSP` tool
answers a go-to-definition request, and that
`python3 -I rust_lsp_plugins.py --config-dir ~/.claude` lists no plugin other
than `rust-glancer-lsp@df12-local-lsp` under `serving_rust`.

## Further reading

- [Users' guide](users-guide.md), section "Rust Glancer for Claude Code".
- [Developers' guide](developers-guide.md), section "Rust Glancer role".
