# df12.agent_configs

An Ansible collection for managing filesystem-backed configuration used by
Claude Code, Codex CLI, CodeRabbit CLI, Cursor CLI, DeepSeek-TUI, Factory Droid
and goose.

The collection has these module entry points:

| Module                        | Purpose                                                  |
| ----------------------------- | -------------------------------------------------------- |
| `bun_global`                  | Manage Bun global packages.                              |
| `cargo_binstall`              | Install Cargo packages with `cargo-binstall`.            |
| `claude_code_command`         | Manage Claude Code slash commands.                       |
| `claude_code_hook`            | Manage Claude Code command hooks.                        |
| `claude_code_mcp`             | Manage Claude Code MCP server definitions.               |
| `claude_code_skill`           | Manage individual Claude Code skills from content.       |
| `claude_code_skill_repos`     | Install Claude Code skill packs from Git repositories.   |
| `claude_code_subagent`        | Manage Claude Code custom subagents.                     |
| `coderabbit_cli`              | Install the CodeRabbit CLI.                              |
| `codex_cli_env`               | Manage the environment of Codex tool shells.             |
| `codex_cli_hook`              | Manage Codex CLI command hooks.                          |
| `codex_cli_mcp`               | Manage Codex CLI MCP server definitions.                 |
| `codex_cli_skill`             | Manage individual Codex CLI skills from content.         |
| `codex_cli_skill_repos`       | Install Codex CLI skill packs from Git repositories.     |
| `codex_cli_subagent`          | Manage Codex CLI custom subagents.                       |
| `cursor_cli_mcp`              | Manage Cursor CLI MCP server definitions.                |
| `cursor_cli_skill`            | Manage individual Cursor CLI skills from content.        |
| `cursor_cli_skill_repos`      | Install Cursor CLI skill packs from Git repositories.    |
| `deepseek_tui_hook`           | Manage DeepSeek-TUI lifecycle hooks.                     |
| `deepseek_tui_mcp`            | Manage DeepSeek-TUI MCP server definitions.              |
| `deepseek_tui_skill`          | Manage individual DeepSeek-TUI skills from content.      |
| `deepseek_tui_skill_repos`    | Install DeepSeek-TUI skill packs from Git repositories.  |
| `factory_droid_droid`         | Manage Factory Droid custom droids.                      |
| `factory_droid_hook`          | Manage Factory Droid command hooks.                      |
| `factory_droid_mcp`           | Manage Factory Droid MCP server definitions.             |
| `factory_droid_model`         | Manage Factory Droid custom models.                      |
| `factory_droid_skill`         | Manage individual Factory Droid skills from content.     |
| `factory_droid_skill_repos`   | Install Factory Droid skill packs from Git repositories. |
| `git_attribute_info`          | Report Git attributes for many paths in one call.        |
| `goose_custom_provider`       | Manage goose custom provider definitions.                |
| `goose_extension`             | Manage goose extension (MCP server) definitions.         |
| `goose_hints`                 | Manage goose hints files.                                |
| `goose_plugin`                | Manage goose Open-Plugins plugin directories.            |
| `goose_recipe`                | Manage goose recipe files.                               |
| `goose_secret`                | Manage goose secrets in `secrets.yaml`.                  |
| `goose_skill`                 | Manage individual goose skills from content.             |
| `goose_skill_repos`           | Install goose skill packs from Git repositories.         |
| `json_file`                   | Manage a value inside a JSON object file.                |
| `log_operation`               | Emit structured agent-configuration operation logs.      |
| `mcp_cli_registry`            | Merge managed MCP server entries into a registry.        |
| `molecule_rocky_repo_rewrite` | Rewrite Rocky repository files in a Molecule container.  |
| `path_stat_info`              | Observe many paths with stat field names, read-only.     |
| `retired_skill_packs`         | Remove unchanged copies of retired skill packs.          |
| `skill_layout_info`           | Observe skill directories and markers without changes.   |
| `toml_file`                   | Manage nested values in TOML configuration files.        |
| `uv_tool`                     | Manage Python command-line tools installed with uv.      |
| `weave_attributes_cleanup`    | Remove obsolete Weave lines from global Git attributes.  |

The `coderabbit_cli` module installs the CodeRabbit CLI from its release
archive. It resolves `home_dir` and `install_dir` shorthand, supports an exact
`version` or current-release resolution, and accepts typed retry and timeout
values for downloads. It publishes the `coderabbit` executable and `cr` alias
atomically and supports check mode.

## Design notes

These modules edit the underlying JSON, TOML, and Markdown files directly
rather than shelling out to the agent CLIs. That keeps them idempotent and easy
to use in check mode.

Hook modules require an `agent_executable` parameter, matching the assumption
you asked for. The current implementation records and optionally validates that
path, but it does not invoke the CLI.

Codex modules read and rewrite TOML on Rocky 10+ hosts with Python 3.12+. The
generic `toml_file` module also requires `tomlkit` so it can update TOML values
without raw text blocks.

`claude_code_mcp` currently manages user and project scopes. It does not
attempt to manipulate Claude's local per-project MCP storage inside
`~/.claude.json`.

DeepSeek-TUI modules are based on upstream release `v0.8.24`. They manage the
file-backed surfaces that release exposes: `~/.deepseek/mcp.json`,
`~/.deepseek/config.toml`, and DeepSeek-compatible skill directories. Runtime
slash commands and subagent orchestration are not represented as modules
because that release does not expose a static command-file or subagent registry
format.

## Repository skill modules

The `*_skill_repos` modules install complete skill packs from Git repositories
for Codex CLI, Claude Code, Cursor CLI, goose, Factory Droid and DeepSeek-TUI.
Each adapter uses the agent's native skill directory by default and delegates
cache, discovery and publication to shared collection module utilities. Git
must be installed on the managed host.

The required `repositories` option accepts URL strings or mappings with `url`,
`version` (default `HEAD`), `include` (optional pack-name list) and `refresh`
(`always` or `missing`). Other options include `state`, `scope`, `project_dir`,
explicit destination `path`, `cache_dir`, `cache_max_age`, `owner` and
`coordinated_owners`, and `conflict`. `cache_max_age` is measured in seconds
and defaults to zero. Explicit `path` takes precedence over scope-derived paths.
`conflict: fail` rejects an unmanaged pack at the destination;
`conflict: adopt` makes it manifest-owned. `coordinated_owners` explicitly
advances co-owners that have the same verified repository selection when a
release changes; other owners retain conflict protection.

The default bare-repository cache is
`~/.cache/agent-skills-git/<basename>-<hash12>`. The basename is sanitized and
the SHA-256 suffix comes from the normalized URL, so repositories sharing a
basename do not share a cache. URL normalization removes user information,
trailing `/` and `.git`, and lowercases the scheme and host. Source trees must
have exactly one root-level `skills/` or `skill/` directory; an immediate child
with `SKILL.md` is installed as a complete pack, including supporting files. The
`.agent-skills-git.json` manifest records source commits, file blobs and
modes, and the set of module owners. Changed packs are replaced in full, so
stale files are pruned. Unrelated skill directories are preserved.
Authenticated transport URLs are used only in memory; cache origins, manifests,
errors and results contain the normalized credential-free identity. Check mode
does not write cache or destination files; uncached remote refs report the
advertised commit with pack discovery pending.

Remote cache fetches and check-mode lookups use
`skill_repo_transport.py::prepare_transport`. For HTTP(S), it removes URL user
information from command arguments while retaining the permitted host, port and
path, including a `.git` suffix. Credentials are supplied through URL-scoped
child-process Git configuration, not through command arguments or on-disk Git
configuration. Username-only URLs continue to use Git's credential-helper
lookup. Existing URL-matched non-Authorization HTTP headers are retained when
Basic authentication replaces an Authorization header. HTTP transfers abort
after 60 seconds below 1,000 bytes per second. SSH accepts only literal OpenSSH
argument lists, including quoted paths and ProxyCommand options, and rejects
shell operators, expansions and wrapper commands. It adds non-interactive batch
mode and a 30-second connection timeout; that timeout does not bound the full
transfer. Transport credentials are visible to processes running as the managed
user.

For example, this installs only the `agent-browser` pack from a pinned release:

```yaml
- name: Install the agent-browser skill pack for Codex
  df12.agent_configs.codex_cli_skill_repos:
    repositories:
      - url: https://github.com/vercel-labs/agent-browser.git
        version: v0.34.0
        include:
          - agent-browser
        refresh: missing
    cache_max_age: 300
    conflict: adopt
```

`skill_layout_info` is the read-only observation API used by role verifiers. It
accepts `groups`, a list of mappings with a stable `id`, a `root` and a list of
`skills`, and observes every skill directory and its `SKILL.md` marker with
`lstat` semantics. Each returned target carries the requested group and skill,
the expanded root, and `directory` and `marker` observations with `state`,
`type`, `islnk`, `link_target` and, on failure, an `errno` and `message`. The
result also carries a per-state `summary` and a `complete` flag that is false
only when an observation failed. The module never follows a skill-directory or
marker symlink, never reads file contents, and always reports `changed: false`,
including in check mode. The marker probe is anchored to an
`O_PATH|O_DIRECTORY|O_NOFOLLOW` descriptor for the directory it just observed,
so a directory replaced by a symlink between the two probes is reported as an
observation error rather than resolving another tree's marker, while a
directory that grants search but not read still has its marker classified.
Roots expand `~` but retain `..`; duplicate group ids and duplicate skill names
are rejected. Reuse it when a play must confirm an expected skill layout
without repeating per-target `stat` calls; use the `*_skill_repos` modules to
change that layout.

The `retired_skill_packs` module covers packs installed before the manifest
existed. It removes a listed directory only when its Git tree ID is listed and
the manifest does not track it, and reports the other untracked skills without
removing them.

The existing `*_skill` modules remain the content-based APIs for managing one
skill from supplied content. Their interfaces are unchanged. A later
repository-module convergence restores edits to repository-managed packs and
reinstalls packs removed through an individual absent-state operation. Use
distinct skill names when both APIs are used.

## Example

```yaml
---
- hosts: localhost
  connection: local
  gather_facts: false

  collections:
    - df12.agent_configs

  tasks:
    - name: Configure a Claude project MCP server
      claude_code_mcp:
        name: repo-tools
        scope: project
        project_dir: /srv/my-repo
        transport: stdio
        command: /usr/local/bin/repo-tools-mcp
        args:
          - --stdio

    - name: Add a Codex project hook
      codex_cli_hook:
        agent_executable: /home/alice/.local/bin/codex
        scope: project
        project_dir: /srv/my-repo
        event: PostToolUse
        matcher: Bash
        command: /srv/my-repo/.codex/hooks/post-bash.sh
        status_message: Running repository checks

    - name: Create a Factory Droid reviewer droid
      factory_droid_droid:
        name: Reviewer
        scope: project
        project_dir: /srv/my-repo
        description: Review changes and call out correctness risks.
        model: inherit
        reasoning_effort: high
        tools:
          - Read
          - Edit
          - Execute
        body: |
          Review the supplied changes and highlight concrete defects.

    - name: Configure a Factory Droid custom model
      factory_droid_model:
        model: deepseek-v4-pro
        display_name: DeepSeek V4 Pro
        provider: anthropic
        base_url: https://api.deepseek.com/anthropic
        api_key: "{{ deepseek_api_key }}"
      no_log: true

    - name: Configure a DeepSeek-TUI MCP server
      deepseek_tui_mcp:
        name: repo-tools
        transport: stdio
        command: /usr/local/bin/repo-tools-mcp
        args:
          - --stdio
```
