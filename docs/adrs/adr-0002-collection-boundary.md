# ADR-002: Collection boundary

- **Status:** Accepted
- **Date:** 2026-05-10

## Context

The repository currently contains both reusable Ansible automation and
site-local orchestration for the owner's development hosts. The reusable
surfaces are already visible as two collection directories:

- `df12.agent_configs`, which manages agent configuration files for Codex
  CLI, Claude Code, Cursor CLI, Factory Droid, JSON, and TOML.
- `df12.packaging`, which manages package-manager operations for Bun, uv, and
  `cargo-binstall`.

The site playbook in `ansible/site.yml` still owns the sequence that turns a
Rocky Linux host into the owner's working environment. That sequence includes
real inventory assumptions, owner-user paths, private repository access,
vaulted secrets, package selections, symlinks, and systemd user services.

Roadmap item 1.1.1 needs a stable boundary before later roadmap work moves role
tasks into collections. Without that boundary, extracting a broad role such as
`agent_tools` would risk creating a Bumpy Road: a large relocation with several
unrelated concerns, hard-to-review responsibilities, and hidden site-specific
assumptions. The safer path is to extract small vertical slices only after
their inputs, outputs, and validation have been made explicit.

## Decision

Reusable collection code owns behaviour that is independent of this
repository's private inventory and can be driven by documented variables. A
collection role or module must be usable without the owner's hostnames, Vault
files, SSH keys, private repositories, or preferred package profile.

Site-local orchestration owns the concrete managed-host profile. It decides
which reusable modules or future collection roles are called, which packages
are installed by default, which private repositories are cloned, which vaulted
secrets are passed, which services are enabled, and where owner-user files are
written.

The collection boundary is:

- `df12.agent_configs` owns reusable agent configuration primitives. This
  includes modules and future roles for structured JSON/TOML edits, agent MCP
  registration, skills, hooks, subagents, droids, and custom models, provided
  those roles accept all site-specific inputs as variables.
- `df12.packaging` owns reusable package-management primitives. This includes
  Bun, uv, `cargo-binstall`, and future roles that install configurable package
  sets without embedding this repository's default host profile.
- The site playbook owns host orchestration. It composes system roles,
  user-environment roles, collection modules, secrets, private repository
  choices, and enablement flags into the current development-host behaviour.

### Addendum: CodeRabbit CLI migration (2026-09-14)

The CodeRabbit CLI installer is an extract-now collection surface. The
`df12.agent_configs` collection owns the `coderabbit_cli` module and its
reusable installer utilities. The module accepts typed installation inputs,
including the home and installation directories, release selection, and
download settings, and returns structured absolute paths and installation
results.

The site-local `coderabbit_cli` role remains responsible for defaults and
owner-user orchestration. It supplies the host profile to the module, handles
vaulted authentication separately, and validates the role-level installation
and alias behaviour. This keeps owner-specific policy and secrets in the site
layer while keeping installation mechanics reusable by the collection.

The extraction candidates are classified as follows:

- `agent_tools`: site-local. The current role mixes private repository cloning,
  SSH key lifecycle, vaulted API keys, client-specific MCP registration, hooks,
  Factory Droid custom models, helper executables, and user services. Later
  roadmap phases may extract individual agent configuration slices into
  `df12.agent_configs`, but the current role is not moved as one unit.
- `packages`: extract-later. CRB enablement, EPEL setup, and the selected RPM
  list are currently the site's default Rocky Linux profile. A future
  `df12.packaging` role may own this once package groups, overrides, and
  host-profile tests are documented.
- `infra_tools`: extract-later. The role installs infrastructure tools and
  upstream repositories that could become reusable, but the installer inputs,
  version policy, repository trust, and validation contract are not yet
  explicit enough for collection ownership.
- `rust_crates`: extract-later. The role uses package-manager primitives that
  fit `df12.packaging`, but the bootstrap path, crate list, install root, and
  version-pinning contract still need a role variable convention.
- `uv_tools`: extract-later. The role already delegates installation to a
  package module, but the chosen Python tool list and Git-backed specs are
  still fixed site policy rather than a reusable role interface.
- `node_packages`: extract-later. The role has Molecule coverage and uses a
  reusable Bun module, but the enabled package set, trusted post-install
  policy, symlinks, and optional browser tooling remain site-profile choices
  until a variable contract is recorded.

The current `df12.agent_configs` modules and `df12.packaging` modules are
extract-now surfaces because they already have collection metadata, narrow
module contracts, and unit tests. Duplicated package modules under
`df12.agent_configs` should be treated as a cleanup target, not as shared
ownership of package-manager behaviour.

## Addendum: shared package helpers (2026-10-10)

The package-helper cleanup has moved shared Bun, Cargo, and uv command and
state implementations into `df12.packaging`. The collection owns those
package-management primitives; `df12.agent_configs` depends on it in one
direction and keeps compatibility facades for established imports. This
completes the earlier duplicate-module cleanup: retained agentic import paths
delegate to packaging implementations. Codex configuration and registry
operations remain in `df12.agent_configs`. Site-local roles and the site
playbook still select host policy and compose these reusable modules. This
migration changes helper ownership without moving the host profile into a
collection.

## Addendum: executable lookup (2026-11-25)

The shared package-helper migration keeps Ansible's module-bound lookup for the
packaging Cargo and uv installers. `df12.packaging.cargo_binstall` resolves its
executable through `package_commands.resolve_binary`, and
`df12.packaging.uv_tool` resolves it through `uv_package_state.resolve_binary`;
both call `module.get_bin_path(value, required=False)`. That lookup searches
`PATH` together with `/sbin`, `/usr/sbin`, and `/usr/local/sbin`, and the split
keeps the existing `fail_json` diagnostics and uv's `resolve_failed` reporting
unchanged. Site issue 15 deferred these refactors to limit the blast radius,
and the shared package-helper boundary above kept that choice. The pure
`binary_common.resolve_binary` used by the agentic installers and both Bun
modules searches `PATH` only; issue #15 narrowed the search deliberately
because those extra directories never hold user installs of `cargo`, `uv`, or
`bun`. See the issue #15 decision log (held in the site repository) and the
later correction (held in the site repository). Moving the installers to the
pure resolver needs a separate decision.

## Addendum: Weave attribute cleanup module (2026-11-11)

The Weave legacy-cleanup pass is an extract-now collection surface.
`df12.agent_configs` owns the `weave_attributes_cleanup` module and the pure
`weave_attributes` module utility that plans its edits. The module accepts the
resolved attributes path and three extension vectors, removes exact historical
activation lines, and returns a structured result. It carries no site policy:
the historical, enrolled and refused extension lists are role inputs.

The site-local `weave` role remains responsible for those policy vectors, the
resolved-path guard, the missing-file guard and the ordering that cleans up
before validation and enrolment. `df12.agent_configs` is preferred over
`df12.packaging` because this operation manages a Git attribute file as agent
configuration, not a package transaction.

The module reuses the collection's `expand_path` and `log_operation` helpers.
It does not use `atomic_write_text`: that helper is UTF-8 text-oriented, while
the cleanup must preserve arbitrary bytes and replace a symlink's target
atomically. The module stages bytes beside the resolved target and delegates
the final replacement to `AnsibleModule.atomic_move`.

## Addendum: Git attribute observer (2026-11-13)

`df12.agent_configs.git_attribute_info` is a read-only observer that answers
`git check-attr` for many paths and repositories in one module invocation. It
belongs in the agent-configuration collection rather than a new Git collection
because its only consumer is the verification of agent-configuration roles: the
`mcp_cli` Weave scenario compares sixteen enrolment cases after each pass, and
the expectations stay in the play rather than in the observer. A separate Git
collection would split that verifier from the role contract it serves, and
would invite a general command runner that this module deliberately is not: it
accepts structured queries, builds one fixed `git check-attr --stdin -z`
argument vector per compatible group, and never accepts an arbitrary command,
shell string or environment override from the playbook.

The module is also independent of the Weave legacy-cleanup mutation module. It
writes nothing, reports `changed: false` in normal and check mode, and its
interface can be reviewed without the migration logic that rewrites attribute
files.

This decision would change if a second, unrelated collection needed the same
observer, or if the module grew into a general process-runner surface. In
either case a Git or process collection would own the shared behaviour and this
collection would keep only the role-specific expectations.

## Addendum: Molecule repository rewrite module (2026-12-08)

`df12.agent_configs.molecule_rocky_repo_rewrite` rewrites the Rocky repository
files inside a Molecule container in one module call, where the
`molecule_support` role used one remote task per file and substitution. It
lives in the agent-configuration collection because a role-local `library/`
directory did not resolve for the scenarios that need the rewrite, while a
collection module does. It is restricted to containers: it fails unless a
container marker exists, so a production role cannot rewrite a host's
repositories through it. The marker list is a parameter, and the expectation
about which files change stays in the calling play.

This decision would change if a Molecule support collection were created, in
which case the module would move there with its tests.

## Consequences

- Later roadmap tasks must not move a local role wholesale just because it
  calls reusable modules. They should extract one responsibility at a time
  after documenting variables, defaults, secrets, and validation.
- Extracted roles must satisfy the compatibility rule in
  `docs/developers-guide.md` before `ansible/site.yml` switches from a local
  role call to a collection role call. The rule preserves current `make site`
  and `make check` behaviour until a later accepted decision deliberately
  changes the managed-host profile.
- Site-local roles may remain as wrappers around collection roles when they
  carry owner-specific defaults, private repository definitions, vaulted secret
  names, or host enablement policy.
- The developers' guide should point contributors to this ADR when deciding
  whether a change belongs in a collection or in site-local orchestration.
- The users' guide should continue to describe observable playbook behaviour,
  not internal extraction mechanics, unless a collection change alters what a
  user runs or verifies.
