# ADR 014: Install complete skill packs from Git repositories

## Status

Accepted on 2026-10-10. This applies [ADR 002](adr-0002-collection-boundary.md)
to repository-backed agent skill packs.

## Context

The existing per-agent `*_skill` modules manage an individual skill from
content supplied by a playbook. They do not accept repository URLs, resolve Git
refs, discover skill packs, or retain supporting files from an upstream tree.
The `agent_tools` role previously performed repository cloning, skill discovery
and publication itself. Repeating those steps for each agent spread Git and
filesystem transaction logic across role tasks.

Repository installation also has shared state and ownership concerns. Codex CLI
and goose publish into the same `~/.agents/skills` directory. Repeated runs
must reuse cached Git objects, distinguish repositories with the same basename,
preserve packs owned by another agent, and replace managed packs without
removing unrelated operator skills.

## Decision

Add one thin `<agent>_skill_repos` module for each supported agent: Codex CLI,
Claude Code, Cursor CLI, goose, Factory Droid and DeepSeek-TUI. Keep each
adapter responsible for its module name, owner identity and native user and
project roots. Put URL handling, cache management, tree discovery, ownership
planning and transactional publication in shared collection `module_utils`. The
new API does not change the existing individual-skill module contracts.

Keep installed-file inventory separate from ownership planning.
`skill_pack_inventory.py` fingerprints bytes, modes, links and unexpected
entries without following links. It uses only standard-library dependencies;
`skill_pack_manifest.py` retains the `installed_files` import for existing
callers and consumes those fingerprints when planning ownership changes. This
utility serves repository packs; it does not alter individual-skill writes.

The common module API accepts URL strings or mappings with `url`, `version`,
`include` and `refresh`. `version` defaults to `HEAD`; refresh is `always` or
`missing`. The common options also select `state`, `scope`, `project_dir`, an
explicit destination `path`, `cache_dir`, `cache_max_age`, `owner`,
`coordinated_owners` and `conflict`. An explicit path takes precedence over
scope-derived paths. The collection owns these mechanics; the site role retains
agent eligibility and host source policy. The role passes one repository list
to each eligible agent module, with a per-agent `skill_repositories` override.
Its common list pins five moving sources to `main` and pins agent-browser to
the runtime-matched `v` tag, selecting only the `agent-browser` pack with
`refresh: missing`. DeepSeek-TUI receives a separate list containing only that
pack. The role's cache age is 300 seconds and its conflict policy is `adopt`,
so existing copied packs can be adopted; standalone module defaults remain zero
seconds and `fail`.

Codex and goose share `~/.agents/skills`. The role declares their ownership as
coordinated only when both are eligible, their destination strings match after
`normpath`, and their effective repository lists are identical. The role does
not normalize repository URLs for this check; URL normalization and real-path
locking belong to the collection modules. The helper checkout remains under
`~/git/agent-helper-scripts` for executables and the subagent manifest. Legacy
skill checkouts under `~/git` are left on disk and no longer updated; the
role's clone flag controls only the helper checkout.

Repository identity is the normalized URL: strip user information, a trailing
slash and `.git`, and lowercase its scheme and host. Use a sanitized basename
plus the first twelve SHA-256 hexadecimal characters of that identity as the
cache slug. This keeps equal basenames at different URLs separate. Preserve the
original transport URL only in memory for Git operations; write the normalized,
credential-free URL as cache origin and manifest source, and use it in results
and errors.

Use `skill_repo_transport.py::prepare_transport` for both cache fetches and
check-mode `git ls-remote`. Its typed callback accepts Git config argument
lists for read-only URL-match queries. For HTTP(S), remove user information
from command arguments while preserving the permitted host, port and path,
including `.git`. Supply password authentication only through URL-scoped
child-process Git configuration; username-only URLs continue through the
configured credential helper. Preserve effective non-Authorization URL-matched
headers, inherited runtime Git configuration, and the opaque URL credential
octets used for Basic authentication. Do not write transport credentials to Git
config files or cache metadata. This prevents accidental persistence and
argument exposure, but credentials remain accessible to processes running as
the managed user. Bound slow HTTP transfers at 1,000 bytes per second for 60
seconds. For SSH, preserve the effective operator executable and identity or
host-policy arguments, accept literal OpenSSH argument lists, and reject shell
operators, expansions and wrappers. Enable non-interactive batch mode with a
30-second connection timeout; this bounds connection establishment only, not a
complete transfer. Reject SSH password user information and retain the existing
accepted-URL syntax; this decision does not add query, fragment or SCP-style
URL support.

Use private bare repositories under the managed user's
`~/.cache/agent-skills-git/<repo-slug>`. The selected cache and mutex roots
must be real directories owned by the effective managed user with mode exactly
`0700`. Validate existing paths and reject unsafe ones, including in check
mode; never repair their ownership or mode in place. Set `0700` only when
creating a new directory and direct overrides to a dedicated private cache.
Implement this shared validation and creation policy in the cohesive
`skill_cache_directory.py` utility, re-exporting its cache helper through
`skill_repo_cache.py` for API compatibility. Apply it to Git cache and mutex
roots, not native skills destinations. Lock initialization and ref updates by
repository slug, and lock publication by the resolved destination path.
Repository locks follow `cache_dir` overrides; publication locks always live
under the managed user's `~/.cache/agent-skills-git/locks`, so different
repository caches cannot split the mutex for a shared destination. Initialize
bare caches and their origins in private sibling directories, then rename
completed repositories into their final slug paths. An interrupted
initialization leaves the final path absent and reusable on the next run. Reuse
the bounded lock policy shared with `mcp_cli_registry`. Fetch refs into private
namespaces and record successful fetch times. `refresh: missing` fetches absent
refs; `refresh: always` consults `cache_max_age`, which defaults to zero. A
full commit SHA already present in the cache requires no fetch.

Discover packs only when exactly one of root-level `skills/` and `skill/`
exists as a tree. An immediate child directory is a pack when it contains
`SKILL.md`. Ignore and report other children. Reject missing or ambiguous
roots, empty pack sets, unknown `include` names, duplicate selected names,
invalid pack names, escaping symlinks and Git submodule entries. Read pack
blobs from Git and preserve their bytes, nested files, executable modes and
safe in-pack symlinks.

Record ownership in `.agent-skills-git.json` in the destination. Store source,
version, commit, file blob IDs and modes, and a selection for each owner.
Compare installed files and modes with the manifest to detect drift. Stage
replacements beside the destination, retain rollback copies until every swap
succeeds, and write the manifest last. Remove stale files from replaced managed
packs as tracked by issue #212. Release a pack only after its last owner leaves
it. Unrelated operator-owned directories remain outside the manifest boundary.

`conflict: fail` rejects an unmanaged pack that collides with a desired pack.
`conflict: adopt` allows the pack to enter the manifest and replaces its
contents when they differ from the repository source. Neither policy permits an
undeclared co-owner to request different content. The caller may explicitly list
`coordinated_owners` when it has verified that those owners share the same
repository selection; their provenance can then advance together across a
release update. This supports shared Codex/goose packs without weakening the
default conflict check for independent users.

Check mode writes neither cache nor destination. For an uncached remote ref, use
`git ls-remote` to report the advertised commit and defer tree discovery;
without fetched objects, the module cannot validate pack layout or plan exact
file changes.

## Consequences

- The collection provides reusable repository-pack operations while agent
  adapters preserve native destinations and stable per-agent module names.
- Collection code requires Git on the managed host. A cold check-mode run can
  identify an advertised commit but cannot validate or enumerate its packs.
- Existing `*_skill` modules remain content-based APIs. A repository
  convergence repairs edits to its managed packs and reinstalls them after an
  individual absent-state operation; playbooks should use distinct names.
- `agent_tools` remains responsible for eligibility, source selection and
  managed-host policy. It invokes a repository module once per eligible agent,
  so the number of skill-install tasks does not grow with the number of packs.
- The role preserves DeepSeek-TUI's narrow repository publication scope: its
  manifest contains only the runtime-paired `agent-browser` pack. Its other
  curated skills continue through the individual-skill API or their existing
  collection role.

## Addendum, 2027-01-01: retiring unmanaged packs

A pack installed before the ownership manifest existed stays behind when its
source drops it. The `retired_skill_packs` module removes such an unmanaged
directory only when its name is listed and its Git tree ID is one of the IDs
listed with that name, which means it holds the same files and Git modes as a
published version. Permission differences that Git does not record are ignored.
This extends the rule above that unrelated operator-owned directories remain
outside the manifest boundary: a name alone still claims nothing, and packs a
manifest owns are left to publication.
