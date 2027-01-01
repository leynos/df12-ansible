# Migrating to 0.2.0: Agent tools and Python tools

## What changed

The `agent_tools` role now passes repository URL lists to per-agent collection
modules. Each module shares bare Git caches under
`~/.cache/agent-skills-git/<repo-slug>`, discovers complete packs under exactly
one root-level `skills/` or `skill/` directory, and publishes their full
contents into that agent's native skill directory. The destination manifest
tracks pack provenance and owners. Following issue #212, updates replace stale
files in managed packs while unrelated operator-owned skills remain untouched.

The role no longer clones skill repositories under `~/git` for discovery or
publication. Those older skill checkouts remain on disk but are no longer
updated. `agent-helper-scripts` remains the active helper checkout for
executables and the subagent manifest; `agent_tools_clone_remote_repos` gates
only that helper clone. `agent_tools_repos` overrides now apply only to
`agent_helper`; use an agent catalogue's `skill_repositories` list to override
repository sources.

The role defaults to `conflict: adopt`, allowing an existing copied pack at a
selected name to enter the manifest and be replaced by its repository version.
Codex and goose share `~/.agents/skills`; the role coordinates ownership only
when both are eligible and request the same destination and repository list.
Through `agent_tools`, DeepSeek-TUI remains limited to the `agent-browser` pack
under `~/.deepseek/skills`; the role pins its `v`-prefixed release tag, selects
only `agent-browser`, and uses `refresh: missing` to keep the skill paired with
the installed runtime.

## Who is affected

- New and reconverged hosts use the repository modules for enabled agents whose
  catalogue entries allow publication.
- Hosts provisioned before the migration may retain skill clones under `~/git`
  and a legacy Codex skills directory at `~/.codex/skills`; the role does not
  remove either location automatically.
- Existing destination packs at names selected by the role can be adopted and
  refreshed. Other operator-owned skills remain outside the manifest.

## Operator actions

Run the normal `agent_tools` convergence. Check each enabled agent's native
skills directory, its `.agent-skills-git.json` ownership manifest, and the
shared cache under `~/.cache/agent-skills-git`. Confirm expected packs and
supporting files are present, and confirm DeepSeek-TUI's manifest contains only
`agent-browser`.

Review `~/.codex/skills` after confirming Codex's expected packs are present at
`~/.agents/skills`. The role leaves the legacy directory untouched. Remove only
stale packs identified during that review; do not delete the whole directory
when it may contain operator-owned skills. Old skill clones under `~/git` are
also left in place and are no longer updated; remove them manually only when
they are no longer needed.

A pack that its repository has dropped, and that was installed before the
ownership manifest existed, can be removed by listing it in
`agent_tools_retired_skills`. Only an unchanged copy is removed. See
[retired and untracked skills](users-guide.md#retired-and-untracked-skills).

Use an agent catalogue's `skill_repositories` list to change repository sources.
`agent_tools_repos` overrides now apply only to `agent_helper`, and
`agent_tools_clone_remote_repos` controls only the `agent-helper-scripts`
checkout used for helper executables and the subagent manifest.

The `uv_tools` role now installs the released PyPI packages for `git-donkey`,
`lading`, and `nixie-cli`. On the first reconvergence, it removes Git-sourced
`git-donkey` and `lading` environments and the obsolete `nixie` environment
before installing the PyPI tools. Existing PyPI installations are kept at their
current user-selected versions.

The role links the packaged `git-donkey` manual pages into `uv_tools_man1_dir`,
which defaults to `$XDG_DATA_HOME/man/man1` or `~/.local/share/man/man1`. Set
`uv_tools_man1_dir` to use another manual-page directory. Existing files at the
destination are preserved; the role only creates a link where the destination
is absent or is already a link.

For Droid, Lody, and CodeGraph user services, `agent_tools` now supplies
`XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS` to its systemd operations.
Non-interactive deployments can therefore contact the managed user's systemd
manager without inheriting those values from an interactive login session.

## Verifying the migration

For each enabled and eligible agent, verify the expected pack names and
supporting files in its native skills directory. Inspect the adjacent
`.agent-skills-git.json` manifest for repository identity, commit, and owner
entries, and confirm caches reside under the managed user's
`~/.cache/agent-skills-git/<repo-slug>`. Confirm Codex and goose ownership is
coordinated when both use the same eligible repository list. Confirm
DeepSeek-TUI has only `agent-browser` and that the installed pack uses the
runtime-matched `v`-prefixed release.

Check legacy `~/.codex/skills` and old `~/git` skill checkouts separately; the
role does not clean or update them. Preserve unrelated operator-owned content
when deciding whether to remove any old copy.

## Further reading

- [Users' guide](users-guide.md#agent-configuration), section "Agent
  Configuration".
- [Developers' guide](developers-guide.md),
  section "Agent catalogue and skill distribution".
