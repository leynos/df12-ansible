# Migrating to 0.2.0: Bun's global command directory

## What changed

The `df12.workstation.node_packages` role now has Bun publish the commands of
the packages it installs in `~/.bun/bin`, whatever `BUN_INSTALL_BIN` says in
the environment of the Ansible run. It links `~/.local/bin/tsc` to
`~/.bun/bin/tsgo`. Earlier releases linked `tsc` to `~/.local/bin/tsgo`, which
nothing created.

## Migration steps

The role does not reinstall a package that is already at the wanted version. On
a host where an earlier installation published commands elsewhere, those
commands stay there and `tsc` would point at nothing. Publish every global
package's commands once, as the owner, before the next run. These are the
packages the role always installs, with the versions it pins by default:

```bash
BUN_INSTALL_BIN="$HOME/.bun/bin" ~/.bun/bin/bun install -g \
  @biomejs/biome markdownlint-cli2 @asyncapi/cli @redocly/cli \
  @mermaid-js/mermaid-cli @anthropic-ai/claude-code @openai/codex \
  firecrawl-mcp agent-browser@0.34.0 @earendil-works/pi-coding-agent \
  @astudioplus/codegraph-mcp@0.21.0 @ataraxy-labs/sem pnpm \
  typescript-language-server @typescript/native-preview
```

Adjust the command to the host's configuration before running it:

- Where `node_packages_agent_browser_version` is set, give `agent-browser` that
  version instead.
- Add each package that an enabled option installs: `droid`, `puppeteer`,
  `@zed-industries/codex-acp-linux-x64` or `lody`.
- Add each enabled entry of `node_packages_extra_bun_packages`: its `spec` when
  it sets one, `name@version` when it sets `version`, and otherwise its `name`.
  A bare name would install another version, or another package, until the next
  run.

Bun blocks post-install scripts of packages that it does not trust. The role
trusts only those that set `trust_postinstall: true`: `@asyncapi/cli`,
`@anthropic-ai/claude-code`, `@astudioplus/codegraph-mcp` and
`@ataraxy-labs/sem`, the optional `droid`, `puppeteer` and
`@zed-industries/codex-acp-linux-x64`, and any extra entry with that setting.
Where Bun reports a blocked script for one of these, run
`~/.bun/bin/bun pm -g trust <package>` for that package. Leave every other
blocked script blocked.

The [users' guide](users-guide.md#typescript-compiler) describes the resulting
layout.
