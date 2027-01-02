# Developers' Guide

This guide documents the local design rules for the agent configuration modules
and the roles that use them. In evidence paragraphs, "the reference host" means
the 24-CPU build host on which the behaviour was first observed; nothing in the
roles depends on it.

## Spelling policy

`make spelling` runs the shared `typos-config-builder` gate, which enforces
British English with Oxford `-ize` conventions over the repository's tracked
files. Both `make lint` and `make markdownlint` invoke it.

`TYPOS_CONFIG_BUILDER_VERSION` in the `Makefile` pins the
`typos-config-builder` release the gate runs (currently `v0.1.3`). Raise it
together with the regenerated `typos.toml`, never on its own.

The gate regenerates `typos.toml` on every run from the live shared estate
dictionary and the `typos.local.toml` overlay, so a word added to the shared
dictionary needs no change here. Because the dictionary is live, `typos.toml`
must never be drift checked in continuous integration.

Add repository-only proper names, identifiers, or quoted upstream terms to
`typos.local.toml`; never edit generated entries in `typos.toml` by hand,
because the next run overwrites them.

## Python quality gates

`make lint` runs pinned Ruff, focused PyPy-backed Pylint, DF12 Pylint,
Ambrleaks, Interrogate, Skylos dead-code detection, the blocking nose
duplication gate, and spelling. Source and Ruff target Python 3.12: Ruff sets
`target-version = "py312"`; the repository root declares no `requires-python`.
The DF12 pass runs under uv-managed CPython 3.14 while analysing the 3.12
source baseline. Skylos also runs under Python 3.14 because it parses source
with its own runtime AST; pinning that runtime prevents phantom findings on
newer Python syntax. The `scripts` test lane and the duplication gate and its
test lane also run under CPython 3.14 because the gate uses APIs added in
Python 3.13. [ADR 0018](adrs/adr-0018-python-linting-architecture.md) records
the lint architecture. `DF12_PYTHON_LINTS_REF` pins the commit
`390ab091270cc3f70ac013deee8ed16f5180d802` immutably: a commit hash cannot move
under the gate the way a release tag could. That commit stops `--jobs` from
repeating each message once per worker, and no release tag carries it yet, so
both Pylint passes run with `-j 0`. The variable is overridable (`?=`), so a
reviewed bump does not require editing the `Makefile` in place. That immutable
`df12-python-lints` revision also provides `ambrleaks`, which scans every
tracked Syrupy `.ambr` snapshot for unredacted identifiers, URLs, addresses,
and paths.

Ruff preview rules are enabled repository-wide. Its `D` rules use NumPy
docstrings, while `DOC` checks multi-line API contracts and `ASYNC` checks
asynchronous-code correctness. One-line private-helper summaries remain
permitted; public interfaces need complete NumPy-style docstrings.

Both Pylint tiers read `PYLINT_TARGETS`, which defaults to `PYTHON_PATHS`, so
every root named there is linted on both the Ruff and the Pylint axes — the
collection plugins and module utilities included. `pylintrc.toml` sets
`max-module-lines = 400` and neither configuration excludes anything, so the
ceiling binds every linted Python file. `C0302` counts the module's *raw* line
count, docstrings and comments included, so a module that creeps past the cap
is split rather than trimmed of prose: move the cohesive responsibility the
module's own docstring names into a companion module and keep the moved names
reachable through `from .x import name as name`, which leaves callers unchanged
and tells the Skylos dead-code gate the re-export is deliberate. Grow a file by
checking its line count, not by discovering the finding in CI.

### Keep every Markdown file under 300 000 bytes

Large Markdown inputs can obscure live Python references in the Skylos
dead-code gate. This guide currently exceeds the 300 000-byte budget, although
`make lint` passes on the current source. Issue site issue 353 tracks
extracting cohesive sections to restore the budget and remove that latent risk.
The retirement of the vendored package removes its specific false findings; it
does not close the general guide-size issue.

## Code duplication gate

`make lint` also runs a blocking code-duplication gate over the pinned nose
detector. [ADR 0021](adrs/adr-0021-code-duplication-gate.md) is the
authoritative record: detector choice, scan scope, thresholds, the exception
contract, and the `make` commands (`duplication`, `duplication-allow`). The
gate is the installed `df12-duplication` command from df12-python-lints, pinned
by `DF12_GATES_SHA` in the Makefile and run in CI through `make lint`; it uses
the Rust detector `nose 0.20.0`. `make duplication` runs
`df12-duplication install` first, which downloads the binary to
`.tools/nose/nose` by default and verifies it against the digest table shipped
in the package. A missing prebuilt release fails provisioning; nothing
compiles. The scan runs with `top = 0`, so every reported family is either
refactored away or carries a reasoned `[[tool.duplication_gate.allow]]` entry.
Its allowlist uses POSIX file locking and directory operations: run on Linux or
WSL; native Windows is unsupported.

Two practice notes belong here rather than there.

**The ranking budget is not a completeness guarantee.** The gate adjudicates
the 30 highest-ranked families, so a fully allowed run is fully allowed *within
the top 30*, not across the tree; dropping only `top` and re-running the same
roots, channels and `min-size` measured 72 families on the tree where the gate
was adopted. Both numbers move with the tree -- the detector re-partitions
families on every edit -- so re-measure rather than remembering either one. A
family can also appear to be "created" by a fix, because removing a
higher-ranked one promotes a lower-ranked one into the surface. Do not lower
`top` or raise `min-size` to obtain a green run.

**Adjudicate from behaviour and ownership, not the similarity score.** Extract
when the code is genuinely one implementation used twice, at the layer that
owns the concept; record an exception when the parallel structure is
load-bearing — independently versioned formats, per-CLI payload tables,
Ansible-mandated docstring blocks, or the
[ADR 002](adrs/adr-0002-collection-boundary.md) collection split.

## Public boundary guard

This repository is being split into a public upstream and a private consumer
(ADR 0025, held in the site repository). The guard keeps the line between them
checkable: it classifies every tracked path and scans the public-bound ones for
private identifiers. `make public-boundary` runs it, and `make lint` runs that
target.

### Control files

Five files drive the guard. The scanner, `scripts/public_boundary.py`, is
generic and holds no private identifier; every decision lives in these files.

| File                              | Role                                                                           |
| --------------------------------- | ------------------------------------------------------------------------------ |
| `public-manifest.txt`             | Paths that may leave the repository (public-bound).                            |
| `site/private-paths.txt`          | Paths that never leave, including the control files under `site/`.             |
| `site/split-pending.txt`          | Units that must be divided first; each group names the milestone that does so. |
| `site/private-denylist.txt`       | Regular expressions for private identifiers, grouped by `# class:` comments.   |
| `site/public-boundary-allow.toml` | Narrow exceptions: one path pattern and one class each, with a reason.         |

*Table 1: The public boundary guard's control files.*

A tree with no private counterpart (the public repository) runs the same
scanner with no flags. The defaults are the generic control files under
`public-boundary/`: a manifest that claims every path, empty private and
pending lists, a pattern set that holds only the shape of a secret or a private
remote, and an empty allowlist.
`scripts/tests/test_public_boundary_defaults.py` runs them against temporary
trees with a planted fault for each class. This repository passes its own files
explicitly, through `PUBLIC_BOUNDARY` in `site.mk`.

Path lists hold one pattern per line, anchored at the repository root. `*`
stays inside a path segment, `**` crosses segments, a trailing `/` means
everything beneath that directory, and `#` starts a comment. There is no
negation, so a path's class never depends on line order.

### Classifying a new file

Every tracked path must match exactly one of the three path lists
(`INV-MANIFEST-TOTAL`). A path that matches none, or more than one, fails
`make public-boundary` in every mode, so a new file cannot be silently public
or silently private.

1. Decide who needs the file. Reusable code, tests of reusable code and neutral
   documentation are public-bound: add the path to `public-manifest.txt`, in
   the section for its unit. Anything that names the owner's hosts, accounts,
   inventory or operations is private: add it to `site/private-paths.txt`.
2. If the file mixes both and cannot yet be divided, add it to
   `site/split-pending.txt` under the milestone that will split it. Pending
   files are classified but not scanned, so treat this as debt, not a home. The
   list is empty now and must stay empty: the export refuses to run otherwise
   (`INV-PENDING-EMPTY`).
3. When a directory is wholly one class, list the directory
   (`ansible/ansible_collections/df12/workstation/roles/dafny/`). List a
   directory's files individually when its members differ, as `tests/` does, so
   that adding a test forces a decision.
4. When unsure, classify the file as private and record the question in the
   split ExecPlan. Publishing is irreversible; keeping a file private is not.

### Allowing a finding

Fix findings rather than allowing them. Do not baseline findings. An allowlist
entry is for text that is permanently legitimate in public, such as an author's
published name in `galaxy.yml`. Each `[[allow]]` table needs a `path` pattern,
one `class` and a non-empty `reason`:

```toml
[[allow]]
path = "ansible/ansible_collections/*/*/galaxy.yml"
class = "owner-public-identity"
reason = "A collection's authors field names its public author."
```

An entry excuses that class on those paths only; every other class on the same
path still reports.

### Block and report modes

`PUBLIC_BOUNDARY_MODE` selects the mode; it defaults to `block`, so a finding
in a public-bound path fails `make lint`.

- `block` prints each finding as `path:line: class` with a per-class and
  per-top-level-directory summary, and exits 1 on any finding. Line 0 means the
  match is in the path itself.
- `report` prints the same output and exits 0. Use it to survey a branch with
  `make public-boundary PUBLIC_BOUNDARY_MODE=report`; the totality check still
  fails in this mode.

Output never prints the matched text, because CI logs are retained. To see it
locally, run `python3 scripts/public_boundary.py --show-matches`. A usage error
(a missing or malformed control file) exits 2 and is never read as a pass.

### Why the deny-list is private

The deny-list is itself a list of every private identifier. Publishing it would
leak what it protects, which was the flaw in ADR 001's replacements file. It
lives under `site/`, which `site/private-paths.txt` marks private, and the
site's `test_public_boundary_repository.py` asserts that no manifest or pending
entry ever matches it. The public repository will run the generic scanner with
its own public pattern set (RFC 0003 section 8.2).

### Tests

`scripts/tests/test_public_boundary_properties.py` states `INV-GUARD-SOUND` and
`INV-GUARD-SCOPE` as Hypothesis properties against an oracle that reads the
generated placement and shares no code with the scanner. The same module runs
three seeded faults through the oracle and requires each to fail, and counts
the generated cases so the properties cannot pass over an empty strategy. The
site's `test_public_boundary_repository.py` checks totality over the real
`git ls-files` and the privacy of the control files.

## The Makefile's site layer and the export rehearsal

The `Makefile` is the half that travels. It is complete without the private
half and must run unchanged in an exported tree. `site.mk` is the private half,
and `site/private-paths.txt` lists it, so the export never copies it. The
Makefile includes it with `-include $(SITE_MK)`, where
`SITE_MK ?= $(dir $(MAKEFILE_PATH))site.mk`, so a checkout without the file
includes nothing, and `make SITE_MK=` reads the public half alone in a checkout
that has it. `tests/makefile_report.py` exposes that as `PUBLIC_VIEW`, and
every public Makefile test reads the Makefile that way.

`site.mk` is read before the rest of the Makefile, so it extends the public
gates through empty-by-default hook variables rather than by overriding them:

| Hook                             | Extends                                                |
| -------------------------------- | ------------------------------------------------------ |
| `SITE_PYTHON_PATHS`              | `PYTHON_PATHS`, so Ruff, Pylint and formatting scan it |
| `SITE_TYPECHECK_PATHS`           | the `ty check` argument list                           |
| `SITE_INTERROGATE_PATHS`         | `INTERROGATE_PATHS`                                    |
| `SITE_MARKDOWN_PATHS`            | `MARKDOWN_PATHS`                                       |
| `SITE_MOLECULE_SCENARIO_TARGETS` | `MOLECULE_SCENARIO_TARGETS`, at the position it held   |
| `SITE_TYPECHECK_PREREQUISITES`   | the prerequisites of `typecheck`                       |
| `SITE_TEST_PREREQUISITES`        | the prerequisites of `test`                            |

*Table 3: The hooks the site layer fills.*

`site.mk` also owns the targets that need the inventory or the vault (`site`,
`check`, `ansible-lint-site`), the Playwright migration scenario, and
`export-rehearsal`. The public tests state two invariants. `INV-NO-SITE-TARGETS`
(`tests/test_public_makefile_standalone.py`) holds the public Makefile free of
those targets and of any reference to the inventory, the vault, `site/`,
`python/` or a private role, and requires every hook to expand to nothing and
every list to name a path that exists in the tree. `INV-SITE-COVERED`
(`tests/site/test_site_gate_coverage.py`) holds each combined list to the
public list plus the literal private paths in
`tests/site/site_python_paths.py`. A gate that scans less with `site.mk` than
before the split is a failure.

### Ansible configuration

Ansible has no include directive for `ansible.cfg`. The public
`ansible/ansible.cfg` therefore carries every setting except the inventory and
the vault password file, and `ansible/site.cfg` repeats it with those two added.
`site.mk` selects the latter through `ANSIBLE_CONFIG`, so `make site` and
`make check` see the settings the single file gave them before the split.
`tests/site/test_site_ansible_config.py` fails when the two files diverge and
pins the site's effective settings to the pre-split values.

### Public lint profile and example playbook

`make ansible-lint` lints `examples/site.yml`, a playbook over a representative
set of public roles with `examples/inventory.ini.example` and
`examples/group_vars/all.yml`, and then each scenario playbook, under
`.ansible-lint-public.yml`. Copy the example to start a site repository.

The target applies ansible-lint's `production` profile (the strictest) to the
roles the example playbook names, and lints each scenario's `converge.yml`,
`prepare.yml` and `verify.yml` only. A role's `molecule` directory also holds
helper task files that are not playbooks, and the strict profile rejects them
as such, so the loop never passes them to ansible-lint. The last run of
`make ansible-lint` reported the `production` profile as met for every file.

### Export rehearsal

`make export-rehearsal EXPORT_DIR=<dir>` proves that the manifest's paths,
alone in an empty directory, pass the public gates. `EXPORT_DIR` has no
default: name an absent or empty directory outside this repository. The target
runs `site/tools/export_public.py`, which copies the paths the manifest claims
from the Git index (not the working tree). It then makes the target a
repository with one commit, because tests that read the current commit pass in
a checkout and fail in a tree that was only initialized. Before any gate runs
it scans the target with the private deny-list in block mode: the export tool,
not the tracked tree, is what the first push publishes.

The gates in `EXPORT_REHEARSAL_GATES` (`check-fmt lint typecheck test`) then
run in the target, each as its own `make SITE_MK= <gate>` started without this
Makefile's `MAKEFLAGS`. Every gate runs and any failure fails the rehearsal. A
single `make -k` over all of them must not be used: the flag reaches the
Makefile tests through the environment, they start `make` themselves, and a
test that expects `make` to stop at a failure then sees it continue.
`tests/site/test_export_rehearsal_recipe.py` holds the recipe to these three
properties.

Setting `EXPORT_REHEARSAL_GATES` to an empty value runs the export, the commit
and the scan without any gate. The private workflow does this, because the
public repository runs the gates. The default gate list is unchanged.

The tool refuses, and writes nothing, when any tracked path is unclassified or
claimed by two lists, when `site/split-pending.txt` is not empty
(`INV-PENDING-EMPTY`), when the target is not empty or lies inside this
repository, and when a symbolic link would leave the tree. Every destination is
resolved against the target before the first write.
`tests/site/test_export_public.py` builds throwaway repositories under a
temporary directory to prove each of those refusals and `INV-EXPORT-EXACT`,
which says the target holds the manifest's paths and nothing else.

No gap remains between the private tree and the export: the bundled sysdoctor
files that once made the rehearsal's dead-code gate and tests fail are gone
(ExecPlan EP-M6b), and `tests/test_public_makefile_standalone.py` holds every
configured scan root to exist in the exported tree. The private `site-lint`
workflow runs the export and its scan on a hosted runner, with the gate list
empty; the full rehearsal stays a local command.

## The df12.workstation collection

The public provisioning roles live in the collection
`ansible/ansible_collections/df12/workstation/roles/` (ExecPlan `EP-M7`): the
system, language-toolchain and command-line-tool roles, `agent_tools` and the
roles that configure the agent tooling. The playbook and every other caller
address a role by its fully qualified name, `df12.workstation.<role>`, in a
`roles` list, `include_role`, `import_role` or role dependency.

Three site wrappers stay in `ansible/roles/` and resolve by short name through
the playbook's roles path: `build_limits_host`, `build_limits_user` and
`agent_tools_playwright_migration`. A role belongs in the collection when
`public-manifest.txt` lists it; the manifest, `site/private-paths.txt` and
`site/split-pending.txt` classify every file, and `make public-boundary` fails
on a file that none of them covers.

A role in a collection differs from a top-level role in four ways that the move
had to absorb, and a new role must follow them:

- A task resolves a bare module name against `ansible.builtin` only, so it
  names every `df12` module in full, for example `df12.packaging.uv_tool`. The
  `ANSIBLE_LIBRARY` path still serves Molecule playbooks, which sit outside the
  collection.
- A Molecule scenario under a `galaxy.yml` declares `prerun: false` and
  installs Galaxy dependencies into `~/.ansible/collections`, so Molecule never
  rewrites the source collection. It lists its collections in `collections.yml`
  and has no scenario-level `requirements.yml`: Molecule passes the install
  path to the role install as well, which rejects it.
  `tests/test_molecule_parallel_dependencies.py` enforces all three for every
  scenario inside a collection.
- A relative path that leaves the role is three directories longer than it was
  under `ansible/roles`; the scenario files reach `ansible_collections` with
  `../../../..` from the role directory.
- Task output prefixes each task with the qualified role name, for example
  `df12.workstation.system : Configure journald retention`.

Scenario target names are unchanged. `make molecule-scenario-uv-tools-rocky10`
and the other targets `make test-podman` schedules run from the role's new
directory. To focus on one scenario, change into the role's directory under
`ansible/ansible_collections/df12/workstation/roles/` and run
`molecule test -s rocky10` with the environment the Makefile target sets.

## Replaying the role move

The roles moved in one mechanical change (ExecPlan `EP-M7`). A branch that
predates it replays the move instead of resolving conflicts by hand:

```bash
python3 site/tools/move_roles.py          # dry run: counts only
python3 site/tools/move_roles.py --apply  # move and rewrite
git add -A
git commit -m "Replay the df12.workstation role move"
```

The script moves each public role with `git mv`, rewrites
`ansible/roles/<role>` paths, qualifies the role names that plays,
`include_role`, `import_role` and dependencies select, qualifies the two
packaging modules the roles called by short name, re-bases the relative paths
that leave a role, and adds the collection declarations to each moved scenario.
It then lists every line that still names `ansible/roles`; fix those by hand,
as they are prose, Python path arithmetic and lists that need a decision. The
site's `test_role_move_complete.py` enforces `INV-MOVE-COMPLETE`: it fails
while a public role is still under `ansible/roles`, or a tracked file outside
the historical records still uses an old role path or a role's short name.

## Replaying the collection rename

The collections moved into the `df12` namespace in one mechanical change
(ExecPlan `EP-M2`), and no alias keeps the old names working. The script's
`RENAMES` table is the one record of each old and new fully qualified name. A
branch that predates the change replays it instead of resolving conflicts by
hand:

```bash
python3 site/tools/rename_collections.py          # dry run: counts only
python3 site/tools/rename_collections.py --apply  # move and rewrite
git add -A
git commit -m "Replay the df12 collection rename"
```

The script rewrites dotted, slashed and escaped names, `galaxy.yml` key pairs
and quoted path-part pairs, then lists any old namespace it could not rewrite,
such as prose nicknames and import-prefix checks. Fix those by hand. The site's
`test_collection_rename_complete.py` enforces `INV-RENAME-COMPLETE`: it fails
while any tracked file outside the historical records still uses an old name,
so a stale branch cannot merge unnoticed.

## Collection licence and metadata

Every collection is licensed ISC, as is the repository (ADR 0025, held in the
site repository). The root `LICENSE` and each collection's `LICENSE` carry one
identical text, and the copyright holder named there is the only author a
`galaxy.yml` may list. Each `galaxy.yml` sets `namespace: df12`, a `name`
matching its directory, `license: [ISC]`, and `repository`, `homepage` and
`issues` pointing at the public repository. Each collection also ships a
`README.md` and `meta/runtime.yml`. `tests/test_collection_metadata.py` fails
when any of these drifts, or when a file under a collection still claims MIT.
When you add a collection, copy those files from an existing one.

## Collection Boundary

`docs/adrs/adr-0002-collection-boundary.md` records the accepted boundary
between reusable Ansible collections and site-local orchestration.

Use `df12.agent_configs` for reusable agent configuration primitives:
structured JSON/TOML edits, agent MCP registration, skills, hooks, subagents,
droids, and custom models. Use `df12.packaging` for reusable package-manager
primitives and future configurable package roles. Use `df12.workstation` for
the public provisioning roles that install and configure a development
workstation (see "The df12.workstation collection" below). Keep site-local
roles as the owner of the concrete managed-host profile: private repositories,
vaulted secret variable names, package selections, symlinks, service
enablement, inventory assumptions, and owner-user policy.

Do not move a whole local role into a collection simply because it calls
collection modules. Extract one responsibility only after its inputs, defaults,
secrets, and validation are documented. Until that contract exists, the role is
site-local orchestration.

### Extracted Role Compatibility

An extracted role is compatible only when switching `ansible/site.yml` from the
local role to the collection role preserves the current managed-host behaviour.
The baseline is the documented `make site` command and the `make check` dry-run
with diff. A role switch may land only after the reviewer can see that the same
enabled host profile still installs, writes, links, and enables the same
observable resources, or that an intentional difference has a separate accepted
decision.

Use this rule before replacing any local role call with a collection role call:

- Preserve the `make site` outcome for the current inventory profile.
- Preserve the `make check` dry-run and diff expectations. Any reviewed
  intentional delta must be documented before the playbook call changes.
- Preserve the ordering semantics in `ansible/site.yml`. If a collection role
  needs a different position, record the new dependency reason before changing
  the playbook.
- Keep a site-local wrapper when owner-specific defaults, private repository
  definitions, vaulted secret names, file paths, package selections, or host
  enablement policy remain part of the role input.
- Prove the switch with the relevant pytest static checks, Molecule scenario
  tests using Podman where role behaviour changes, `make check`, and the
  documentation gates that apply to the edited files.

`docs/adrs/adr-0002-collection-boundary.md` is the normative decision record
for this boundary. The developers' guide explains the practice; the
architectural decision record explains why the boundary exists.

## Role Variable Contracts

Before moving behaviour from a site-local role into an Ansible collection role,
document the role variable contract. The contract is the public agreement
between the reusable role and the playbook or wrapper that calls it. It states
which values callers may configure, which values remain internal, and which
host-specific choices must stay in the site-local layer.

Use `defaults/main.yml` for non-secret, low-precedence public defaults. This is
the place for configurable package lists, agent clients, repositories, models,
service settings, and enabled-by-default booleans that preserve current host
behaviour. Defaults must not contain plaintext secrets, owner hostnames,
private repository URLs, Ansible Vault variable names, Secure Shell (SSH) key
paths, or inventory assumptions.

Use `meta/argument_specs.yml` as the public schema and documentation for role
variables. It should record types, required flags, choices, list element types,
and nested options where Ansible can validate them. When an argument spec
documents defaults, those defaults must match the value in `defaults/main.yml`;
the defaults file remains the source Ansible uses for the actual variable value.

Use `vars/main.yml` only for internal constants, derived lookups, compatibility
shims, or values that must not be caller-overridable.

`vars/main.yml` is internal. It is not a public interface. Do not put package
profiles, repository lists, agent client policy, model lists, service
enablement policy, or secret source names there unless a later accepted
decision explains why the value must have high precedence.

Required secrets stay site-local. Collection roles may accept secret values as
variables, but they must not choose the owner's Vault variable names or secret
file paths. Document whether each secret is required by default, required only
when a feature flag is enabled, or optional.

Secret-bearing tasks must use `no_log: true`, or equivalent suppression per
item, and roles must fail early with a clear validation message when an enabled
feature lacks a required secret.

Feature flags are role-prefixed booleans in collection defaults, for example
`<role_name>_install`, `<role_name>_enable_<capability>`, or
`<role_name>_manage_<resource>`. Document the default and the disabled
behaviour for each flag: whether the role removes the resource, leaves it
untouched, or stops managing it from that run onwards. Broader `dev_env_*`
flags may remain in `ansible/group_vars/all/main.yml`; site-local orchestration
translates them into collection role variables when composing extracted roles.

Keep site-local wrappers responsible for concrete owner policy. Site-local
inputs include private repositories, Vault variable names, package selections,
owner-user paths, service enablement for the current hosts, and cross-role
ordering. This keeps the reusable role independent of the owner's managed-host
profile while still letting the site playbook preserve current behaviour.

Validate new or changed role variable contracts before switching
`ansible/site.yml` to an extracted role. Use pytest documentation-contract or
static role tests for the written contract, Molecule with Podman when role
runtime behaviour changes, `ansible-lint` for changed Ansible artefacts, and
the repository formatting, linting, typechecking, and test gates before review.

## Role Inputs Set by the Site

Roles that the public manifest exports (`public-manifest.txt`) read no site
variable. `owner_*`, `dev_env_*` and `vault_*` names never appear in their
tasks, templates, defaults, handlers or argument specs, and they read no
unprefixed name that they do not define themselves. Every variable a role reads
carries the role's own prefix and is declared in its `meta/argument_specs.yml`.
`ansible/group_vars/all/main.yml` and the role-specific files beside it (for
example `ansible/group_vars/all/agent_tools.yml`) assign today's owner policy
and feature flags to those names, so a role can move into a public collection
unchanged and the site keeps provisioning the same state. Policy that is a file
rather than a value, such as the owner's agent instructions, lives under
`ansible/site_files/` and the role takes its path as an argument.

Three repository tests enforce this:

- The site's `test_role_variable_contracts.py` scans each exported role with
  the site's `role_contract_scan.py`, which parses every Jinja expression
  instead of matching known names. It fails on a site variable, on an
  unprefixed read, on an option the argument spec lacks, on a spec default that
  differs from `defaults/main.yml`, and on a secret option without
  `no_log: true`. Its `EXEMPT` table lists the roles it does not hold to the
  contract, each with a reason (today only private site wrappers and the
  transitional migration role); an exempt role must still break the contract,
  so converting a role forces its removal from the table.
- The site's `test_site_role_inputs.py` pins the expression the site assigns to
  each role input and checks that the role declares it.
- The site's `test_agent_tools_public_boundary.py` runs the boundary guard's own
  scanner over every tracked file of `agent_tools`, the one role that held
  owner policy, and proves with planted identifiers that the scan would notice
  one. Other roles are covered by `make public-boundary` once the guard blocks.

A secret reaches a public role the same way. The role declares a role-prefixed
option with `no_log: true` and reads no `vault_*` name; the site variables map
the vaulted value onto it, so the public repository needs no vault.

| Role             | Variable                                                                                                                                    | Site value                                                                                                                         |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `cursor_cli`     | `cursor_cli_user`                                                                                                                           | `{{ owner_user }}`                                                                                                                 |
| `git`            | `git_user_name`, `git_user_email`                                                                                                           | unset; the role derives a placeholder from the account it runs as                                                                  |
| `git`            | `git_settings`                                                                                                                              | the owner's settings, in `ansible/group_vars/all/git.yml`; empty by default                                                        |
| `go_packages`    | `go_packages_commands`                                                                                                                      | `actionlint` and `checkmake`, in `ansible/group_vars/all/go_packages.yml`; empty by default                                        |
| `packages`       | `packages_dnf_packages`                                                                                                                     | the RPM profile, in `ansible/group_vars/all/packages.yml`; empty by default                                                        |
| `uv_tools`       | `uv_tools_tools`, `uv_tools_legacy_receipt_names`, `uv_tools_man_page_tools`                                                                | the tool lists, in `ansible/group_vars/all/uv_tools.yml`; empty by default                                                         |
| `node_packages`  | `node_packages_extra_bun_packages`                                                                                                          | the pinned `css-view` entry, in `ansible/group_vars/all/node_packages.yml`; empty by default                                       |
| `sccache_user`   | `sccache_user_manages_rustc_wrapper`                                                                                                        | `{{ not (dev_env_build_limits_enabled \| default(false) \| bool) }}`                                                               |
| `user`           | `user_name`, `user_home`                                                                                                                    | `{{ owner_user }}`, `{{ owner_home }}`                                                                                             |
| `user`           | `user_authorized_keys`                                                                                                                      | the owner's SSH public keys (formerly `dev_env_authorized_ssh_keys`)                                                               |
| `user_linger`    | `user_linger_user`                                                                                                                          | `{{ owner_user }}` (formerly the play variable `systemd_user`)                                                                     |
| `vk_watch`       | `vk_watch_app_id`, `vk_watch_private_key` (secret)                                                                                          | the App's ID in the host's variables, and its vaulted key; the role does nothing without both                                      |
| `coderabbit_cli` | `coderabbit_cli_user`                                                                                                                       | `{{ owner_user }}`                                                                                                                 |
| `coderabbit_cli` | `coderabbit_cli_api_key` (secret)                                                                                                           | the host's entry in `coderabbit_api_keys`, empty when absent                                                                       |
| `node_packages`  | `node_packages_install_droid`                                                                                                               | `dev_env_install_droid` or `dev_env_enable_droid_server`                                                                           |
| `node_packages`  | `node_packages_install_puppeteer`, `node_packages_install_acp_extension_codex`, `node_packages_install_lody`                                | `dev_env_install_puppeteer`, `dev_env_install_acp_extension_codex`, `dev_env_enable_lody`                                          |
| `node_packages`  | `node_packages_agent_browser_version`                                                                                                       | `dev_env_agent_browser_version`                                                                                                    |
| `mcp_cli`        | `mcp_cli_codegraph_launcher_path`                                                                                                           | `agent_tools_codegraph_launcher_path`                                                                                              |
| `agent_tools`    | `agent_tools_user`, `agent_tools_home`                                                                                                      | `{{ owner_user }}`, `{{ owner_home }}`                                                                                             |
| `agent_tools`    | `agent_tools_goose_provider_keys`, `agent_tools_firecrawl_api_key`, `agent_tools_deepseek_api_key`, `agent_tools_lody_auth_token` (secrets) | the vault values, mapped in `ansible/group_vars/all/agent_tools.yml`; empty when absent; Firecrawl and DeepSeek then fail the role |
| `agent_tools`    | `agent_tools_install_droid`, `agent_tools_enable_droid_server`, `agent_tools_enable_lody`                                                   | `dev_env_install_droid`, `dev_env_enable_droid_server`, `dev_env_enable_lody`                                                      |
| `agent_tools`    | `agent_tools_codex_project_doc_max_bytes`                                                                                                   | the limit the owner's projects need; `0` by default, which leaves Codex's own limit                                                |
| `agent_tools`    | `agent_tools_skill_repositories`, `agent_tools_deepseek_skill_repositories`                                                                 | the owner's skill repositories (empty by default in the role)                                                                      |
| `agent_tools`    | `agent_tools_agent_instructions_src`                                                                                                        | `{{ playbook_dir }}/site_files/agent-instructions.md` (no instructions by default)                                                 |
| `agent_tools`    | `agent_tools_lody_shared_storage_root`                                                                                                      | none (required whenever shared storage is enabled; the site chooses it)                                                            |
| `agent_tools`    | `agent_tools_lody_package_results`                                                                                                          | `node_packages_bun_global_install.results`, empty when absent                                                                      |

## Ansible Observability

Ansible's native execution signals are the default observability layer for
roles and playbooks. Descriptive task names identify the operation and item;
`changed`, `skipped`, and `ok` identify its outcome; registered results retain
module detail for later tasks; and the play recap summarizes the run. Do not
add logs, metrics, or tracing that merely repeat those signals.

Add explicit diagnostics at genuine decision boundaries that the normal task
result cannot explain, such as source selection, skip versus install decisions,
or non-obvious compound conditions. Add them at failure boundaries when the
native failure result is insufficient to diagnose the cause or identify a safe
remedy. A useful diagnostic answers why a branch was selected or why an
operation failed; it does not restate that a named task ran.

Use Ansible-native mechanisms, choosing the least noisy one that preserves the
diagnostic:

- Give tasks and per-item loops descriptive names or labels so the normal event
  identifies the affected resource.
- Use `ansible.builtin.debug` with `verbosity:` for optional decision detail.
  Level 1 is appropriate for ordinary troubleshooting; reserve higher levels
  for progressively more detailed, rarely needed state. Do not emit an
  unconditional debug task merely to narrate the playbook.
- Use `register` with explicit `failed_when` and `changed_when` expressions when
  a command's return code or output does not express Ansible semantics. Keep a
  registered value local to the decisions that consume it.
- Use `ansible.builtin.assert` with actionable `fail_msg` and, when it adds
  value, `success_msg` at validation boundaries. Prefer assertions to debug
  messages followed by an opaque later failure.
- Store reusable, non-secret decision state as structured facts. Keep facts
  small and purpose-specific instead of copying complete command results.

Never log a secret, token, password, private key, authorization header, or
secret-bearing command result. Apply `no_log: true` to secret-bearing tasks and
avoid interpolating secret values into task names, assertion messages, debug
messages, facts, or failure conditions. Report only safe metadata, such as
whether a required secret is present.

CI fixtures remain test-only and must not establish production configuration or
observability policy. Production roles follow this policy. Fixtures should use
the same clear task names and Ansible result semantics, but need explicit
diagnostics only when their own decision or failure boundaries are otherwise
opaque.

The Weave source-aware install guard is a high-value decision boundary: a
verbosity-gated debug task reports, per crate, whether the role will keep the
matching tagged Git source or install it. It deliberately does not print the
complete `cargo install --list` result. By contrast, the Rocky 10 repository
bootstrap is a test-only fixture, one call to
`df12.agent_configs.molecule_rocky_repo_rewrite`, which matches the Rocky
repository files and applies the mirrorlist and baseurl substitutions to each.
Its result lists every file with its per-substitution match counts, so it needs
no additional debug output. The module edits system repository sources, so it
fails outside a container, and a scenario calls it only through the
`molecule_support` role.

Every `rocky10` and `rocky10-*` scenario that runs DNF must include that
bootstrap in `prepare.yml` before its first transaction, because Rocky's mirror
list is sometimes empty. The include must be a task of the play itself, outside
any `block`, and the play must say `hosts: all`. Neither it, its play nor an
import that leads to it may have a `when`, a loop, `run_once` or the `never`
tag, and it may pass no option but the role and its task file, so that every
host is sure to run it. The scenario must keep the name `prepare.yml` for the
playbook that prepares it. No other role may run before it, whether a task
includes the role or the play lists it under `roles`. In a play whose handlers
run DNF, it must be the first task, or stand in an earlier play. The
transaction may be a module or a command, in any playbook of the scenario, in a
file that one of them imports or includes, or in any task or handler file of
the role under test. A command counts when it names `dnf`, `dnf-3`, `dnf4`,
`dnf5`, `yum` or `microdnf`, alone or in `/bin` or `/usr/bin`.
`tests/test_molecule_rocky10_repo_bootstrap.py` finds these scenarios and fails
when one lacks the bootstrap. It does not evaluate variables, so a role whose
DNF task a scenario switches off still needs it. A scenario is not found when
its only DNF run is in a script, in another role, or in an included file whose
name is a template. Include the bootstrap there too: a scenario that does is
held to the same rules. Playbooks that Molecule runs before `prepare.yml`, such
as `create.yml`, must not run DNF or a role; the test reads `test_sequence` and
`provisioner.playbooks` in `molecule.yml` to find them.

## External Artefact Downloads

Roles install tools that have no DNF package from pinned upstream releases.
Every such download — `shellcheck`, `bash_completion`, `rustup`, `uv_tools`,
`node_packages`, `infra_tools`, `rust_glancer`, and the `agent_tools`
context_pack installer — uses `ansible.builtin.get_url` under one bounded
policy:

- the task registers its result, so downstream tasks and the failure
  diagnostics can read it;
- `until` retries the task until that registered result is succeeded;
- the request carries an explicit `timeout` because the module's ten-second
  default is short enough that a slow release download fails a convergence;
- `retries` and `delay` are templated from role-local defaults —
  `<role>_download_timeout`, `<role>_download_retries`, and
  `<role>_download_delay` — so an operator can widen the bound without editing
  the task, and `infra_tools` shares one set across its TFLint and Conftest
  archives; and
- the shipped bound is 30 seconds, 3 retries, and a 5 second delay.
  `shellcheck` predates the policy and keeps its own 3 and 5, gaining only the
  timeout default.

Checksum verification remains mandatory and is unaffected by the bound: the
`checksum` argument is still asserted on every attempt, and each URL stays
pinned to a tag or commit rather than a moving `latest` ref. The retries absorb
transient failures only — exhausting them fails the deployment with the
download diagnostics, so no download carries `ignore_errors` and no role
retries without limit.

`tests/test_download_retry_policy.py` sweeps every `ansible.builtin.get_url`
task under `ansible/roles` and the `df12.workstation` roles and fails when one
omits any part of the policy, so a new external download cannot land without
it. The sweep matches the short-form `get_url` key as well, so the policy
cannot be sidestepped by dropping the fully-qualified name.

## Structured File Modules

The `df12.agent_configs` collection includes generic modules for structured
configuration updates:

- `json_file` manages a nested value inside a JSON object file.
- `toml_file` manages a nested value inside a TOML file using `tomlkit`.

Both modules accept a dot-separated `key`, for example `env.RUSTC_WRAPPER`.
Literal dots can be escaped with a backslash. The modules create missing parent
objects or tables, preserve unrelated configuration, and support
`state: present` and `state: absent`.

`config_mode.py` owns the shared optional-octal mode parser, check-mode-aware
enforcement, and existing-mode preservation before a replacement write. Its
scope is `json_file` and `toml_file`; those modules keep their wrappers for
their established error and logging messages. Reuse it only for these
structured-file mode semantics. The MCP CLI registry has a separate private
`0600` policy and retains its registry-specific mode handling.

Use these modules instead of `ansible.builtin.blockinfile` when changing agent
configuration files. Text blocks are fragile for JSON and TOML because they can
produce invalid syntax, duplicate tables, or overwrite user-managed settings.

## mcp_cli Role

The `df12.workstation.mcp_cli` role manages the MCP CLI's JSON server registry;
it does not install the server executables. Its public defaults are:

- `mcp_cli_config_dir` — `{{ ansible_env.HOME }}/.config/mcp`;
- `mcp_cli_servers_path` — `{{ mcp_cli_config_dir }}/servers.json`;
- `mcp_cli_servers` — a mapping of managed server names to definitions;
- `mcp_cli_registry_lock_path` — `{{ mcp_cli_servers_path }}.lock`, the
  per-registry transaction lock;
- `mcp_cli_lock_timeout_seconds` — `10`, the bounded lock-acquisition wait;
  finite values from `0` through `60` seconds are supported;
- `mcp_cli_max_registry_bytes` — `1048576` (1 MiB), the maximum size of an
  existing registry the role will read; and
- `mcp_cli_debug` — `false`, so bounded registry diagnostics are opt-in.

The default server mapping publishes DeepWiki over its `url` and CodeGraph
through the shared absolute `~/.local/bin/codegraph-mcp` launcher with
`CODEGRAPH_ENGINE=1`. The `agent_tools` role installs that launcher before it
configures its agent clients. The registry is jointly editable by the operator
and the role. During convergence, the role reads the existing JSON, preserves
unrelated top-level keys and `mcpServers` entries, and replaces each name in
`mcp_cli_servers` wholesale. The replacement is deliberately non-recursive:
when a server changes transport, stale keys such as `command` or `url` must not
survive beside the new definition. Omitting a name from an override does not
delete an existing entry; the role has no prune or absent-state operation.

The role delegates the read-validate-merge-write transaction to
`df12.agent_configs.mcp_cli_registry`. The module holds an advisory lock at
`mcp_cli_registry_lock_path` from the size check through JSON decode, merge,
and atomic replacement. Concurrent role executions serialize, and the writer
that acquires the lock later rereads the completed earlier transaction before
merging. Other writers must cooperate by using that same lock path; the module
cannot make an unlocked manual editor transactional. The lock and registry use
mode `0600`, the directory is mode `0700`, and replacement uses `os.replace`,
so a crash leaves either the old complete JSON document or the new one, never a
partial document.

The module owns only the MCP CLI registry transaction: callers supply the
registry path, shared lock path, and named server mapping. Reuse it for another
MCP CLI registry only when that caller needs the same whole-entry replacement,
operator-key preservation, private permissions, and cooperating-lock contract.
Use `json_file` for independent nested JSON values rather than widening this
transaction module into a general JSON editor. In check mode the module reports
the predicted registry change without writing either the registry or lock file.

Before writing, an existing registry must contain valid JSON whose root and
optional `mcpServers` value are objects. An invalid document fails with
`[invalid-json]`; a non-object shape fails with `[invalid-registry-shape]`; and
a non-mapping `mcp_cli_servers` override fails with
`[invalid-managed-server-set]`. Inside the lock and before any full read, the
module rejects a registry larger than `mcp_cli_max_registry_bytes` (by default
1 MiB), so an unexpectedly large or credential-bearing file cannot consume
unbounded read and parse resources. Lock acquisition is bounded by
`mcp_cli_lock_timeout_seconds` (finite values from `0` through `60` seconds).
The transaction task has no task-level `no_log`: the module marks
`managed_servers` as `no_log` at its argument boundary, has no diff, and emits
only changed/new-or-existing metadata. This keeps invocation data redacted
while allowing bounded failure categories such as `[invalid-json]` and
`[lock-timeout]` to remain visible. The optional verbosity-one diagnostic is
enabled only with `mcp_cli_debug=true` and Ansible verbosity of at least one;
it reports only whether the registry changed, which managed names were
selected, and their installer providers. It must not render preserved registry
values, which may contain credentials. Its transaction telemetry is also
bounded and secret-safe: the diagnostic uses the fixed `lock=acquired` or
`lock=contended` outcomes for normal runs, or `lock=not-attempted` in module
check mode, and `merge=updated` or `merge=already-converged` outcomes, then
reports `lock_retries`, `lock_wait_ms`, `read_merge_write_ms`, and
`transaction_ms`. Alongside this opt-in Ansible diagnostic, the module emits
path-free start and finish spans beginning with
`trace=mcp-cli span=registry-transaction` and using fixed `operation`,
`lifecycle`, `outcome`, `lock`, `retry_count`, and `duration_ms` fields. Normal
spans use `lock=acquired|contended`; check-mode spans use `lock=not-attempted`.
Paths, URLs, server definitions, registry contents, and raw exception text
remain excluded.

The role creates the configuration directory with mode `0700` and writes both
the registry and lock with mode `0600`. Keep those permissions when changing
the transaction. An already-converged registry is not rewritten.

The playbook places `mcp_cli` after `node_packages`, `rust_crates`, and
`agent_tools`. Those roles provide the upstream CodeGraph package, the pinned
`mcp` CLI from the Rust/GitHub install, and the guarded launcher. Keep these
dependencies when changing `ansible/site.yml`; the registry role should not be
made responsible for installing any provider. The converged CodeGraph entry
must keep the absolute shared launcher path and `CODEGRAPH_ENGINE=1`
environment.

The Rocky 10 scenario at
`ansible/ansible_collections/df12/workstation/roles/mcp_cli/molecule/rocky10/`
is a stack scenario: its `converge.yml` runs `node_packages`, `rust_crates`,
`weave`, and `mcp_cli` in the site order. That order installs the Weave driver
before the `weave` role enrols it. Its `post_tasks` import `verify-weave.yml`,
which asserts the Weave migration and user-wide enrolment. Its `prepare.yml`
supplies fake Bun and Cargo tooling and seeds an operator-edited registry
containing an unmanaged server, an unrelated `serverAuth` key, and a stale
managed DeepWiki entry. It also provides shared fake `weave`/`weave-driver`
executables with a seeded `0.2.6` CLI / `0.3.6` driver version mismatch, the
legacy global attributes block in both its marked and markerless forms, an
operator-owned line naming another driver after Weave's, and `/tmp/weave-*` Git
repositories: one without attributes and two that bypass enrolment through
`.git/info/attributes` and `.gitattributes`. See the Weave deployment and
recovery guide (held in the site repository) for the details. Its `verify.yml`
asserts that unmanaged values survive, managed entries match exactly, both
commands run, the Cargo invocation uses the pinned `avelino/mcp` `v0.6.2` tag,
and the directory, registry, and lock remain private. It then runs two
controlled writers against the same lock and verifies that neither writer loses
the other's server or existing operator data. A second play removes the Weave
enrolment block by hand, reapplies the `weave` role and requires the block to
be restored exactly, then appends a `*.rs -merge` override and requires the
role's enrolment probe to fail. Its `collections.yml` requires
`containers.podman` pinned to `1.20.1` and the unpinned `community.general`,
which the `weave` role needs for its `community.general.git_config` calls;
Molecule installs both during dependency setup. The normal lifecycle also
covers syntax, idempotence, and cleanup. Run it through `make test-podman`,
which passes the worktree-specific `MOLECULE_INSTANCE_SUFFIX` and selected
container driver; do not treat a standalone role converge as a substitute for
this provider-and-registry coverage. The registry ownership decision is
recorded in `docs/adrs/adr-0005-structured-config-modules.md`.

## Module Utilities API

Module authors should use the shared helpers in `agent_config_common.py` rather
than reimplementing file, path, or registry handling inside individual modules.
The expected public helpers are:

- `log_operation`, for structured Ansible log messages at important decisions;
- `atomic_write_text`, for replacing UTF-8 text files without partial writes;
- `file_lock`, for an exclusive sibling `.lock` advisory lock around a
  configuration transaction;
- `module_file_lock`, for the same lock with module check-mode handling and
  failures reported through `fail_with_io_error`;
- `expand_path`, for normalizing user-provided paths before file access;
- `read_text`, for optional UTF-8 reads where missing files are acceptable;
- `fail_with_io_error`, for normalizing and raising consistent I/O errors;
- `write_text_if_changed`, for idempotent text writes with check-mode support;
- `import_tomlkit`, for obtaining a formatting-preserving TOML engine with a
  read-only check-mode fallback when `tomlkit` is absent;
- `load_toml_file`, for reading `load_toml_file(module, path)` as a
  `(document, removed_legacy_block)` tuple; an absent file yields an empty
  document and `False`, the obsolete `default` argument was removed, so callers
  seed defaults themselves, and the load is read-only, leaving mutation and
  persistence to the caller, for example `write_toml_if_changed`;
- `write_toml_if_changed`, for idempotent TOML writes that preserve `tomlkit`
  document formatting and render plain mappings deterministically;
- `unwrap_toml`, for converting a `tomlkit` document into plain,
  JSON-serializable data before returning it from a module;
- `manage_named_toml_entry`, for named registry entries in TOML tables; call
  `manage_named_toml_entry_locked` instead when the caller already holds the
  sibling lock across a multi-file transaction;
- `manage_named_json_entry`, for named registry entries in JSON objects;
- `manage_named_yaml_entry`, for named registry entries in YAML objects;
- `resolve_relative_config_file`, for Codex subagent `config_file` values;
- `resolve_scoped_config_path`, for user, project, and local config paths.

Use `pathlib.Path` for new path manipulation in module utility helpers. The
explicit `Path` operations make relative path handling, parent lookup, and
cross-platform path semantics easier to review than equivalent `os.path` chains.

### Collection helper boundaries

The agent-configs unit and doctest recipe enables pytest's
`consider_namespace_packages` option. This imports helpers through their native
collection package rather than as bare files, so relative helper imports
resolve consistently with Ansible. The setting is scoped to that recipe;
repository role contracts retain their existing import mode.

`agent_config_common.py` remains the compatibility facade for the established
agent configuration helper imports. Its implementations are grouped by
responsibility: `config_io`, `config_lock`, `config_lock_report`,
`config_module_lock`, `structured_transaction`, `config_types`,
`config_mapping`, `config_paths`, `config_toml_read`, `config_toml_render`,
`config_named_json`, `config_named_toml`, `config_named_yaml`, `config_yaml`,
`config_validators`, `config_hooks`, `config_hook_groups`, and
`config_markdown`. `config_lock` owns the sibling advisory lock,
`config_lock_report` its outcome and timing record, `config_module_lock` the
Ansible-module adapter and its lock telemetry, and `structured_transaction` the
shared absent-skip, lock, plan and publish sequence for the JSON and TOML
modules. This split gives related behaviour cohesive homes while leaving
individual module APIs and existing facade imports unchanged. New helpers
should stay within the narrow family that owns their shared contract. Internal
callers pass optional policies by keyword; `ChangeSet.note` requires
`changed=`, and removal and executable-validation helpers require explicit
keyword flags. The individual Ansible modules retain their existing arguments,
results, and check-mode behaviour.

`config_mapping.py` owns pure mapping transformations such as `clean_dict()`;
MCP schema builders import it directly and do not depend on the Markdown
adapter. `config_validators.py` owns shared, read-only shape checks.
`validate_root_mapping()` is the one all three named-entry managers call: JSON,
TOML, and YAML each reach it with their own document and a
`RootMappingLocation` naming the root key, path, and the two nouns the refusals
should use. A missing root is returned as `None`; the format-specific command
creates it only for a present-state update. The record keeps the string
parameters in named fields, as `NamedEntryLocation` does for the publication
that follows.

Typed selection options group resource identity or content with the options
inherited from each helper: for example, `name` for named JSON, TOML, and YAML
entries, `matcher` for hooks, `body` and `frontmatter` for Markdown resources,
and `user_path` for scoped paths. `config_hook_types.py` owns the hook option
types. The common facade preserves the established import names. Internal
callers supply the selection fields by keyword alongside the mutation options.

`key_paths.py` owns the escaped dotted-key parser shared by JSON and TOML
helpers. `toml_keys.py` retains its earlier import path by re-exporting that
parser, while its TOML-specific work stays with the `toml_file` module.
Optional structured-log metadata is passed as keyword fields. The
implementation omits unset `action` and `path` fields from the emitted
metadata. Internal callers pass `action` and `path` by keyword.

`file_mode.py` owns the argument, key, state, mode, publication, and result
contracts shared by `json_file` and `toml_file`; each caller retains parsing
and rendering. `ManagedFile` groups the log name, failure noun, and path;
`PlannedPublication` carries the change and rendered document. Keep format
serialization with its caller.

`skill_specs.py` owns per-CLI `SkillModuleSpec` declarations and builds schema
and front matter. `skill_resources.py` resolves directories, manages
`SKILL.md`, and reports skill results/logs. `resource_results.py` owns the
shared addressed fields and single-file Markdown result; the Markdown command
helper imports that boundary directly rather than depending on skill
orchestration. Each CLI supplies locations, managed keys, optional arguments,
and extra files; established exports preserve module imports.

For MCP resources, `mcp_server_params.py` declares transport-field tables for
schemas and payloads. `mcp_server_schema.py` builds schema and payload values
from those declarations and pure mapping policies, and holds the validators
those values are checked against. Each CLI supplies its transports, document
key, entry manager, and format-specific data, and keeps its own `main()` as the
boundary that translates a `ValueError` into an Ansible response. The former
`mcp_server_definition.py` facade was removed once every entry point had moved
to its CLI: it re-exported builders that no module imported, so it named a
module boundary without owning any behaviour.

`ConfigModule` describes the configuration helpers' structural boundary:
`check_mode` and a terminating `fail_json`. This permits the existing registry
proxy without coupling reusable helpers to a concrete Ansible implementation.
Logging is optional; diagnostic fields are serialized as supplied. Generic
dictionary filters retain their input value types; TOML serializers validate
their supported document shapes at runtime and keep `tomlkit` documents intact
so operator comments survive.

The concise implementation owners `claude_dom`, `codex_ops`, `hook_ops`, and
`file_backup` keep subagent, hook, and rollback responsibilities distinct. The
previous utility module names remain import facades for existing callers.
Registry helpers separate document validation, locking, transactions, and
shared result types.

The packaging collection owns `package_commands.py` for executable lookup and
process invocation shared by Bun and Cargo. These primitives were extracted
from the existing Bun helpers; their compatibility imports remain available.
`bun_common.py`, `bun_paths.py`, `bun_global_state.py`, `bun_global_report.py`,
`bun_trust.py`, `bun_trust_policy.py`, `bun_manifest_reads.py`,
`bun_manifest_state.py` and `bun_resolution.py` own Bun metadata, paths,
install state, and lifecycle trust for both collection entry points. The
`agent_configs` Bun utilities re-export those helpers. Packaging also owns
`uv_package_state.py` for uv queries, convergence, and structured result
logging; both uv modules delegate their complete operations to it. The public
command/helper imports remain available, while the unused private uv result
shim is retired. Keep shared package-manager behaviour in packaging and retain
`agent_configs` facades only for established import compatibility.

Packaging-specific helpers also include `cargo_package_metadata.py`, which
describes and parses Cargo install requests and installed-package metadata, and
`cargo_package_state.py`, which converges Cargo package state. The state helper
passes a `CompletedInstallation` value from successful command execution into
post-install verification, keeping the target, command, and captured output
together as one evidence record. The legacy `agent_configs` Cargo module
delegates execution, parsing, and convergence to those helpers while retaining
its registry-only Ansible options and version-query import. Its compatibility
adapter keeps entries with Git or local source annotations outside the legacy
query view; packaging's richer module continues to expose and compare that
source metadata. The command runner remains injectable for both adapters.
Shared agent TOML APIs stay in `config_toml_read.py`.

Three focused utilities keep module-owned contracts together while exposing
reuse only within those contracts:

- `model_ops.py` owns lookup and update behaviour for Factory
  Droid's `customModels` list. `factory_droid_model` re-exports the established
  helper names; reuse it only for that custom-model list shape.
- `goose_ops.py` builds goose Open Plugins hook documents, grouping
  validated hook commands by event and matcher. `goose_plugin` re-exports
  `build_hooks_document`; reuse it only for the same goose hook document
  contract.
- `codex_types.py` defines `CodexCliHookParams` and
  `CodexCliMcpServerParams` for the plain mappings accepted by Codex hook and
  MCP helpers. Their owning modules re-export these TypedDicts under the
  established names. Keep these shapes scoped to those Codex parameter
  contracts.

These boundaries separate reusable implementation from module entry points;
they do not expand the public Ansible APIs. The default Makefile Python paths
include both collection production trees and their full test roots for
formatting and linting. Typechecking keeps its explicit production-path scope,
including the selected `test_manage_custom_model_properties.py` and
`test_manage_named_json_entry_properties.py` property modules.

### Pure-helper boundary

The `df12.agent_configs` collection separates domain validation from the
Ansible framework so callers can test it with plain Python values. Pure
`validate_*`, `build_*`, and `resolve_*` helpers accept values or parameter
mappings; `main()` constructs `AnsibleModule`, calls the helpers, and
translates domain exceptions into module results. Typed parameter mappings are
declared per module and applied to `module.params` in `main()`. File and
command operations remain in side-effecting helpers.

Thirty-two of the collection's thirty-four module files follow this boundary.
`claude_code_subagent` relies on module-taking orchestrators for error
reporting, and `log_operation` is a thin wrapper with no domain rule to
extract. The packaging collection's three module files are counted separately:
its `bun_global` uses the pure resolver contract, while `cargo_binstall` and
`uv_tool` retain module-bound executable lookup. Installer modules preserve
their runtime-failure reports, including `rc`, `stdout`, `stderr`, and `cmd`.

Helpers raise `ValueError` for invalid operator input, such as a missing
description, unsupported transport, or unresolvable executable. Helpers that
inspect parsed documents may also raise `TypeError` when the document shape is
unusable. `main()` translates the exception types that can reach it and reports
the exception message. In `deepseek_tui_hook`, a `TypeError` from the TOML
boundary is caught around the operation that reads it. `mcp_cli_registry`
converts document `TypeError` and `ValueError` failures into `RegistryError`,
which `main()` catches. This keeps validation messages beside their rules and
lets unit tests exercise the helpers without Ansible fixtures. Failures from
side effects, such as command exit status or unreadable files, keep their
existing module reporting paths.

Shared examples include two executable-resolver contracts, both implemented in
`df12.packaging`; the `agent_configs` `binary_common` facade keeps the
established import path. "Pure" means independent of `AnsibleModule`, not of
the environment.

- `binary_common.resolve_binary(value)` calls `shutil.which` on the ambient
  `PATH` and returns an explicit executable path unchanged. On a miss it raises
  `ValueError("Could not find executable: <value>")`. The `agent_configs`
  `cargo_binstall` and `uv_tool` call it from `main()`; the `agent_configs` and
  packaging `bun_global` modules reach it through `bun_common` in
  `bun_global_state`, and only when work is needed.
- `package_commands.resolve_binary(module, value)` and
  `uv_package_state.resolve_binary(module, value)` call
  `module.get_bin_path(value, required=False)`, whose search also covers
  `/sbin`, `/usr/sbin`, and `/usr/local/sbin`. On a miss they call `fail_json`,
  which normally ends the module, or `fail_uv_tool` with
  `action="resolve_failed"` and `uv_path`; the `SystemExit(1)` backstop (inside
  `fail_uv_tool` for uv) runs only if that reporting returns. Packaging
  `cargo_binstall` and `uv_tool` keep these forms.

New code calls the pure resolver and translates `ValueError` to `fail_json` at
the entry point; the
[ADR 002 addendum](adrs/adr-0002-collection-boundary.md#addendum-executable-lookup-2026-11-25)
records why the installers keep the module-bound form.
[tests/test_binary_failure_fallback.py](../tests/test_binary_failure_fallback.py)
pins the Cargo backstop: a returning `fail_json` records
`{"msg": "Could not find executable: unavailable-binary"}` once, and the
resolver then exits with code 1. No test pins the uv backstop. The
`agent_configs`
[test_binary_resolution.py](../ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_binary_resolution.py)
and packaging
[test_uv_tool.py](../ansible/ansible_collections/df12/packaging/tests/unit/plugins/modules/test_uv_tool.py)
cover resolver success and failure messages, and `make test` collects them.

`mcp_common.validate_transport_params` checks shared MCP transport rules, with
each module supplying its supported transport set and message wording.
`frontmatter_common.needs_description` checks whether a present-state
definition has a non-empty description.

Subagent helpers follow the same boundary with a distinct orchestration
pattern. Validators, builders, and path resolvers in `claude_subagent_config`
and `codex_subagent_helpers` are pure and raise domain exceptions. The
`subagent_common` orchestrators take a module because they wrap those callbacks
with logging and failure reporting. `claude_code_subagent` relies on those
orchestrators for error reporting; `codex_cli_subagent.main()` calls pure
`codex_ops` helpers and translates their exceptions. `log_operation` keeps its
logic in `main()` because it has no separate domain rule to extract.

The `agent_tools` role installs helper executables from the cloned
`agent-helper-scripts` repository into `~/.local/bin`, including `get-pr`,
`get-project`, `markdownlint`, `mdformat-all`, and `notdeadyet`. That directory
must be created before any copy task writes those helpers, otherwise a fresh
managed host can fail before later roles have had a chance to create the
user-local binary path.

A path that more than one role manages has one mode, written in each writer: a
role reads only its own variables, so there is no shared default to read.
Skills directories and `notdeadyet` are `0700`. For the same reason
`agent_tools` and `sccache_user` each name the checkout they copy `notdeadyet`
from, and a site that moves it sets both. `tests/test_shared_path_modes.py`
runs the writers in every order and alone. `tests/test_helper_writers.py` reads
every role's tasks, through `tests/helper_writer_scan.py`, and fails when two
writers give one `~/.local/bin` name different modes, or when a destination it
cannot resolve is missing from its `UNRESOLVED` list.
`tests/test_shared_directory_modes.py` does the same for directories, such as
`~/.local/bin`, which many roles create with mode `0755`. A destination with an
unsettled part is reported when some text in that part could give
`<home>/.local/bin/<name>`, or that directory, where `<home>` is `~` or any
absolute directory (`tests/helper_writer_paths.py`). A `}}` inside a quoted
string does not end an expression; where a brace pair is still left over, all
from the first `{{` to the last `}}` is one part. A part stands for any text,
separators included, but is assumed never to produce `..`; and no home is
assumed to lie under `/boot`, `/dev`, `/etc`, `/proc`, `/run`, `/sys`, `/tmp`,
`/usr`, `/var/cache` or `/var/log`. So a temporary, and a literal path that
cannot lead there, stay quiet. Only a plain reference to the home directory is
read as `~`. A `.local/bin` outside such a home holds no helper. Both scans
drop doubled separators and `.` parts before comparing, but keep `..` as
written, so two spellings that differ by it are not matched. Both scans have
Hypothesis properties, over the spellings in
`tests/helper_writer_strategies.py`, beside their planted examples. Each
temporary directory a role registers is a path of its own; a name that one role
registers twice is left unresolved, because the scan does not follow the order
of a run. The change to `0700` has a
[migration note](migration-0.2.0-shared-path-modes.md).

This checkout supplies helper executables and `agents/subagents.yml`. The
per-agent `*_skill_repos` modules install configured repository skill packs
from bare caches under `~/.cache/agent-skills-git/<repo-slug>`. The role no
longer copies packs from the helper checkout's `skills/` directory.

The shared agent instructions (`ansible/site_files/agent-instructions.md`,
which the site passes to the role as `agent_tools_agent_instructions_src`) also
record the web-tool boundary for installed agents: `firecrawl-mcp` owns remote
browsing and search, while `agent-browser` and `css-view` provide rendered
functional and computed-style evidence for applications under development. Keep
these instructions aligned with the package and skill catalogues when changing
any of the three tools.

The same file carries the provisioned-system-tool reference. It lists only
tools the `ansible/site.yml` playbook installs, using the executable name where
it differs from the package or crate: `bubblewrap` provides `bwrap`, `iotop-c`
provides `iotop`, `fd-find` provides `fd`, `difftastic` provides `difft`, the
`git-delta` crate provides `delta`, and `ffmpeg-free` provides both `ffmpeg` and
`ffprobe`. It explains the managed `PATH` because `mbake` lands in
`~/.local/bin`, `checkmake` in `~/go/bin`, and the Rust crates in
`~/.cargo/bin`; it also scopes that `PATH` to Bash startup files and processes
that inherit it, telling agents to use `command -v` or the installed path when
a launcher does neither. The installed-instructions contract derives the
executable inventory from the role declarations, so removing a tool from a role
fails the test rather than leaving a stale claim. Five entries from the retired
project-template list are deliberately absent because no role installs them:
`gdb`, `ripgrep`, `ltrace`, `tree` and `nmap`; `lldb` is the provisioned native
debugger. Keep the list aligned with the `packages`, `uv_tools`, `rust_crates`,
`go_packages` and `shellcheck` roles, and record any new exception here rather
than repeating a blanket availability claim.

### Lody diagnostics and sysdoctor

The `df12.workstation.lody_diagnostics` role installs two sets of commands that
reach the owner's `~/.local/bin` by different routes.

The Lody session commands, `lody-session-tree` and `lody-session-report`, are
this repository's own snapshots in
`ansible/ansible_collections/df12/workstation/roles/lody_diagnostics/files`.
The role creates `~/.local/bin` and copies the two launchers with mode `0755`,
plus every private `lody_*` module in that directory with mode `0644`. It
preserves other files and has no package downloads, service handlers, or
authentication setup.

`sysdoctor`, `sysdoctor-buildlimits` and `sysdoctor-cargo-cache` are the
standalone tool in [leynos/sysdoctor](https://github.com/leynos/sysdoctor), and
the role installs them as a uv tool (ExecPlan `EP-M6b`). Their implementation,
tests, snapshot schemas and design notes live there: the tool's
[developers' guide](https://github.com/leynos/sysdoctor/blob/main/docs/developers-guide.md)
owns the probes, the build-limits and Cargo-cache companions, and the Lody
worker, log and archive reads. This repository keeps the role that installs the
tool, the sudoers rule that one of its probes needs, and the tests of both.

#### The sysdoctor install

`lody_diagnostics_sysdoctor_rev` is the one pin: the full 40-digit lower-case
commit of `lody_diagnostics_sysdoctor_repository` that uv installs. The role
asserts that shape before any task changes the host, because a branch, a tag or
an abbreviated SHA would move under the host and an upper-case SHA would never
match the receipt, so every run would reinstall. The role argument spec repeats
the default and `tests/test_lody_diagnostics_sysdoctor_install.py` holds the
two equal.

To adopt a newer release, change both defaults to the new commit, run
`make test`, and run the role. uv rebuilds the tool from that commit and the
next invocation runs the new code. The tool needs Python 3.14 or newer, so the
role pins the interpreter of its tool environment
(`lody_diagnostics_sysdoctor_python`) rather than leaving the choice to uv.

The role decides whether to install from uv's receipt, read with the read-only
`df12.packaging.uv_tool_receipt_info` module: the receipt must name the pinned
requirement and the interpreter, each of the three console scripts must be a
link into the tool's own environment, and each script must be an executable
file. A second run and check mode change nothing; a host that still has the
copied launchers has no receipt and upgrades on its first run. The install
passes `--force` so that uv replaces those copies, and uv does so only after
the new environment has built, so a failed install leaves the previous commands
working. Only then does the role remove the twenty-two loose `sysdoctor_*.py`
modules that earlier runs copied, by the explicit list in
`lody_diagnostics_sysdoctor_former_modules`; a test holds that list equal to
the set this repository used to install, and no wildcard is involved because
the Lody modules sit in the same directory.

uv fetches a Git requirement with the git client, so the role stops with the
remedy when a host needs an install and has no `git`. The role finds uv at
`<home>/.local/bin/uv`, where the `uv_tools` role places it.

`tests/test_lody_diagnostics_role.py` converges the role against a stand-in uv
(`tests/lody_diagnostics_fake_uv.py`) that reproduces the receipt and the
links, which covers the upgrade, idempotence, a failed install and a rejected
revision without a network. The `rocky10` Molecule scenario
(`make molecule-scenario-lody-diagnostics-rocky10`) repeats those cases with
the real uv and the real tool from GitHub, and also runs each installed
command's `--help` from `/` and the Lody commands. Its stand-in launchers exit
99, so a copy that survived cannot pass for the tool.

#### The Lody session commands

These snapshots preserve the working operator tools. They are standalone
standard-library Python commands, not Ansible modules or a shared library. Keep
their command names and installation paths stable when updating them.

Each command is a thin extensionless launcher that calls one private `main`,
and its work lives in command-private modules beside it. The modules import one
another by bare name, which is how the installed directory resolves them; they
are not a shared library, and no other command may import them. The helper sets
are:

- `lody-session-tree`: `lody_session_tree_procs` reads the process table,
  `lody_session_tree_labels` renders interpreter labels,
  `lody_session_tree_session` matches sessions and renders the tree,
  `lody_session_tree_lody` owns the offline metadata read,
  `lody_session_tree_transcript` dates the newest local activity, and
  `lody_session_tree_cli` owns the command line.
- `lody-session-report`: `lody_session_report_lody` owns the allowlisted Lody
  CLI reads and timestamp parsing, `lody_session_report_logs` reads retained
  logs, `lody_session_report_index` maintains the disposable SQLite index,
  `lody_session_report_turns` collects events, `lody_session_report_merge`
  reconstructs turns, `lody_session_report_history` reads visible history,
  `lody_session_report_evidence` derives pending and history evidence,
  `lody_session_report_classify` builds report rows,
  `lody_session_report_render` renders them, and `lody_session_report_cli` owns
  the command line.

`LODY_DIAGNOSTICS_PY` enrols both commands and every private module in Ruff,
both Pylint tiers, `ty` and Skylos. `tests/makefile_python_paths.py` holds the
shared path expectation, and `tests/test_makefile_typecheck.py` asserts the
collection check receives the Lody paths as well. A helper added to the role
must be added to the Make variable, the role's copy loop, and the expectation
together; the role contract enumerates the directory, so an uninstalled module
fails.

Only two modules import `subprocess`: `lody_session_tree_lody` and
`lody_session_report_lody`. Each validates its complete argument vector against
fixed Lody CLI operations before execution and carries a `# ruff: ignore[...]`
directive that cites issue #438. Remove those directives when Lody exposes its
reads through a library; until then, widening an allowlist is a reviewed
change, not an incidental edit.

The commands also carry pre-existing limits that the refactor deliberately
preserved: cancellation waits for in-flight CLI calls, transcript scans buffer
their input, the log checkpoint hashes only the prefix and boundary windows,
finish-only turn sightings order by first sighting, procfs evidence is bound to
a PID, and the Lody journal read has no boot boundary. Issue #442 tracks them
with their acceptance criteria; do not trade one of those contracts away as a
side effect of an unrelated change.

#### The CodeGraph journal permission

The installed `sysdoctor` queries the dedicated CodeGraph system engine, and
its activity probe reads the system journal with a fixed, non-interactive
`sudo -n -- /usr/bin/journalctl` command. The tool's repository pins that
command and documents it.

The engine's root entry point includes `codegraph_journal_access.yml` to
install a root-owned, mode-`0440` sudoers rule, validated with `visudo` before
replacement. Its exact argument match permits only the five-minute, 30-record
read that the tool documents; a change to those bounds must update the tool and
the policy together, and the tool's pin in the role defaults follows. It is
revoked on engine-management hand-off.
`tests/test_agent_tools_codegraph_journal_policy.py` pins the rendered rule to
the documented command, so a drift on this side fails here; the CodeGraph
Molecule scenario executes the permitted read as its non-root owner and
verifies that broader journal reads and service control are denied. Its final
hand-off phase executes the production root entry point with engine management
disabled, then proves that the policy and its permission are gone.

Rootless container backends can prevent PAM's `unix_chkpwd` helper from reading
shadow entries during sudo's account phase. The disposable CodeGraph fixture
replaces only that phase with `pam_permit`, preserving the vendor
authentication, password and session stacks. Sudo still enforces the real
argument-specific policy and the denied-command checks. This preparation is
confined to the test container.

The local role test executes the production role in an isolated temporary home,
verifies the installed bytes and modes of every launcher and private module,
preserves an unrelated command, and checks that a second convergence reports no
changes. It then runs each launcher's `--help` from an unrelated directory
without `PYTHONPATH`, so an installed layout that cannot import its helpers
fails. It does not inspect live sessions, use a real systemd manager, or
require containers or network access, and the help run starts no diagnostic
probes.

The report's SQLite index is private, disposable XDG cache state. It records
file identity, size, nanosecond modification time, complete-line offset and a
small prefix/boundary checksum. Plain append-only logs can resume at the saved
offset; changed archives and rewritten files are reindexed. Parser/schema
changes must increment `CACHE_VERSION`. The cache ingests every session's
pertinent events, then filters the current inventory when reconstructing turns.
It retains cross-file starts/errors/finishes and preserves turn identity so a
late old completion cannot override a newer turn.

Parsing happens outside SQLite write transactions. WAL readers and bounded lock
waits support concurrent reports; a concurrently changed index or failed cache
falls back to fresh log scans. Entries whose source files disappear are
removed, preserving the report's retained-log evidence policy. The hermetic CLI
tests cover cached selection, append/partial-line handling, source changes,
rotation, lock contention, corruption and explicit cache bypass.

### Agent GitHub client and authentication contract

The shared instructions define the GitHub authentication contract for agents.
Use `/usr/bin/gh` for API operations and `/usr/bin/git` for remote Git
operations, bypassing Lody's credential routing. The API identity check
captures the login returned by `gh api user --jq .login` and rejects it unless
it matches the requested account (the owner's GitHub account by default);
`subprocess.run(check=True)` also retains failures for unsuccessful commands.
Before a push, verify the requested account with
`/usr/bin/ssh -T git@github.com` and pin Git's transport to that same
executable with `GIT_SSH_COMMAND=/usr/bin/ssh`.

After pushing to an explicit SSH URL, refresh the local tracking ref with
`git fetch URL "+refs/heads/BRANCH:refs/remotes/origin/BRANCH"`, using
`/usr/bin/git` and the pinned SSH transport. An explicit-URL push leaves that
ref stale; a plain `git fetch URL BRANCH` updates only `FETCH_HEAD`. Retain the
leading `+` so rebases and amended pushes can refresh the tracking ref. Confirm
the remote head with `git ls-remote URL refs/heads/BRANCH` and compare it with
`git rev-parse HEAD` before reporting the push.

Refreshing the ref does not establish an upstream. If the pushed branch has
none, or `git push -u URL` stored a raw URL in `branch.<name>.remote`, run
`/usr/bin/git branch --set-upstream-to=origin/BRANCH` after fetching, while on
the pushed local branch. `BRANCH` names the remote branch and may differ from
the local name. This sets the named remote and merge ref so `@{upstream}`
comparisons and stop hooks use the refreshed `origin` tracking ref. The
[users' guide](users-guide.md#agent-github-authentication) supplies the
complete SSH command examples.

Build each command environment without changing global Git configuration or
printing credential values: remove every `GIT_CONFIG_*` variable and `GH_TOKEN`,
`GITHUB_TOKEN`, `BASH_ENV`, `GIT_SSH`, and `GIT_SSH_COMMAND`, then remove
`~/.lody` and its descendants from `PATH`. Set `GIT_SSH_COMMAND=/usr/bin/ssh`
in the resulting environment so inherited SSH selectors and repository or global
`core.sshCommand` settings cannot redirect the push. Lody credential routing
may select a different client or account than the one verified for the
operation. Command-scoped standard clients and the pinned SSH executable avoid
that mismatch while preserving shared daemon sessions. The Lody daemon is
managed by the systemd user service `lody-daemon.service`; agents must not
change its configuration, manage the service, or signal its processes without
explicit user permission. See the
[users' guide's agent GitHub authentication section](users-guide.md#agent-github-authentication)
for the operator-facing procedure.

### Agent tools role defaults

The role keeps source policy and host eligibility in defaults and tasks while
delegating repository operations to the per-agent modules:

- `agent_tools_repos` and `agent_tools_public_repositories` contain only the
  `agent-helper-scripts` checkout. The role uses it for helper executables and
  `agents/subagents.yml`; `agent_tools_clone_remote_repos` gates only this
  clone. Existing skill clones under `~/git` are left on disk and no longer
  updated.
- `agent_tools_skill_repositories` is empty by default: the role chooses no
  skill packs for its caller. The site assigns it in
  `ansible/group_vars/all/agent_tools.yml`, where it supplies six repository
  entries to agents unless an entry overrides them with `skill_repositories`.
  Five moving sources request `main`; agent-browser requests the release tag
  derived from `dev_env_agent_browser_version`, includes only `agent-browser`,
  and uses `refresh: missing`.
- DeepSeek-TUI gets a separate repository list, browser-only at the site and
  empty by default. Its role task still creates `~/.deepseek/skills` with mode
  `0700`; do not broaden its repository publication scope while changing the
  shared agent catalogue.
- `agent_tools_skill_cache_max_age` defaults to 300 seconds and
  `agent_tools_skill_conflict` defaults to `adopt`. The repository modules'
  standalone defaults remain zero seconds and `fail`. A per-agent override
  changes only that agent's repository list.
- `agent_tools_retired_skills` and `agent_tools_report_untracked_skills` are
  empty and `false` by default. Either one includes `tasks/retired_skills.yml`
  after the repository modules, so that each manifest is current before
  `retired_skill_packs` reads it. The module takes the publication lock only to
  remove something, and identifies a retired pack by its name and Git tree ID,
  never by name alone.
- `agent_tools_run_runtime_config`, `agent_tools_configure_codex_features`,
  `agent_tools_install_context_pack`, and
  `agent_tools_configure_factory_droid_runtime` continue to gate their
  unrelated runtime configuration surfaces.
- `agent_tools_install_context_pack` defaults to `true` and performs a
  networked installation of the pinned `context_pack` helper. Its download uses
  the role's bounded timeout, retry and delay settings; isolated fixtures
  disable it when they do not exercise that installer.
- `agent_tools_configure_factory_droid_runtime` combines with the site request
  flags `agent_tools_install_droid` and `agent_tools_enable_droid_server`,
  which the site maps from `dev_env_install_droid` and
  `dev_env_enable_droid_server`. Server mode implies local Droid setup because
  the daemon uses the same CLI, skills, MCPs, hooks and model configuration.
- User-systemd tasks reuse `agent_tools_systemd_user_environment`, which
  supplies `XDG_RUNTIME_DIR` and `DBUS_SESSION_BUS_ADDRESS` from the gathered
  user UID. Keep that role-local mapping for user-systemd calls and direct
  `systemctl --user` probes.

Codex and goose share `~/.agents/skills`. The role declares them as coordinated
owners only when both are eligible, their destination strings match after
`normpath`, and their effective repository lists are identical. Different
source selections are not treated as shared ownership. The role does not
normalize URLs for this consent check; the collection owns URL normalization
and real-path destination locks. Catalogue `enabled` and `copy_allowed` guards
remain the eligibility policy; the Cursor check-mode guard and Factory Droid
site/runtime flags stay in their precomputed defaults. The role contract tests
assert six fixed module entrypoints and that task count does not scale with the
number of repository packs; they also guard against returning to role-level
`find` and per-skill copy tasks.

The Rocky 10 Molecule scenario uses four Python helpers:
`fixture_git_support.py` contains shared fixture data and environment setup;
`fixture_git_runner.py` runs Git commands; `fixture_git_repositories.py` builds
the repositories; and `verify_skill_git_fixtures.py` performs read-only
verification. `prepare.yml` stages all four under
`~/.cache/agent-tools-molecule` with mode `0700`, then builds and commits the
local Git repositories:

```shell
/usr/bin/python3 ~/.cache/agent-tools-molecule/fixture_git_repositories.py build ~/git
```

After `converge.yml` installs the packs from their `file://` URLs, `verify.yml`
runs the verifier as a read-only check:

```shell
/usr/bin/python3 ~/.cache/agent-tools-molecule/verify_skill_git_fixtures.py verify ~/git
```

The repositories exercise both `skills/` and `skill/` layouts, nested
supporting files, binary files, executable files, and a `v0.34.0` browser tag
with a sibling pack. `converge.yml` supplies `file://` URLs and a browser-only
DeepSeek list. The verifier checks private cache entries, native manifests,
owners, exact pack contents and modes, and exclusion of the browser sibling.
The fixture keeps the pre-staged helper checkout and disables its remote clone
while module Git fetches use local repositories. The role contract tests are in
`tests/test_agent_tools_role_guards.py` and
`tests/test_agent_tools_product_loop.py`; module fixtures and unit-test files
are listed below.

The verifier also confirms the layout that publication must leave behind. A
single `df12.agent_configs.skill_layout_info` call observes every expected
skill directory and `SKILL.md` marker for the four shared agent roots and
DeepSeek's individually managed list. Keep the matrix in the scenario variables
(`verify_skill_layout_groups`) and assert over the returned `targets`; do not
reintroduce per-target `stat` loops, because each target costs one remote
module execution. The module uses `lstat`, so a symlinked directory or marker
is reported as a symlink rather than satisfying an existence or type check, and
it reports `changed: false` in normal and check mode. The marker probe is
anchored to an `O_PATH|O_DIRECTORY|O_NOFOLLOW` descriptor for the directory it
has just observed, so a skill directory swapped for a symlink between the two
probes is reported as an observation error rather than resolving another tree's
marker, while a directory that grants search but not read still has its marker
classified. `skill_layout_info` proves layout only;
`verify_skill_git_fixtures.py` remains the exact-bytes, modes, provenance and
manifest oracle for the Git fixture packs, and it does not cover DeepSeek's
individually managed skills. The wiring and behavioural contracts for this call
live in `tests/test_agent_tools_skill_layout_verify_wiring.py` and
`tests/test_agent_tools_skill_layout_verify_behaviour.py`.

#### Skill layout observation utilities

The module is a thin Ansible boundary over three `module_utils`. Each one owns
one concern, and the layers only pass validated groups and observations
downwards.

| Module                        | Public surface                                                                    | Concern                                                                        |
| ----------------------------- | --------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `skill_layout_request.py`     | `validate_groups`, `SkillGroup`, `SkillLayoutRequestError`                        | Untrusted request to immutable groups; indexed rejection of malformed input.   |
| `skill_layout_observation.py` | `observe_path`, `observe_marker`, `MARKER_NAME`, `DIRECTORY_FLAGS`, `Observation` | One `lstat` question per path, with no content read, hash, lock or follow.     |
| `skill_layout_matrix.py`      | `observe_groups`                                                                  | Request-order iteration, request/result correlation, state counts, `complete`. |

`validate_groups` expands `~`, requires an absolute root, rejects a root or
skill name carrying a NUL before any filesystem call, and returns `SkillGroup`
records in caller order. `observe_path` asks whether a path exists and what
`lstat` reports it to be, so a symlink or dangling link never satisfies a
directory or marker check; `observe_marker` anchors `SKILL.md` to the
`O_PATH|O_DIRECTORY|O_NOFOLLOW` descriptor of the directory `observe_groups`
has just observed. `observe_groups` preserves input order, emits one flat
target per requested skill, and counts root, directory and marker states so a
playbook can assert over `targets` without re-reading the filesystem.

These utilities are internal to the collection. `skill_layout_info` is the only
supported entry point for role verifiers; do not import the module utilities
from a role, playbook or another collection, and do not add publication,
hashing or caching behaviour to them. The request layer owns validation, the
observation layer owns `lstat` semantics, and the matrix layer owns correlation
and summary; keep those boundaries when extending any of them.

Lody service management follows a precomputed-guard rule. The
`agent_tools_lody_auth_token_available` fact is calculated once before the
service branch and reused by its diagnostic, enabled-service block, and login
guard. When `agent_tools_enable_lody` (mapped from `dev_env_enable_lody`) is
true but the host token is empty, the role skips login, start and restart work
and leaves a running daemon untouched. When `agent_tools_enable_lody` is false,
it takes the explicit disable path and stops `lody-daemon.service` if the unit
file exists.

#### Lody daemon supervisor

The install task for `lody-daemon.service` sets
`ExecStart=%h/.bun/bin/lody daemon-runner`, not `lody start`. Keep it that way:
Lody restarts a worker that stays over its Loro WebAssembly budget only when a
supervisor started it. The decision, the runner contract checked against
`lody@0.119.0`, and the stop, restart and heap-cap reasoning are in
[ADR 0024](adrs/adr-0024-lody-daemon-runner-supervision.md).
`tests/test_agent_tools_lody_unit_contract.py` pins the rendered unit, and the
`rocky10-codegraph-daemon` Molecule scenario runs a stand-in runner and worker
(`files/fake-lody.sh`) to assert the process shape, the worker's supervision
environment and a clean stop.

`MainPID` is the runner, so code that measures the Lody process must resolve
the worker. `sysdoctor` does this: a `MainPID` whose command line carries
`daemon-runner` is a runner, and its worker is the single direct child whose
command line ends in `start`. Zero or several candidates yield an unavailable
row rather than a guess. The runner pipes the worker's console output, so the
journal probe (`_PID=<MainPID>`) applies only to a directly launched worker; in
the runner shape readings come from `~/.lody/logs` lines newer than the
worker's procfs start time. Lody rotates the live log mid-day, so `sysdoctor`
also reads the recent archives; how it bounds and reports those reads is
documented in the tool's repository.

Discarded content is a third state, distinct from a failed read. Both
`gzip_tail` and `log_chunk` report when they dropped older content, and
`LogText.truncated` counts such logs. When a cut scan leaves no reading, the
row says "No [event-loop] reading in the newest N MiB of Lody's logs; earlier
content was not scanned" instead of "No [event-loop] reading … yet". A
surviving reading stays visible with an "Incomplete scan" note. A complete
quiet scan still says the worker has logged nothing yet.

#### Lody daemon task limit

The authenticated Lody service branch manages
`agent_tools_lody_daemon_tasks_max` (default `16384`) in the separate drop-in
`~/.config/systemd/user/lody-daemon.service.d/zz-agent-tools-tasks-max.conf`.
Keep this resource setting out of the main service unit so a limit change can
be applied by reloading the user manager without restarting the daemon. The
`zz-` prefix gives the Ansible-owned file precedence over the usual
`override.conf`, while preserving sibling drop-ins and their unrelated resource
settings. An empty string removes only the managed file and opts out of managing
`TasksMax`.

Validate the configured value before writing files: accept a positive integer,
`infinity`, or an empty string. For a non-empty value, query systemd after the
reload and enable steps and compare its effective `TasksMax` with the requested
value. Include `DropInPaths` in a failure diagnostic so an operator can
identify a later-sorting or higher-priority assignment. Tell the operator to
remove or rename only the conflicting `TasksMax=` assignment; never rewrite
`override.conf` or expose the authentication token. Skip the effective-value
query in check mode and when the setting is empty.

Register installation and removal results separately, then include either
drop-in change in the user-manager daemon-reload condition only. A skipped
installation task must not overwrite the removal result. The drop-in change
must not feed the existing login, restart, or start conditions. A reload reads
the persistent unit configuration; it does not claim to migrate the cgroup
limit of an already-running service. The new assignment is available on a
subsequent service start. The higher process and thread limit does not raise
CPU quotas or prove or fix a possible subprocess lifecycle leak.

The Lody behaviour suite uses the fake `lody` executable and fake `systemctl` in
`tests/test_agent_tools_service_utils.py`. It loads the role's
`lody_daemon.yml` task entry point so these checks do not rerun unrelated agent
installations. The fake derives `TasksMax` and `DropInPaths` from the isolated
unit and drop-in files, allowing tests to cover rendering, opt-out removal,
conflicts, idempotency, and reload-only lifecycle decisions without a live user
manager.

### Git attribute observation module

`df12.agent_configs.git_attribute_info` is the collection's read-only Git
attribute observer. It accepts `queries`, each naming an absolute repository,
relative paths and attribute names, and returns one observation per requested
path and attribute with the caller's `id`. The implementation is split so each
part can be reviewed on its own:

- `git_attributes.py` validates request shapes, rejects repeated identities and
  coalesces compatible queries into one group per repository and attribute
  vector.
- `git_attribute_protocol.py` builds the `git check-attr --stdin -z` argument
  vector and the NUL-delimited path list that travels on standard input, parses
  Git's path-major, attribute-minor NUL-delimited records strictly, and
  correlates every result with its request. A truncated, reordered or
  undecodable answer raises instead of degrading to `unspecified`. Paths are
  kept out of the vector so a batch cannot outgrow the operating system's
  argument limit.
- `git_attribute_process.py` owns the process boundary: it copies the
  caller's environment, removing only the variables that would redirect
  `git -C`, runs one fixed argument vector per group through `subprocess.run`
  with `capture_output=True` and no shell, brackets each process with a bounded
  `trace=ansible span=git-attribute-info` start and finish event on standard
  error, and turns a launch failure into one typed error. `subprocess.run`
  drains both output pipes while it writes standard input; Ansible's
  `run_command` writes the whole payload first and deadlocks once a batch
  exceeds a pipe buffer, which is why the module does not use it. The boundary
  takes its executor as a parameter, so tests inject a fake instead of patching
  the shared `subprocess` module.
- `git_attribute_info.py` owns the Ansible boundary: it resolves `git` on the
  managed host, asks Git once per repository for its effective work-tree root
  (`git rev-parse --show-toplevel`), rejects a repository that Git resolves
  somewhere else, and fails the task with an actionable message on a missing
  executable, a non-zero exit or malformed output. The root check keeps a
  `core.worktree` redirect from making another directory's attributes look like
  this repository's answer. Every span names its operation, outcome and
  duration, and never the repository path or Git's output.

The module reports `changed: false` in normal and check mode, never parses
`.gitattributes`, and never builds a shell string; Git resolves the system,
global, per-directory, repository and `.git/info/attributes` precedence. Paths
must be relative and free of NUL bytes, and attribute names must be valid. One
path may appear under two attribute vectors in separate groups, but not twice
in the same group, because that result would be ambiguous. Validate the module
documentation with `ansible-doc --json df12.agent_configs.git_attribute_info`.

`query_environment` copies the environment and sets aside the three inherited
variables that select another repository despite `git -C`: `GIT_DIR`,
`GIT_WORK_TREE` and `GIT_COMMON_DIR`. Every other Git setting is preserved,
including `GIT_INDEX_FILE`, `GIT_ATTR_SOURCE` and the effective user's
configuration. Those variables do not name a different repository; they change
how Git resolves the named repository's attributes. Git falls back to the index
when the work tree holds no attributes file, and an inherited attribute source
overrides the work tree, so the module honours both rather than reporting a
result Git would not give in the caller's environment.

The observer lives in `df12.agent_configs` rather than a new Git collection
because it exists to verify agent-configuration roles, and
[ADR 002](adrs/adr-0002-collection-boundary.md) keeps reusable
agent-configuration modules in that collection; a separate collection would
split the verifier from the role contract it serves. It is also independent of
the Weave legacy-cleanup module, whose mutating interface is reviewed on its
own. The
[ADR 002 addendum on the observer](adrs/adr-0002-collection-boundary.md#addendum-git-attribute-observer-2026-11-13)
records that placement decision and what would have to change for it to move.

Git 1.8.5 is the minimum supported version: it is the first release that honours
`-z` on `check-attr` input as well as output and provides `git -C`, so both
interfaces the module relies on exist from that release.

The mcp_cli Rocky 10 scenario uses the module to compare all sixteen Weave
enrolment cases in one invocation, keeping the expected observations in the
play rather than deriving them from the observer.
`tests/test_mcp_cli_weave_observer.py` pins that contract.

### Repository skill module API

The collection provides six thin repository adapters backed by shared
`module_utils`. They are separate APIs from the existing content-based
`*_skill` modules: repository modules resolve a Git source and publish every
selected file in a pack, while individual-skill modules continue to accept
content. The `agent_tools` role calls one repository module for each eligible
agent and retains host policy and source selection.
[ADR 014](adrs/adr-0014-repository-skill-packs.md) records the collection
boundary and shared ownership contract.

| Module                      | User directory       | Project directory |
| --------------------------- | -------------------- | ----------------- |
| `codex_cli_skill_repos`     | `~/.agents/skills`   | `.agents/skills`  |
| `claude_code_skill_repos`   | `~/.claude/skills`   | `.claude/skills`  |
| `cursor_cli_skill_repos`    | `~/.cursor/skills`   | `.cursor/skills`  |
| `goose_skill_repos`         | `~/.agents/skills`   | `.agents/skills`  |
| `factory_droid_skill_repos` | `~/.factory/skills`  | `.factory/skills` |
| `deepseek_tui_skill_repos`  | `~/.deepseek/skills` | `.agents/skills`  |

The adapters share option and notes metadata through the
`df12.agent_configs.skill_repos` documentation fragment in
`plugins/doc_fragments/skill_repos.py` (`ModuleDocFragment`). Keep common
descriptions in that fragment once. Each adapter retains its native root
description and agent-specific default `owner`. Validate the expanded
documentation with `ansible-doc --json` for all six adapters. Ansible loads the
fragment class and its `DOCUMENTATION` dynamically; narrow typed Skylos
entrypoint rules record this verified loader boundary.

Each adapter accepts `repositories` as a required list of URL strings or
mappings. A mapping accepts `url`, `version` (default `HEAD`), optional
`include` pack names, and `refresh` (`always` by default or `missing`).
Conflicting versions for one normalized URL are rejected. Common options are:

- `state`: `present` converges the selected packs; `absent` releases that
  owner's packs and removes only those with no owners remaining.
- `scope`, `project_dir` and `path`: choose the native destination. Explicit
  `path` takes precedence over the user or project roots above.
- `cache_dir` and `cache_max_age`: override the cache root and fetch reuse
  window in seconds. The default cache is `~/.cache/agent-skills-git`, expanded
  for the managed user; `cache_max_age` defaults to zero seconds.
- `owner`: override the manifest owner ID. Each adapter defaults to its agent
  ID (`codex`, `claude`, `cursor`, `goose`, `factory_droid` or `deepseek_tui`).
- `coordinated_owners`: name co-owners that have been verified to request the
  same repository list. This permits their shared pack provenance to advance
  together when a release changes; undeclared co-owners keep independent
  conflicting-content protection.
- `conflict`: `fail` (default) rejects an unmanaged pack collision;
  `adopt` records the colliding pack as managed and replaces it when its files
  differ from the selected source. Neither policy claims unrelated skill
  directories.

`skill_repository_module.py` holds the common Ansible argument/result boundary
and delegates to `manage_skill_repository_packs` in `skill_pack_publish.py`.
The shared utilities divide responsibilities among URL/ref normalization
(`skill_repo_sources.py`), bare-cache and Git operations
(`skill_repo_cache.py`), Git-tree validation (`skill_pack_discovery.py`),
installed-file fingerprints and destination-path validation
(`skill_pack_inventory.py`), ownership planning (`skill_pack_manifest.py`), and
lock acquisition (`file_lock.py`, reusing the registry lock policy). This
boundary belongs in the collection because the cache, tree and publication
rules are independent of a particular host inventory; enablement and source
selection remain role policy.

Publication and retirement read an installed pack through the same
`installed_files` function in `skill_pack_inventory.py`. It raises `OSError` on
any traversal or read failure, because a directory that cannot be listed must
never pass for an empty one. Publication then fails and leaves the pack
unchanged; retirement keeps the pack and reports it as `unreadable`.

Retirement of unmanaged packs is a second boundary beside publication.
`retired_skill_packs` delegates to `skill_retirement.py`, which identifies a
pack by `pack_tree_id` in `skill_pack_inventory.py`. `kept_reason` decides from
a frozen `PackFacts` value alone; only the probe that builds that value reads
the disk.

`pack_tree_id` computes the Git tree object ID from the installed files, under
these rules:

- A regular file is recorded as `100755` when its owner may execute it and as
  `100644` otherwise. Other permission differences are ignored, as Git ignores
  them, although publication still treats them as drift.
- A symbolic link inside the pack is recorded as `120000` with its target text,
  and is never followed.
- The result is `None` when the pack directory is itself a link or is not a
  directory, or when it holds anything that Git does not record, such as an
  empty directory or a named pipe.

The lock order is:

1. survey without any lock, writing nothing;
2. if something is to be removed, outside check mode, take
   `destination_lock`, the same per-root lock that publication holds;
3. survey again under the lock, then move each pack aside, check it once more
   and delete it or put it back.

Retirement holds no other lock while it holds that one, so it cannot deadlock
with publication.

`CacheRefreshPolicy` pairs fetch freshness with an injectable wall clock inside
`skill_repo_cache.py`; it is limited to repository refresh decisions and fetch
timestamps. The resolver still accepts an integer as its fourth argument, so
existing callers and the Ansible `cache_max_age` option remain compatible.
Tests pass a policy with a fixed clock to cover exact expiry and clock skew
without changing the managed host clock. The managed-host command protocol
lives with transport policy in `skill_repo_transport.py`; the cache retains a
type-only import for its internal annotations. The inventory utility owns
read-only destination-path validation; publication retains filesystem mutation
and rollback.

`skill_pack_materialize.py` writes already validated pack bytes, executable
modes and links into private staging; it is limited to repository publication
and does not change the individual-skill writers. The private
`_PublicationTransaction` owns temporary directories, rename history, rollback
and cleanup. Publication stages every replacement before swapping packs and
writes the manifest last. Expected filesystem and Git repository failures
retain their original exception object and message; safe recovery notes
describe secondary failures and known retained paths.
`test_skill_publication_faults.py` supplies scoped fault hooks and diagnostic
assertions for rollback, cleanup and blob-read tests; it patches the publisher
namespace rather than the global filesystem library.

The managed user's default cache is
`~/.cache/agent-skills-git/<sanitized-basename>-<sha256-prefix>`. The suffix is
the first twelve hexadecimal characters of SHA-256 over the normalized URL.
Normalization strips user information, trailing `/` and `.git`, and lowercases
the scheme and host. Thus equal basenames from different URLs receive separate
cache directories. Git is required on the managed host. The selected cache root
and lock root must be real directories owned by the effective managed user with
mode exactly `0700`. Existing paths that fail validation are rejected,
including in check mode; the module never changes their ownership or mode. Only
newly created directories receive mode `0700`, so use a dedicated private
directory for a `cache_dir` override. The shared `skill_cache_directory.py`
utility owns this validation and creation policy; `skill_repo_cache.py`
re-exports its cache-directory helper for compatibility. Reuse this policy for
Git caches and mutex roots, not native skills destinations. Cache refs and the
real destination path are locked separately. Authenticated transport URLs are
kept only in memory; the bare repository origin, manifest, errors and returned
identities use the credential-free normalized source.

The scoped transport implementation lives in
`skill_repo_transport.py::prepare_transport`; cache fetches and check-mode
`git ls-remote` use the same policy. Its typed `read_config` callback accepts
Git config argument lists and an optional child environment for read-only local
Git queries. These queries do not add remote Ansible module invocations or
network operations. For HTTP(S), the helper removes user information from Git's
argument vector while preserving the permitted host, port and path, including a
`.git` suffix. A URL with an explicit password field gets an HTTP Basic header
through indexed `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_n`, and
`GIT_CONFIG_VALUE_n` child-environment entries scoped to that URL.
Percent-encoded credential components are decoded to their URL octets and
encoded as Basic credentials without text normalization. A username-only URL
instead sets the scoped credential username and preserves credential-helper
lookup.

The helper follows Git's URL-match acceptance order across the effective
`http.extraHeader` entries, preserving non-Authorization headers and
empty-header resets while replacing Authorization with the scoped Basic header.
Existing runtime Git-config environment pairs are retained; the helper neither
writes global configuration nor persists credentials to disk. Processes running
as the managed user can still access their environment, so this boundary
prevents argv and disk exposure rather than isolating credentials from the same
user.

HTTP(S) transfers use Git's low-speed guard at 1,000 bytes per second for 60
seconds. SSH keeps the operator-selected executable and identity or host-policy
arguments, accepts literal OpenSSH argument lists (including quoted literal
paths and proxy values), and rejects shell operators, expansions and wrapper
commands before rewriting. It adds non-interactive batch mode with a 30-second
connection timeout. That timeout bounds connection establishment only, not the
full fetch. SSH password user information is rejected; username identity is
preserved. The helper does not expand URL syntax: query strings, fragments and
SCP-style addresses remain unsupported.

Each requested version has a private ref at
`refs/agent-skills/<sha256(version)>`. Fetches use `--depth 1 --no-tags`,
retain previously fetched release refs, and record successful fetch times in
`agent-skills-fetch.json` inside the bare repository. `--no-write-fetch-head`
and disabled reflogs prevent transport credentials from entering Git metadata.
Repository locks live at `<cache_dir>/locks/repo-<repo-slug>.lock`; publication
uses `~/.cache/agent-skills-git/locks/destination-<sha256(real path)>.lock` for
the managed user, independently of `cache_dir`. Agents using different
repository caches still serialize writes to a shared destination. Bare cache
initialization runs in a private sibling directory and renames the complete
repository, including its origin, into the final slug path. Failed
initialization leaves the final path absent so the next run can retry.

Real Git fixture helpers resolve Git from a PATH with Lody routing entries
removed. They isolate subprocesses from inherited Git configuration, global and
system settings, signing and hooks; explicit `environ_update` values are
applied after that isolation. Keep this environment boundary inside the Git
fixture helper rather than altering the developer's host configuration.

Discovery requires exactly one root-level `skills/` or `skill/` tree with at
least one immediate child directory containing `SKILL.md`. Non-pack children
are returned in `ignored`. Both roots, neither root, no packs, unknown
includes, duplicate selected names, unsafe pack names, escaping symlinks and
Git submodule entries (gitlinks) fail before publication. Accepted blobs are
materialized as bytes, nested files and executable modes are preserved, and
symlinks must resolve within their pack.

The `.agent-skills-git.json` file inside each destination is the ownership
boundary. It records normalized source, requested version, commit, file blob
IDs and modes, plus owner selections. Pack comparison detects edits, extra
files and mode drift. Regular files are materialized with Git's executable bit
as `0644` or `0755`; local permission changes count as drift. The engine does
not change the mode of an existing skills-root directory. Changed packs are
staged beside the destination and swapped with rollback; the manifest is
written last. Replacement prunes stale files from managed packs, while
unrelated operator skills remain untouched. A co-owner requesting different
content fails unless that owner was explicitly listed in `coordinated_owners`;
`conflict: adopt` does not override another owner's selection. Codex and goose
therefore can share `~/.agents/skills` without dropping a pack when either
owner releases it.

For `refresh: always`, a successful fetch is reused only within
`cache_max_age`; with the default zero age, moving refs are checked on each run.
`refresh: missing` fetches only a missing ref, and an already cached full
commit ID needs no fetch. In check mode no cache or destination writes occur.
An uncached remote selection uses `git ls-remote` to report the commit and
returns deferred pack discovery, because its tree is not available locally.

For validation, tests under
`ansible/ansible_collections/df12/agent_configs/tests/unit/` cover cache
refresh and initialization, both layouts and invalid trees, publication drift
and rollback, owner release, adoption, check mode, process locking, and each
adapter through the repository's Ansible module harness. The main test files are
`test_skill_repo_cache.py`, `test_skill_pack_discovery.py`,
`test_skill_pack_publish.py`, `test_skill_pack_publish_rollback.py`,
`test_skill_repository_process_locks.py`, `test_agent_skill_repos_modules.py`,
and `test_skill_repos_coordination.py`. Retirement is covered by
`test_retired_skill_packs.py`, `test_retired_skill_pack_safety.py`,
`test_retired_skill_pack_query.py`, `test_retired_skill_pack_races.py`,
`test_retired_skill_pack_trees.py`, `test_skill_retirement_policy.py` and, for
the role wiring, `tests/test_agent_tools_retired_skills_behaviour.py`. The
Rocky 10 role fixture creates local committed repositories through
`fixture_git_repositories.py`; role policy is pinned by the
`tests/test_agent_tools_*.py` contracts. A repository convergence restores a
managed pack after individual content edits or an individual absent-state
operation, so choose distinct pack names when combining the APIs. Cross-file
fixture APIs are public and have NumPy-style docstrings. Keep shared Rocky 10
scenario data and environment setup in `fixture_git_support.py`, Git execution
in `fixture_git_runner.py`, and collection unit-test helpers in
`test_skill_repo_fixtures.py`. The collection snapshot helper records the root,
directories, and files with their modes, modification times, and bytes, while
excluding read access times.

### CodeGraph MCP launcher

All managed CodeGraph clients share the Ansible-managed
`~/.local/bin/codegraph-mcp` launcher. Keep the upstream Bun package executable
separate so package upgrades cannot replace the policy guard. The client
catalogue for Codex, Claude Code, Cursor, goose, Factory Droid, CodeWhale and
mcp CLI uses the absolute `agent_tools_codegraph_launcher_path` (default
`{{ ansible_env.HOME }}/.local/bin/codegraph-mcp`), an empty argument list and
the fixed environment `CODEGRAPH_ENGINE=1`; standalone client mode is
unsupported. The site group variable defines this path once for the
`agent_tools` role, CodeWhale and mcp CLI configurations, and assigns it to
`mcp_cli_codegraph_launcher_path`, the mcp CLI role's own variable.

The launcher resolves the invocation directory and every explicit workspace
with Git after removing inherited `GIT_*` variables. Accept only one distinct
checked-out worktree root, including a linked worktree whose `.git` entry is a
file. Reject home, filesystem root, home ancestors, metadata directories, bare
repositories and paths outside a worktree before opening the managed socket.
`lody_tree.py` then admits only roots beneath `<passwd home>/.lody/repos/` (the
home comes from the password database, never from `HOME`) whose group is `lody`
with group read and search. These checks fail with
`[codegraph-mcp-outside-lody-tree]` and `[codegraph-mcp-workspace-unreadable]`;
`~/Projects` worktrees are out of scope. `repos` is the traversability boundary
because the catalogue parent is private and absent from the engine's mount
namespace. The launcher still checks every repository ancestor and the selected
worktree. After the socket peer passes the unit and process identity checks,
the launcher inspects `/proc/<peer PID>/mountinfo` before attaching. A single
read-only mount at the unresolved password-database home path `~/.lody/repos`
permits the private catalogue parent; a missing or ambiguous mount, or an
unreadable mount table, requires the older group-search grant on the catalogue
parent. This keeps the accepted non-shared-storage unit and a running
pre-upgrade engine from silently accepting an unreadable workspace. The private
`lody_tree.py` helper owns only this launcher admission decision; other mount
consumers should use their own namespace-specific checks. Its private
`_PeerMountDecision` keeps bound, absent, ambiguous and unreadable views
distinct, and its advice still says when a restart cannot help. The private
`_read_peer_mountinfo` helper decodes as UTF-8 and preserves read or decode
failures for the refusal diagnostic; tests inject the reader instead of patching
`Path.read_text` process-wide. The check proves the mountpoint and its
read-only option, not the bound source, so an unrelated source at the target
path is indistinguishable from the role's bind. The engine marker allow-list is
exactly `0.21.0`, because the launcher sends that release's `cg_attach` frame
and byte-relay protocol directly. The launcher reads the marker from the staged
`/opt/codegraph/bin/.engine-version`, not from the owner's Bun package. A
version change requires verifying the attach contract first, and changing
`ENGINE_VERSION`, `agent_tools_codegraph_engine_version` and
`agent_tools_codegraph_engine_sha256` together.

The client connects only to `/run/codegraph/cg-engine.sock`; the fixed names
live in `codegraph_mcp/common.py` and mirror `vars/main.yml`. It must require
`/run/codegraph` to be owned by `codegraph` with group `lody`, the socket to be
owned by `codegraph`, and the peer UID from `SO_PEERCRED` to equal the
`codegraph` UID. It must then confirm through
`systemctl --system show codegraph-engine.service` that the unit is loaded and
active with `User=codegraph`, and that the peer is the unit's `MainPID` in its
`ControlGroup`. It exits if the unit or connection is unavailable, and reports
ownership failures as `[codegraph-mcp-engine-owner]`. A session outside the
`lody` group receives `EACCES` and a `[codegraph-mcp-daemon-unavailable]`
message that names the group and asks for a new login or agent session.
`EACCES` does not identify its cause: SELinux and other LSMs report a denied
`search` or `connectto` with the same errno, so the launcher asks the process's
own group list (`os.getegid` and `os.getgroups`) before offering that remedy. A
session that already holds the group is denied by policy, which only a policy
change can fix, and keeps the generic diagnostic. The client must never start
or restart the unit, promote itself to engine, reconnect, or fall back to
standalone indexing. Keep stable diagnostics on stderr and preserve stdout for
the MCP stream. The user guide records the complete set of `[codegraph-mcp-*]`
diagnostic categories and the operator-facing worktree policy.

`agent_tools_use_codegraph_daemon` remains as a compatibility assertion and
must be true whenever runtime client configuration runs. False fails before any
MCP client is configured. The role's `agent_tools_manage_codegraph_daemon`
switch controls only service ownership. When it is false, the root entry point
`codegraph_engine.yml` stops and disables an existing
`codegraph-engine.service` and keeps the staged artefacts in
`/opt/codegraph/bin`. An external supervisor must then run the same system unit
name and the same socket, `/run/codegraph/cg-engine.sock`, as user `codegraph`
with `Group=lody`, serve the socket from the unit's `MainPID` inside its
`ControlGroup`, and use no workspace seeds. Client startup never starts or
restarts that service.

Include the deployed extensionless Python entry point and its private helper
package in formatting, lint and typechecking through `CODEGRAPH_LAUNCHER` and
`CODEGRAPH_LAUNCHER_PACKAGE`. Keep the helper modules beside the entry point:
they are an implementation detail of this one installed guard, use only the
standard library, and are not a shared application API. The entry point adds
that absolute sibling path explicitly because Python isolated mode excludes the
script directory from imports.

### CodeGraph resident service

The `agent_tools` role runs the resident engine as the system unit
`codegraph-engine.service` under the dedicated `codegraph` user, so that its
inotify watches are charged to that UID.
[ADR 016](adrs/adr-0016-codegraph-dedicated-user.md) records the decision and
the [migration guide](migration-issue-331-codegraph-dedicated-user.md) the
operator procedure. The fixed user, group, home, unit name, socket, install
directory, version and per-architecture SHA-256 pins live in
`ansible/ansible_collections/df12/workstation/roles/agent_tools/vars/main.yml`,
not in `defaults/`, so a play variable cannot point the unit and the managed
launcher at different values.

The `node_packages` role must remain before the engine's root play in
`ansible/site.yml`: it installs the package that the root entry point stages.
Keep the unit's `ExecStart` aligned with the staged layout and the explicit
host-architecture mapping in `agent_tools_codegraph_daemon_binary_arch_map`
(`x86_64` to `x64`, `aarch64` to `arm64`). The map translates
`ansible_architecture` into the CodeGraph binary suffix. An operator whose host
needs a different binary name overrides or extends this map rather than editing
the unit; an architecture absent from the map resolves to the empty sentinel,
and the role fails early with the stable category
`[codegraph-daemon-unsupported-architecture]` before any unit is written. The
unit's `ExecStart` consumes the derived
`agent_tools_codegraph_daemon_binary_arch` variable
(`agent_tools_codegraph_daemon_binary_arch_map[ansible_architecture] |
default('')`);
do not set it directly — override the map instead.

The service starts the native engine with:

```text
/opt/codegraph/bin/codegraph-server-linux-<binary-arch> \
  --serve --socket /run/codegraph/cg-engine.sock
```

The unit sets `User=codegraph`, `Group=lody`, `UMask=0007`,
`WorkingDirectory=/var/lib/codegraph`, `RuntimeDirectory=codegraph` with
`RuntimeDirectoryMode=0750`, `Restart=always`, `RestartSec=5`,
`StartLimitIntervalSec=300` and `StartLimitBurst=5`. It confines the engine with
`NoNewPrivileges=yes`, `ProtectSystem=strict`,
`ReadWritePaths=/var/lib/codegraph` and `PrivateTmp=yes`, and installs
`WantedBy=multi-user.target`. While shared Lody storage is enabled it adds
`RequiresMountsFor=<agent_tools_home>/.lody <storage root>`,
`ProtectHome=tmpfs` and
`BindReadOnlyPaths=<storage root>/repos:<agent_tools_home>/.lody/repos`: the
engine sees only repositories at the paths agents use, and nothing else under
any home. Without shared storage it falls back to `ProtectHome=read-only`. Do
not grant the engine's group anything on the owner's home; a traverse ACL there
would let its UID open every world-readable file beneath a `0700` home by name.
Do not add seed workspaces: clients select worktrees through an attach frame,
and the neutral working directory prevents an attach-less connection from
resolving to home. The role also renders the root-owned
`/etc/codegraph/gitconfig`, which the unit passes to the engine through
`GIT_CONFIG_GLOBAL`, with `safe.directory = <agent_tools_home>/.lody/repos/*`
so the engine can read repositories that the owner owns, and seeds the engine's
fastembed cache once from the owner's copy when the engine has none.

#### Root entry points and play ordering

Three root entry points in the `agent_tools` role serve the dedicated engine:
`service_identities.yml`, `lody_storage.yml` and `codegraph_engine.yml`. Each
is declared in `meta/argument_specs.yml`, which deliberately omits `main`. The
plays in `ansible/site.yml` run in this order:

1. A root play runs `service_identities.yml` before the host play, so the
   `lody` group exists when the `user` role adds the owner to it through
   `user_supplementary_groups`. It always creates the `lody` group. It creates
   the `codegraph` user (home `/var/lib/codegraph`, mode `0700`, shell
   `/sbin/nologin`, supplementary group `lody`) only while
   `agent_tools_manage_codegraph_daemon` is true.
2. The host play runs `system`, `packages`, the shell and tooling roles, `user`,
   `user_linger` and `build_limits_host`.
3. A root play runs `lody_storage.yml`, gated on
   `agent_tools_lody_shared_storage_enabled`. It needs the owner account, and
   it must precede the owner play because the bind mount has to exist before
   anything writes to `~/.lody`. It is fail-closed and skips every mutation in
   check mode; the migration steps and refusals are documented in the migration
   guide and ADR 016, not repeated here. This play also installs the admission
   guard, a `copy` of `files/admission_guard.py` into `/usr/local/libexec/`.
   The install is an ordinary mutating task: check mode reports it and writes
   nothing, and the real run must install it before the restart that reads it.
   The guard cannot live in the launcher package: this play runs before the
   owner's play installs it, and this root play's `ansible_env.HOME` is root's
   home. It is executed as `python3 -I <path>` from the shell that issues the
   restart, because ADR 011 requires the second admission check immediately
   before the stop; see the
   `Restart the owner's user manager when compile admission last read quiet`
   task. Keep it runnable as a script with no imports outside the standard
   library, and keep its docstring examples, which the `test` target collects
   from `ansible/ansible_collections/df12/workstation/roles/agent_tools/files`.

   The entry point is a split workflow. `lody_storage.yml` keeps the header,
   the decision report and one guarded `block` whose `vars` and `when` reach
   every phase, while each phase file owns one reason to change:
   `lody_storage_plan.yml` (read-only inspection and fail-closed refusals),
   `lody_storage_capability.yml` (helper packages and the POSIX ACL probe),
   `lody_storage_migrate.yml` (stops, in-use scan, root provisioning, copy and
   ownership passes), `lody_storage_mount.yml` (bind mount and verification),
   and `lody_storage_manager_refresh.yml` (owner-manager identity, guarded
   restart and completion report). `include_tasks` inherits the block's `vars`
   and `when`, and `set_fact` results carry across sibling includes, so the
   phases read as one workflow. The capability phase runs after the plan on
   purpose: a host the plan refuses keeps its storage parent untouched, and
   `tests/lody_storage_task_utils.py` follows the include graph so the contract
   tests still see one ordered task list. The guarded restart is
   `files/lody_manager_refresh.py`, installed beside the guard and run with
   `python3 -I`; it decides and then issues the bounded
   `timeout 300 systemctl restart user@<uid>.service` in the same process, with
   exit statuses `0` restarted, `3` admission refused and `124` still stopping
   at the bound. Its probe is a separate command and inherits the owner's
   `XDG_RUNTIME_DIR`, so the query never shares a process with the mutation.
   The probe is a snapshot, not a lock: the buildlimits supervisor has no
   operation that refuses a new admission, so the quiet window is arranged by
   the operator withholding builds. `tests/test_lody_manager_refresh.py` pins
   that command contract, and `tests/test_admission_guard_role.py` pins how the
   role installs and runs it.
4. A play selects hosts with an existing owner user, and the owner play runs the
   client roles, `node_packages` and `agent_tools`. The `agent_tools` role
   installs the launcher, manages `lody-daemon.service` (including its mount
   guard) and imports `codegraph_daemon.yml`, which now only retires the old
   user unit.
5. A root play runs `codegraph_engine.yml` last. It is deliberately not gated on
   `agent_tools_manage_codegraph_daemon`: with management disabled it performs
   the hand-off described below.

`codegraph_engine.yml` verifies the CPU, descriptor and memory limits, then
stages the engine. The package is owner-writable at any moment, so it refuses a
package binary that is not a regular file, copies the binary into the root-only
`/opt/codegraph/staging` directory, and requires that copy's SHA-256 to equal
`agent_tools_codegraph_engine_sha256` for the architecture; a failed check
removes the staging copy and fails. The staged path is also cleared before the
copy, because rsync's `--no-links` only skips a swapped source: without that
removal a previous run's verified binary would survive and the checksum gate
would hash it instead. Both the removal and the copy run in check mode, so a
dry run after a version bump hashes the current package rather than the
previous run's staged binary. Only the verified staging copy is installed in
`/opt/codegraph/bin` as `root:root`, and the `.engine-version` marker is
rendered from `agent_tools_codegraph_engine_version` rather than copied. The
`ldd` and `--help` probes run as `codegraph` through `runuser`, because a root
play must not execute code that started in an owner-writable tree; only exit
statuses 126 and 127 fail. A changed installed binary, unit or resource drop-in
restarts an active engine, and an inactive engine is started. Root never writes
inside the owner's or the engine's home. It reads inside the owner's home only
to copy the package binary into root-only staging, and it keeps only a copy
that matches the pinned checksum: a final path component that is a link is
refused, and a copy that is skipped leaves the staged path absent, so the
checksum gate fails the run. The engine's state directory is created as
`codegraph`, and the embedding cache is seeded by a `tar` pipe that reads as
the owner and unpacks as `codegraph`.

The entry point finishes with a stray-owner check. It runs `pgrep` for owner
processes that run a CodeGraph server with `--serve` and fails with
`[codegraph-engine-stray-owner-process]` if any exist. It never kills a
process; recovery is an operator decision that the migration guide documents
per PID. Within the owner play, `codegraph_daemon.yml` stops, disables and
removes the old `codegraph-daemon.service` user unit and its drop-in directory,
then reloads the user manager.

The unit is enabled on every non-check-mode run when
`agent_tools_manage_codegraph_daemon` is true, which is the default. Keep the
Ansible restart conditions narrow so an idempotent playbook run does not
interrupt resident CodeGraph sessions. Set the management variable to false
only for isolated role fixtures or hosts that deliberately hand the lifecycle
to an external supervisor. The hand-off stops and disables the system unit when
its unit file exists and keeps the staged artefacts; the external supervisor
must then run the same unit name, socket, user and group. The separate
`agent_tools_use_codegraph_daemon` variable cannot disable client connections:
a false value fails the pre-client assertion.

CPU limits are written to
`/etc/systemd/system/codegraph-engine.service.d/resources.conf` from
`agent_tools_codegraph_daemon_cpu_weight` (default `25`, rendered as
`CPUWeight=`) and `agent_tools_codegraph_daemon_cpu_quota` (default `800%`,
rendered as `CPUQuota=`; ADR 008's 2026-12-03 addendum records why). The memory
controls share the drop-in: `agent_tools_codegraph_daemon_memory_high` (default
empty, `MemoryHigh=`), `agent_tools_codegraph_daemon_memory_max` (default `32G`,
`MemoryMax=`) and `agent_tools_codegraph_daemon_memory_swap_max` (default
`"0"`, `MemorySwapMax=`). A validation task accepts the forms listed in
`agent_tools_codegraph_engine_memory_size_forms` in `vars/main.yml`: a byte
count with an optional single-letter `K`, `M`, `G` or `T` suffix, a whole
percentage from 1% to 100%, or `infinity`, and fails with
`[codegraph-engine-invalid-memory-limit]` otherwise. systemd's `parse_size`
takes only single-letter suffixes and refuses zero, so `GB`, `GiB`, `MiB` and
zero would otherwise be dropped with a journal warning. The swap directive is
the one exception: systemd honours a literal `0` there, so the gate composes
its pattern from the shared list plus `0`, rejecting the percentage form.
systemd 257 scales a percentage `MemorySwapMax=` against physical memory rather
than swap, so the role refuses it instead of rendering a limit an operator
would misread. Systemd also accepts `0G`, `0B` and `0K` for `MemorySwapMax=`,
but the role documents only the literal `0` and refuses the suffixed zero
forms, so the operator-facing grammar stays the one the users' guide lists. Do
not set `MemoryHigh` in the defaults: above it the kernel throttles allocations
until the cgroup reclaims memory, and the engine's anonymous working set cannot
be reclaimed once host swap is full, so it stalls while staying alive instead
of being killed (site issue 426). The hard `MemoryMax` is the intended bound.
The unit pins `OOMPolicy=stop` beside `Restart=always`, so an OOM kill of any
process in the unit reaches the restart path.

A separate task, "Verify CodeGraph engine memory limits are ordered", refuses a
`MemoryHigh` above `MemoryMax` with `[codegraph-engine-inverted-memory-limit]`,
because systemd applies the two independently. It runs after the exact
`MemTotal` and root-cgroup-limit reads and compares byte values, resolving a
percentage against systemd's memory base: the smaller of `MemTotal` and the
root cgroup's `memory.max`, page-rounded. When only the truncated
`ansible_facts.memtotal_mb` is available, the throttle is measured against the
interval's upper bound and the ceiling against its lower bound, so a pair whose
order the rounding could change is refused rather than read as equal; with no
memory total at all a percentage stays uncompared. With the default empty
`MemoryHigh` there is nothing to compare and the task passes. "Verify the
CodeGraph engine memory ceiling fits the host" compares a measured `MemoryMax`
with the memory budget: the smaller of the exact `MemTotal` read from
`/proc/meminfo` and the root cgroup's `memory.max`, falling back to
`ansible_facts.memtotal_mb` only when that read fails or is absent. The fact is
truncated to whole MiB, so as a fallback the role computes the exclusive upper
bound `(memtotal_mb + 1) * 1 MiB`; a `32767` MiB fact therefore refuses only a
ceiling at or above `32768` MiB. An unknown fact leaves the total unset and the
gate silent. The gate fails with `[codegraph-engine-memory-max-above-host]`,
because a unit limit reserves nothing for other workloads; a percentage always
fits, `infinity` is the explicit unbounded choice, and
`agent_tools_codegraph_daemon_memory_max_above_host_allowed: true` is the
explicit exception the Molecule fixture uses to keep the production default on
a smaller runner. `agent_tools_codegraph_daemon_nofile_limit` (default `4096`,
rendered as `LimitNOFILE=`) caps the engine's descriptors and therefore its
inotify instances; a separate validation task accepts 64–1048576 and fails with
`[codegraph-daemon-invalid-nofile-limit]` otherwise. It cannot bound inotify
watches, which Linux limits per user only. See site issue 249 and ADR 008. An
empty value omits its directive. A validation task before the unit install
accepts only the grammar systemd honours — a weight of 1–10000 or `idle`, a
whole percentage of 1–21474836 for the quota — and fails with
`[codegraph-daemon-invalid-cpu-limit]` otherwise. The quota's upper bound is
systemd 257's parser limit (`INT_MAX / 100`); a larger value is ignored with
only a journal warning. A test checks the bound against the installed systemd's
own unit verifier when one is available. It uses the `regex` test with
`match_type='fullmatch'` so a trailing newline cannot slip past a `$` anchor.
The quota and descriptor-cap expressions also cap the digit count in the regex
before any integer conversion: Python refuses to convert more than 4300 digits,
and Jinja's `int` then returns 0, which a range check would accept. The drop-in
body brackets its directives with `-%}` so the rendering is identical whether
or not the templating engine trims blocks. On a fresh host in check mode the
unit and drop-in tasks are skipped while their directories are still pending,
because `copy` cannot report on a file whose directory does not exist. The
reload and restart conditions treat a drop-in change exactly as a unit change,
and the verbosity-1 record carries `resources_changed`, `memory_high`,
`memory_max`, `memory_swap_max` and `exclude_dirs`; `exclude_dirs` reads
`unmanaged` when the role does not own the engine. Keep limits on the service
rather than on a shared slice.

The Molecule scenario proves the runtime contract in `rocky10-codegraph-daemon`:

- `engine_unit.yml` asserts the loaded `MemoryHigh=infinity`, `MemoryMax`,
  `MemorySwapMax` and `OOMPolicy` properties, and the cgroup's
  `memory.high=max`, `memory.max` and `memory.swap.max`. A missing controller
  file, including a kernel without swap accounting, is reported as a skipped
  check, never read as a zero.
- `quota_parser.yml` sends `MemorySwapMax=` cases through the container's
  systemd unit verifier and compares each verdict with the swap gate. It
  includes the literal `0` systemd alone honours, a size, and the two-letter
  suffix both the parser and the role refuse. Its comments record that systemd
  accepts percentages for swap but the role rejects them. These cases prove
  grammar acceptance only; the value systemd applies to the running engine is
  asserted from `systemctl show` and the cgroup in `engine_unit.yml`.
- `oom_stale_policy.yml` and `oom_stale_selftest.yml` cover recovery from an
  interrupted OOM experiment. Verify imports the recovery before the self-test,
  so real stale state is recovered before the self-test overwrites the same
  paths, then imports it again after the self-test has written a fixture
  drop-in and pending marker. Recovery records the marker before deleting
  anything, restarts the engine, proves the managed policy and the socket, and
  requires no stale artefact to remain before it clears the marker.
- `oom_recovery.yml` proves the bounded failure mode. It installs a fixture
  drop-in after `resources.conf` with a ceiling 64 MiB above the engine's idle
  charge, a `MemorySwapMax=0`, and no `MemoryHigh`. It then arms a marker in
  the engine's home and sends one `fixture/allocate` request on the engine's
  socket, without asking systemd to start anything. The fixture engine consumes
  the marker, touches bounded anonymous chunks, and is killed by the kernel.
  The playbook waits beyond `RestartSec=5` and requires exactly one added
  `NRestarts`, a new nonzero `MainPID`, one new fixture start record, an
  `oom-kill` journal line after the recorded cursor, a successful fixture
  request afterwards, and no further restart. Its journal window opens on the
  baseline generation: the cursor is taken after the baseline snapshot and a
  re-read must show the same `MainPID` and `NRestarts`. It records
  `memory.events.local` before and after but does not assert those `oom_kill`
  counts: that counter names a victim of any OOM killer, and the restarted
  unit's cgroup reports fresh counters. The fixture drop-in moves the unit into
  a dedicated `codegraph-fixture.slice`, so that slice's hierarchical
  `memory.events` can only be raised by this unit; the experiment reads it
  before the trigger and after the restart and requires its `oom` and
  `oom_kill` counters to rise. `oom` rises only when a descendant reaches its
  own limit and enters the kernel's OOM path, where a host-wide OOM does not
  set it. It also requires every ancestor of the slice to be unlimited and
  fails before arming the trigger when the host reports less than 1 GiB of
  `MemAvailable`; those observations are consistent with a cgroup-limit kill,
  but a later host-wide OOM cannot be excluded without a kernel record. Where
  the runner exposes the kernel OOM record, the experiment requires one record
  to name the engine cgroup as `oom_memcg` and the baseline process as the
  victim, and only then labels the origin verified. The container's private
  user namespace makes `dmesg` unreadable, so its origin is reported as
  unverified while the kill and the restart remain verified. Its `always`
  section removes the fixture drop-in and marker, reloads, clears a failed
  state, restarts the engine under the managed policy, and proves the restored
  socket answers. Where the container does not delegate `memory.max`,
  `memory.swap.max` and `memory.events.local`, or any visible ancestor has a
  finite ceiling, the experiment fails with the reason rather than passing
  unverified: the scenario requires the proof.

The engine suites cover the limits and the lifecycle:

- `tests/test_agent_tools_codegraph_engine.py` pins the system-unit contract.
- `tests/test_agent_tools_codegraph_engine_resources.py` pins the CPU defaults,
  the drop-in path and guards, and checks the validation expressions against an
  independent model of each grammar with Hypothesis.
- `tests/test_agent_tools_codegraph_engine_memory.py` and
  `tests/test_agent_tools_codegraph_engine_nofile.py` do the same for the
  memory-limit gate and the descriptor cap. The memory suite models the two
  grammars separately: zero is out of range for the two ceilings and is the
  no-swap value for the swap control, whose grammar also omits percentages.
- `tests/test_agent_tools_codegraph_engine_validation_behaviour.py` runs the
  entry point's early refusals through the role harness.
- `tests/test_agent_tools_codegraph_engine_staging.py` pins the staging,
  version-marker and checksum contract.
- `tests/test_agent_tools_codegraph_engine_lifecycle_properties.py` generates
  management states and checks the restart, start and hand-off decisions,
  including the drop-in change flag.
- `tests/test_agent_tools_codegraph_engine_snapshots.py` pins the rendered
  client entries and engine artefacts, including the drop-in for default, tuned,
  `idle` and unset values.
- `tests/test_agent_tools_codegraph_retirement_behaviour.py` covers retiring
  the old user unit.
- `tests/test_agent_tools_lody_storage.py` covers the storage plan and its
  refusals, and `tests/test_agent_tools_lody_storage_mount_guard.py` covers the
  Lody mount guard. The migration, permission, storage-root and in-use suites
  sit beside them as
  `tests/test_agent_tools_lody_storage_{migration,permissions,root,in_use}.py`,
  the copy comparison as `tests/test_agent_tools_lody_storage_comparison.py`,
  the verification workflow as
  `tests/test_agent_tools_lody_storage_workflow.py`, which runs the comparison,
  the refusal and the rollback-copy removal through `ansible-playbook` over
  crafted trees, and the owner-manager suites as
  `tests/test_agent_tools_lody_manager_{refresh,admission}.py`. The installed
  restart command's own contract, including its exit statuses, is
  `tests/test_lody_manager_refresh.py`.
- `lody_storage_migrate.yml` keeps the catalogue parent at mode `0700` after
  recursive ACL work and provisions `repos` as a setgid `owner:lody` anchor.
  The root's default ACL supports creation of that anchor on empty storage; no
  recurring access ACL may reopen the catalogue parent's mask. These are
  separate boundaries: Lody may chmod the parent, while the engine binds only
  the repository child. In check mode, an existing root with a missing `repos`
  anchor reports its creation but skips the anchor ACLs until a real run can
  create it. `tests/test_agent_tools_lody_storage_root.py` pins the ordering
  and modes; the Molecule scenario checks the real bind inode.
- `tests/test_admission_guard.py` specifies the guarded restart's predicate
  from the checked-in file, including a subprocess run under `python3 -I`, and
  `tests/test_admission_guard_role.py` pins the install-and-run wiring in
  `lody_storage.yml` against it. Both load the guard through
  `tests/admission_guard_fixtures.py`.
- `tests/test_codegraph_launcher_admission.py` covers the launcher's refusals
  as a process, `tests/test_codegraph_launcher_modules.py` covers the refusals
  it cannot provoke that way (a policy denial the session's own groups do not
  explain, a session genuinely outside the shared group, a peer under another
  UID, a caller's hostile environment), and
  `tests/test_codegraph_launcher_constants.py` keeps its fixed values in step
  with `vars/main.yml`.

#### CodeGraph index exclusions

`agent_tools_codegraph_daemon_exclude_dirs` (a list, defaulting to the Cargo,
Node, Python and tool-cache names in `defaults/main.yml`, each commented with
its producer) renders one `--exclude <name>` argument per entry on the engine
unit's `ExecStart`, after `--serve --socket /run/codegraph/cg-engine.sock`. An
override replaces the whole list because Ansible does not merge lists; an empty
list renders no argument and leaves only CodeGraph's built-in exclusions.

A validation task in `codegraph_engine.yml`, ordered with the other gates
before the first host write and guarded by
`agent_tools_manage_codegraph_daemon | bool`, accepts only a list of bare names
matching `[A-Za-z0-9._][A-Za-z0-9._-]*` that are not `.` or `..`, and otherwise
fails with `[codegraph-daemon-invalid-exclude-dirs]`. The arguments are not
quoted, so that character set is the only barrier against a value systemd would
split, expand as a specifier or variable, or the engine would read as a flag. A
released engine neither validates nor renders the list.

CodeGraph 0.21.0 applies the exclusions during the initial index walk and to
later watcher events. The watcher still registers each worktree recursively,
including excluded directories, so the watch count is unchanged. ADR 008's
2026-10-24 addendum records the original measurements, and its 2026-11-19
addendum records the 0.21.0 exclusion scope. The watch bound is tracked in site
issue 327. A changed list rewrites the system unit, so the existing reload and
restart conditions apply; no handler is involved. The verbosity-1 record
carries the comma-joined list as `exclude_dirs`, or `unmanaged` for a released
engine. Keep that expression on one line: a continuation line in the folded
scalar keeps a literal newline, and a block tag such as `{% endif %}` swallows
the separator before the next field.

The same rule applies to any template whose result is compared rather than
displayed. A continuation line indented deeper than the scalar's first line is
a more-indented line, so YAML keeps its break and its leading spaces, and
Ansible's `trim_blocks` removes only the newline after a block tag. A value
such as `'   fail-storage-root-missing'` never equals the action a `when:`
clause tests, and the task silently never fires. End each such tag with `-%}`
and have the test render with `trim_blocks=True` and no `.strip()`; the storage
plan's refusal in `lody_storage.yml` and
`tests/test_agent_tools_lody_storage.py` is the worked example.

Two suites cover the exclusions.
`tests/test_agent_tools_codegraph_engine_exclusions.py` checks the validation
expressions against an independent safe-name model with Hypothesis, pins the
gate's ordering before every host write, and renders the unit's `ExecStart`.
`tests/test_agent_tools_codegraph_engine_exclusions_behaviour.py` runs the
entry point's early refusals through the role harness for every rejected shape
and for the released engine. The snapshot suite pins the rendered unit with the
default and an empty list. The `rocky10-codegraph-daemon` Molecule scenario
asserts that the loaded `ExecStart` and the running process's start event carry
every default; its stand-in engine models neither exclusion semantics nor
watches, so watch counts need the real engine.

The `rocky10-codegraph-daemon` Molecule scenario
(`make molecule-scenario-agent-tools-rocky10-codegraph-daemon`) exercises the
dedicated engine end to end. It boots systemd in a privileged
`rockylinux:10-ubi-init` container, creates a non-root owner (`cgowner`, UID
1500) whose user manager is started through the shared support role described
below, mounts an ACL-capable tmpfs at `/data`, and seeds `~/.lody` with a bare
repository, linked worktrees and a hard-linked pair. A harmless socket-serving
stand-in replaces the engine binary; converge passes its SHA-256 as the
checksum pin. Converge applies the entry points in `ansible/site.yml` order,
including the opt-in migration, and the idempotence step proves a second run
changes nothing.

`verify.yml` first probes bind mounts, ACLs, a second UID and a writable
inotify ceiling, and reports a reason for every check a failed probe skips. It
then checks the engine unit's identity, sandbox and resource properties
(including the cgroup's `cpu.weight`, `cpu.max`, `memory.high` and `memory.max`
where the controllers are delegated), the runtime directory and socket
ownership, the storage ACLs and `default:group::r-x`, migration integrity
(`git worktree list`, hard-link counts, no rollback copy left), that the engine
can read but not write a worktree, the launcher's refusals, and the Lody mount
guard. `catalogue_transition.yml` then keeps an existing managed client open,
writes Lody's v0.112.0 empty-catalogue shape and chmods the real bind inode to
`0700` as the owner, creates a new worktree, and requires a new managed client
to index and query its source. The stand-in engine reads that source and holds
kernel inotify watches; both old and new worktrees must emit observed source
events after the chmod. This is a faithful permission transition, not execution
of Lody's bundled JavaScript. `_verify_transition` is one orchestrator over
named phases for the existing client, the owner transition, the new session,
the new client's probe and the evidence report. Its `finally` collects the new
client before the old one and attempts every remaining live client after a
handled collection exception, retaining the first failure. A client that stalls
while its output pipe is drained can still delay the next collection; bounding
that drain would be a separate change. It also checks read-only source and
private-home isolation in the running engine namespace. With the container's
inotify ceiling lowered to `agent_tools_codegraph_engine_inotify_watch_probe`,
it exhausts the `codegraph` UID's watches and proves the owner's
`systemctl --user` stays responsive and an owner transient scope is still
collected. The failure sequence then proves that concurrent clients share one
engine, that an outage leaves no owner process running `--serve`, and that
systemd-owned recovery starts a fresh engine. The real-parser quota and memory
probes run last. Like the `system` scenario, it needs free inotify instances to
boot systemd. It runs in a private user namespace (`--userns=auto`), so the
lowered ceiling and the proof's watches stay out of other containers, but the
kernel also charges every watch to the host account running Podman. When that
account's `fs.inotify.max_user_watches` budget is full (for example, while an
undeployed owner-run CodeGraph engine watches every worktree), boot fails in
prepare and the isolation proof fails at its first watch with "the host account
running Podman has no inotify watches left". Those failures are environmental,
not regressions.

The fixture-only `codegraph_fixture_requests.py` handles index and query
responses for the stand-in engine. `prepare.yml` installs a root-owned copy in
`/opt/codegraph/fixture-support`, outside the hidden home, so the packaged,
staged and final fixture executable can import it. A standalone `--help` probe
pins that copy boundary. `codegraph_engine.py` loads the helper by explicit
file path, sibling first and support copy second, under a private module name;
it neither reads nor extends `sys.path`, unlike the production launcher's
isolated mode and sibling-package imports. A missing helper names both
candidates. Source-tree tests use the sibling helper; neither location is an
interface for production CodeGraph clients or other roles.

The scenario's stand-in engine and `codegraph_fixture_inotify.py` call
`inotify_init1` and `inotify_add_watch` through `ctypes`. That is a deliberate,
fixture-only exception to the rule against `ctypes`: the standard library has
no inotify binding, and the isolation proof must hold real watches and observe
the exact `ENOSPC` of an exhausted per-UID budget. Both run only inside the
disposable container; production code must not follow this example.

A scenario that needs a real systemd user manager declares the capability by
setting `molecule_support_user_manager_uid` under
`provisioner.inventory.group_vars.all` in its `molecule.yml`. Such a scenario
must start the manager through `df12.agent_configs.molecule_support` with
`tasks_from: user_manager_bootstrap`, exactly once in `prepare.yml`, and must
not start a `user@` unit itself. Its `converge.yml` and `verify.yml` derive
`XDG_RUNTIME_DIR` from the same variable instead of a literal `/run/user/0`.
The bootstrap unmasks and starts `systemd-logind.service`, writes a fixture-only
`systemd-user` PAM overlay, starts `user@<uid>.service`, waits for the
manager's private socket, and then proves readiness through the manager itself
with `systemctl --user is-system-running --wait` (run as the account when the
UID is non-zero, which must already exist and is given linger), accepting
`running` or `degraded` because unrelated units may fail in a container; the
scenario's own verify play asserts the units under test. It never substitutes a
fake `systemctl`. On failure it prints bounded diagnostics (package versions,
unit status, logind and D-Bus enablement, journal tail, PAM files, cgroup
controllers) and then fails with the original error. The bounds and the UID are
role defaults, `molecule_support_user_manager_*`. A non-root UID needs no
matching connection user: the bootstrap resolves the account, enables linger
and runs the readiness probe as that account through `runuser`. The account
must exist before the bootstrap runs.

Logind is unmasked because Rocky's `ubi-init` image masks it and the user
manager cannot start without it. Reproduced on image digest
`sha256:8edd9a54fbe6d418f86b060e4ddc0d39036f407bfbe84e059471d14865a54bb9`
(systemd 257-23.el10_2.2): `pam_systemd` fails to create a session with
`Could not activate remote peer 'org.freedesktop.login1': ... unit is invalid`,
so `XDG_RUNTIME_DIR` is never exported and `systemd --user` exits with
`Trying to run as user instance, but $XDG_RUNTIME_DIR is not set`. The unit
files, PAM stack, and packages were all present, so the bootstrap installs no
package. With logind unmasked and started, `user@0.service` starts and
`systemctl --user is-system-running --wait` reports `running`. In that
container the `cpu` controller is delegated to `user@0.service`, so the
scenario's kernel cgroup assertions run rather than skip.

The PAM overlay exists because the profile's `account` phase only asks whether
the password has expired, but on Rocky it reaches `pam_unix`'s account module,
which forks the setuid `unix_chkpwd` helper to read the shadow entry. A
container runtime that cannot execute that helper — a storage layer mounted
`nosuid`, or a helper that has been replaced by an unreadable file — makes
`pam_systemd` fail the session and `systemd --user` exit `224/PAM`
(`Authentication service cannot retrieve authentication info`) before any
session or `XDG_RUNTIME_DIR` exists. Reproduced on the same image digest by
making the helper unexecutable or absent: the vendor stack produced
`ExecMainStatus=224`, while the overlay produced `Result=success`. The writer
`roles/molecule_support/files/relaxed_systemd_user_pam.py` keeps every vendor
`session` line unchanged, including `pam_loginuid`, `pam_keyinit` and
`pam_systemd`, and replaces the whole account phase: every vendor `account`
line is dropped and one `account sufficient pam_permit.so` is written ahead of
the rest. It removes the overlay instead when the vendor profile has no
`account` line, so a future image that drops the phase leaves no stale
override. Writing refuses a path that is a directory or a link, because
`write_text` would otherwise follow the link onto a file the fixture does not
own; removal deletes a link by name and leaves its target alone. The overlay
applies only inside the disposable fixture container; it must never be copied
into a host role. `tests/test_molecule_support_pam_profile.py` pins that the
`session` stack survives verbatim, that exactly one permissive account line
remains, and that a profile without an `account` phase yields no override.

`tests/test_molecule_user_manager_bootstrap.py` discovers capability-declaring
scenarios from the working tree, so a new one cannot bypass the shared setup.
It checks the include and its single use, the absence of an inline start, and
the derived runtime directory. It also checks the shared tasks' order (logind
unmask and start, PAM overlay, manager start, socket wait, readiness probe),
that the overlay is written exactly once between the logind start and the
manager start, that diagnostics precede a final `fail` that carries the
remembered original error, and that `ignore_errors` never appears, and it
proves each check rejects a synthetic breakage.

The `system` Molecule scenario uses a separate, fixture-only gate for the
system bus path used by hostname changes. Before including the real system
role, the readiness task runs `hostnamectl --transient status` and
`hostnamectl --static status` under GNU `timeout`; both queries must return
zero and are marked unchanged. The role defaults are overridable by scenario or
caller role variables:

- `molecule_support_hostname_timeout`: 10 seconds per query attempt.
- `molecule_support_hostname_kill_after`: 2 seconds of grace after timeout.
- `molecule_support_hostname_retries`: 4 retries after the initial attempt,
  for five attempts per query.
- `molecule_support_hostname_delay`: 2 seconds between retries.
- `molecule_support_system_bus_diagnostic_timeout`: 3 seconds per diagnostic.
- `molecule_support_system_bus_diagnostic_kill_after`: 1 second of kill grace.
- `molecule_support_system_bus_diagnostic_bytes`: 4,096 output bytes per
  diagnostic, capped before Ansible captures the command output.

The readiness commands and retry delays have a combined ceiling of 136 seconds
for both queries, excluding Ansible transport and task-dispatch overhead. The
`system` scenario's verify play also checks both actual hostname values: each
command must return zero, and its trimmed output must equal
`inventory_hostname`.

If readiness or the real role fails, the rescue captures the original task and
result before running seven read-only diagnostics. Their command-time ceiling
is 28 seconds, excluding controller and task-dispatch overhead. The report
includes `ansible_version.full`, then fails with the saved original error. This
fixture helper does not configure or restart host services, and the real system
role remains the exercised production path. It is scoped to this Molecule
fixture's readiness and failure boundary; it does not replace or change
`user_manager_bootstrap`, which checks a private systemd user manager through a
separate path. These test-only bounds do not change production service policy
or the collection boundary, so no ADR was needed.

The `system` scenario also seeds a lower-precedence journald drop-in,
`/etc/systemd/journald.conf.d/10-fixture-operator.conf`, before the role runs.
`verify.yml` asserts the managed `60-dev-env-retention.conf`'s exact per-group
directives, including the `SystemMaxFileSize` and `SystemMaxFiles` values that
stop systemd's per-file defaults from vacuuming archived history before the
size budget is reached. It also asserts `root:root` ownership and modes, and
that the seeded file remains byte-for-byte unchanged. It then runs
`systemd-analyze cat-config systemd/journald.conf` and asserts that the fixture
appears before the managed file and that the managed assignment is last for
both directives. This is source-precedence evidence only: it does not prove
which values the running daemon consumed, that retention lasted three days, or
that the drop-in survives a reboot. Those are operator checks in the
[users' guide](users-guide.md#journal-retention).
`tests/test_system_journald_role.py` pins the public defaults, argument specs,
oversettable paths and rendered template.
`tests/test_system_journald_dropin_tasks.py` pins the validation, marker and
persistence include list; `tests/test_system_journald_restart_role.py` pins the
handler and its probe, action, decision and finish units. The executed suites in
`tests/test_system_journald_behaviour.py`,
`tests/test_system_journald_recovery_behaviour.py`,
`tests/test_system_journald_interruption_behaviour.py` and
`tests/test_system_journald_limit_validation.py` cover fresh and unchanged
runs, check mode, active and inactive services, failed restarts and recovery,
pending, changed and activating marker states, the template-to-outcome
boundary, metadata-only repairs, post-probe mutations, and interrupted and
completed no-ops through `RoleHarness` with a logging fake `systemctl`. The
property tests in `tests/test_system_journald_properties.py` exercise the
declared grammar, bounds and floor expressions over generated inputs. These
suites do not prove live daemon consumption, elapsed retention or reboot
persistence.

`tests/test_molecule_hostname_readiness.py` pins the fixture wiring and bounds.
Six controlled cases in `tests/test_molecule_hostname_readiness_behaviour.py`
exercise successful retries, timeout and exhaustion, repeated convergence, and
diagnostic failures through the existing role harness. These local cases do not
substitute for a full Podman Molecule run.

The sibling `agent_tools_use_codegraph_daemon` variable defaults to the
management setting for compatibility, but clients require it to be true. Every
managed CodeGraph MCP definition sets `CODEGRAPH_ENGINE=1`; the shared launcher
resolves the invocation directory to its Git worktree root and attaches that
root to the resident engine. An external supervisor can serve these clients
only by taking over the same service name, socket path, user and cgroup
identity.

#### CodeGraph engine liveness check

`tasks/codegraph_liveness.yml` installs the check that restarts an engine which
is alive but no longer answers MCP clients (issue #429). `codegraph_engine.yml`
includes it after the engine's own start, stop and stray-process tasks, so a
managed engine is running when the timer is armed and a hand-off retires the
timer. Every install task is gated on both
`agent_tools_manage_codegraph_daemon` and
`agent_tools_codegraph_liveness_enabled`; turning either off stops and disables
the timer, keeping the units and the restart history.

The check is a stdlib-only package, `files/codegraph_liveness/`, behind the
entry script `files/codegraph-engine-liveness`. Both are installed root-owned
under `/usr/local/libexec/codegraph-liveness/` and run with `python3 -I`; as in
`codegraph-mcp`, the entry script puts its own directory on `sys.path` because
isolated mode omits it. The modules split by responsibility:

- `exchange.py` makes a client's first exchange, a `cg_attach` frame naming the
  probe workspace and one `initialize`, and maps every way of not answering to
  a fixed category (`initialize-timeout`, `socket-unavailable`, `disconnected`,
  `invalid-response`). Any line from the engine over the 1 MiB cap, complete or
  not, is `invalid-response`.
- `policy.py` is the budget's pure policy. `recent_restarts` counts every
  unexpired stamp and moves a future one to now. `HistoryRead` carries the
  recorded restarts and a `HistoryProblem` (`DAMAGED` or `UNREADABLE`), or
  `None` for a valid or absent history.
- `budget.py` is the history file adapter, keeping the wall-clock restart
  history in the service's `StateDirectory=`. `load_history` translates bad
  content (including invalid UTF-8 and timestamps that are not finite) into
  `HistoryProblem.DAMAGED` and an unreadable file into `UNREADABLE`; it never
  raises on content. `save_history` returns `False` instead of raising.
  `FileHistory` binds both to the state file.
- `check.py` decides, and does nothing else. It skips an inactive engine or one
  inside the start-up grace period. It re-reads the unit after every failed
  attempt, the last included, and skips if the PID changed or the engine
  stopped. It records a restart in the history *before* issuing it, so a
  restart that fails still spends budget, and issues no restart it cannot
  record, and saves moved future stamps even when the budget is spent. A
  damaged or unreadable history counts as empty and is named in the outcome.
  `run` returns an `Outcome`: an `OutcomeKind`, a `SkipReason` or probe failure
  category, the attempt counts, the history problem and whether a needed write
  failed. It knows neither the journal format nor exit statuses.
- `systemd.py` is the systemd adapter. `SystemdEngine` reads `ActiveState`,
  `MainPID` and `ActiveEnterTimestampMonotonic` into an `EngineState`, and
  restarts with `timeout 300 systemctl try-restart`. `try-restart` leaves alone
  a unit an operator stopped after the last reading. `outcome_line` renders an
  `Outcome` in the journal vocabulary (`history=damaged`, and
  `history=unwritable history_read=<problem>` after a failed write), and
  `journal` prints it to the service's journal stream.
- `cli.py` parses the options the role renders into `ExecStart`. None has a
  default, so a template that renders an empty value fails the run. It is also
  the composition root: `system_boundaries` binds the probe to the socket and
  workspace, the history to the state file, and the engine to the unit. `main`
  journals the run's outcome, and `exit_status` maps it through the one
  `EXIT_STATUSES` table to the documented status.

`check.run` depends only on the ports of `check.Boundaries`: `engine`
(`state()`, `restart()`), `clocks`, `probe(timeout)` and `history` (`load()`,
`save()`). Its `Settings` holds only thresholds; unit names and paths stay in
the adapters. The budget reads, decides and writes the history without a lock,
so it relies on the `oneshot` unit to run one check at a time.
`tests/codegraph_liveness_support.py` supplies a `FakeHost` that implements
every port in memory, so the decision tests in
`tests/test_codegraph_engine_liveness_check.py` touch no process or socket and
assert the returned `Outcome`; only the damaged-file test touches the
filesystem, through the real `FileHistory`.
`tests/test_codegraph_engine_liveness_clock.py` drives named sequences of
checks over a shared history at stepped wall-clock times, pinning the
clock-step policy and its limits.
`tests/test_codegraph_engine_liveness_budget.py` states the budget as
Hypothesis properties over generated check sequences, clock steps and starting
histories, alongside the `recent_restarts` window and the history file's round
trip. `tests/test_codegraph_engine_liveness_cli.py` pins the journal line and
exit status of every outcome, that `main` journals its run, and the command
line contract. `tests/test_codegraph_engine_liveness_systemd.py` pins the
`systemctl` translation and the composition root. A `ScriptedEngine` that
answers, stays silent or hangs up on a real Unix socket serves
`tests/test_codegraph_engine_liveness_exchange.py`.
`tests/test_codegraph_engine_liveness_response_cap.py` holds the response cap:
replies at, just over and far over it on a real socket, and controlled reads
that fix which read ends the line. The exchange file also covers damaged,
unreadable and unwritable history files and runs the entry script under
`python3 -I`. `ScriptedEngine.close` wakes its blocked `accept()` with a
throwaway connection and joins the thread before removing the socket.
`tests/test_agent_tools_codegraph_liveness_role.py` renders the service and
parses its `ExecStart` with the check's own `cli.parse`, so the role and the
command line cannot drift. It also requires the install loop to list exactly
the package's modules on disk, and tests the settings gate against an
independent model.

The `rocky10-codegraph-daemon` scenario proves the restart on real systemd.
Converge shortens the timeout, attempts and grace and sets an hour-long
interval; `liveness.yml` stops the timer inside a `block` before the first run,
and its `always` section starts the timer again and waits until it is `active`,
so the timer never fires on its own and is re-armed even when the phase fails.
It runs the service against the healthy stand-in and requires the engine PID to
be unchanged. It then creates `/var/lib/codegraph/fixture-unresponsive`, which
makes the stand-in's `codegraph_fixture_requests.py` read every request and
answer none. The next run must log
`outcome=restarted reason=initialize-timeout attempts=2 restarts_in_window=1`
and leave a new PID, and a run after the marker is removed must find the
restarted engine healthy. That phase is a `block` whose `always` section
removes the marker and the restart history, so a failed assertion cannot leave
the next run with a silent stand-in and a spent budget. `journal_handoff.yml`
requires the hand-off to leave the timer inactive and disabled.

Two observation rules keep that scenario from failing on a healthy host. The
engine verifier pins an identity before it judges anything: it waits, for a
bounded interval, until the unit's current `MainPID` has logged the stand-in's
`start` event and has a procfs start time. The PID plus start time is the
identity, so a recycled PID is not mistaken for the engine. It then judges one
snapshot (uniqueness, cgroup and UID from one process scan, bracketed by fresh
systemd and procfs readings). Start-up transitions and unreadable procfs
entries are retried; a replaced or exited engine, a changed `MainPID`, a second
engine, the wrong UID and the wrong cgroup fail at once. A second engine is
judged before anything else in the snapshot, so an unreadable start time
elsewhere cannot defer it to a retry in which the duplicate has already exited.
Checks that the engine is down keep their direct scans.

The responsibilities are split across small fixture modules, each with its
dependencies passed in:

- `codegraph_fixture_procfs.py` parses `stat` and `status` from a procfs root
  it is given.
- `codegraph_fixture_queries.py` holds the read-only `Readers` seam over
  systemd, the event log and procfs. A vanished or unreadable entry is a
  `Probe` value, not an exception.
- `codegraph_fixture_observation.py` holds the pure `judge` over a `Snapshot`
  and `verify_engine_owner(expected_uid, ...)`; the caller resolves the UID.
- `codegraph_fixture_timing.py` holds `Timing` (clock and sleep) and `poll`,
  shared by the verifier and the liveness reader.
- `codegraph_fixture_diagnostics.py` depends only on the procfs and process
  helpers, never on the verifier.

The liveness outcome is read by `codegraph_fixture_liveness.py`, which owns the
retry policy, the time bound and the one-line rule.
`codegraph_fixture_liveness_query.py` makes one attempt: it runs both queries,
gathers ownership evidence when needed and merges the answers.
`codegraph_fixture_journal.py` runs `journalctl` and decides attribution. Both
queries return JSON records and pass through the same rule. The
`_SYSTEMD_INVOCATION_ID` query matches one field only, so its records are
checked too. A record that names an invocation in `_SYSTEMD_INVOCATION_ID`,
`INVOCATION_ID` or both is accepted only when every field it names is the run's
ID; another run's ID, or two fields that disagree, rejects it.

A record naming no invocation is accepted only when all of these hold, each
checked on every accepted record:

- it has a `_STREAM_ID` (real stdout records carry one; a record without one
  cannot be placed on a stream and is rejected);
- its `_PID` is the run's `ExecMainPID`;
- its `__MONOTONIC_TIMESTAMP` is no earlier than the run's
  `ExecMainStartTimestampMonotonic` (a record without one is rejected);
- its stream was not seen on a record naming another invocation or a
  conflicting pair;
- its stream carried this run's ID, or, when none did, it is the only stream
  holding a record that meets the other conditions; with several candidate
  streams the choice is ambiguous and the reader fails closed;
- the scenario's run history establishes that this run's `ExecMainPID` was used
  by no earlier run (below).

The PID and timestamp conditions narrow the candidates; they do not prove which
process wrote a record, because a PID can be reused. The run history closes
that gap. `liveness_run.yml` appends `INVOCATION PID` to
`/var/lib/codegraph-fixture/liveness-runs` after each run it starts, and
`codegraph_fixture_history.py` answers whether the PID names this run alone.
The reader refuses an unattributed record, with a
`PID ownership not established` reason, when the history is missing, malformed,
does not list this run once with this PID, or shows the PID under another
invocation. Attributed records never consult it. A refused candidate is never
admitted, and the refusal is judged across both queries: it fails the attempt
only when neither the index nor the unit query attributed a line to the run, so
a reused PID beside an indexed outcome leaves that outcome standing.

Ownership means something only if the history lists every run of the unit in
the guest, so the reader checks the history against two sources independent of
it, and refuses (with the same reason) unless both agree. Agreement shows that
every start the journal recorded is in the history; it cannot show that the
journal recorded every start (see the limits below):

- the liveness timer, which `liveness.yml` stops before the first run (and
  restarts afterwards; it is stopped, not masked), must be `inactive` when the
  reader runs, since an inactive timer cannot start the unit. Before the first
  run the scenario also requires `LastTriggerUSec` and
  `LastTriggerUSecMonotonic` to be unset. They are not judged later, because
  the guest showed them set after the fixture's own manual start while the
  timer was still inactive, and `NextElapseUSec*` keeps its last value on a
  stopped timer, so neither distinguishes a timer fire from the fixture's start;
- PID 1's own start records for the unit (`_PID=1`, `UNIT=` the liveness unit
  and the unit-start `MESSAGE_ID` `7d4958e842da4a758f6c1cdc7b36dcc5`) must pair
  off with the history rows one to one, as multisets of invocation IDs: a start
  naming no `INVOCATION_ID`, a start for an invocation the history lacks, a
  listed run with no start, or a run started other than once per row refuses.
  Equal totals are not enough: rows `[A, B, C]` against starts `[A, A, C]` are
  refused.

This evidence is gathered only when admitting unattributed records changes the
result, so the ordinary attributed path makes no extra queries. After each run
`liveness_run.yml` runs the reader's own sources and `completeness_problem`
against the real guest and fails the scenario unless it prints `None`.

This reader replaced a second fix for the same flake. Issue #426's change
(#457) read the outcome with
`journalctl --identifier=codegraph-engine-liveness` after a journal cursor and
required exactly one new line carrying `outcome=`. That read binds a line to
the program, not to the run: it is correct only while nothing but the verifier
starts the unit, and it never checks that. It also reports a miss with no
attribution evidence. The reader binds each record to this run's invocation,
falls back by stream, PID and ledger only when journald names no invocation,
checks the only-the-verifier assumption against PID 1's recorded starts and the
timer baseline, and prints guest diagnostics on failure. It keeps #457's
exactly-one rule per run rather than per identifier: no attributed line is a
missing outcome, and two or more raise `DuplicateOutcomeError`, which names the
invocation and every line with the `_PID` its record carried. The identifier
read was therefore removed rather than kept beside the reader. Its cursor gave
no protection the reader lacks: the reader's window is bounded by the run's
start time and its records by the run's invocation, so an older line cannot be
counted. Two parts of #457 survive: the timer is held off inside a `block` whose
`always` re-arms it and asserts it is active again, and `journalctl --sync`
runs after each oneshot exits, before the reader's first query, so the finished
run's records are already flushed. #457's wait for an in-flight timer run is
not kept: the baseline requires that the timer never triggered, so no timer run
can be in flight.

The guarantee, stated exactly: an unattributed record is returned only if the
reader read all of the following in the same guest boot at read time: the
record is from the run's PID, at or after the run's start, on its own stream;
the history lists this run and no other run with that PID; the timer was
stopped, and had never triggered before the first run; and PID 1 logged exactly
one start of the unit per history entry, each naming that entry's invocation.
The limits: a start that left no PID 1 record (rotated out of the journal,
journal storage disabled or dropped under rate limits) cannot be seen, an
earlier process that never started through the unit cannot be excluded, and
nothing here proves the cause of the CI miss that prompted the fallback.

`systemd_run_facts` reads the PID and start and returns nothing unless
`InvocationID` still matches the run. The message must carry `outcome=` in
every case, and exactly one accepted line may carry it: the oneshot logs one
outcome per run, so a second attributed line means the reading cannot say which
result the run reached.

The rule holds across both queries, not per query. Every attempt runs the
indexed query and the unit query and merges their accepted lines, so a line
only the unit query can see (one naming the run in `INVOCATION_ID` alone, or an
admitted unattributed line) still counts beside a line the index found. A
journal entry both queries return counts once: the merge identifies an entry by
its `__CURSOR`, or, when a record carries none, by its whole content, and a
line by its place in that entry. An attempt that cannot issue both queries
before the deadline counts as no reading and is retried. The total time bound
must be finite: `read_outcome` refuses `inf` or `nan` with a `ValueError`
before the first query, because neither would ever end the poll.

The reading is a snapshot. The first attempt that finds a line decides the
result, and a record that reaches the journal after that attempt's queries is
not seen. In the scenario the oneshot has exited and `journalctl --sync` has
run before the first query, which narrows that window but does not close it:
nothing here proves journald had processed every line the run wrote, so a late
second line could still go unnoticed.

The time bound is read once per command: each query's cap is the lesser of the
per-query limit and the time left, and no query is issued when that is not
positive. An attempt that runs out of budget before querying keeps the previous
real cause rather than reporting `no matching record`. The two ownership
queries share the same deadline: the budget is re-read before each, so the
second never inherits the first's allowance, and neither starts once the
deadline has passed. An attempt that expires between them keeps the attributed
lines it has, if any, and the previous cause. A nonzero `journalctl` exit raises
`JournalQueryError` with the status and at most 300 characters of stderr, and
the final reason names it, so a broken journal is distinct from a successful
empty query. A timed-out or missing `journalctl` is likewise a failed attempt.
Another run's record, a record without an outcome and silence raise
`MissingOutcomeError`, which carries the invocation ID and the reason. Only
`main`, the command-line boundary, adds the bounded guest evidence from
`codegraph_fixture_diagnostics.py` (unit properties, the journal tail, the
engine process scan and one compact line per journal record that keeps both
invocation IDs, `_PID` and the monotonic timestamp ahead of a short message
preview) to stderr. That evidence is bounded three ways: each line is clipped
to 300 characters, each section keeps its first 40 lines and then a
`<N more lines omitted>` marker under its own heading, and the whole report
stops at 400 lines with a `<diagnostics truncated: ...>` marker. A command that
exits nonzero is reported with its status and clipped stderr, ahead of any
stdout it printed, rather than as having printed nothing. The same report is
printed by the failure handler of `verify_failure_sequence.py`, because the
container is destroyed with the scenario.

`liveness_evidence.yml` captures real-guest evidence after the healthy oneshot
has exited and asserts it, including that every `_PID=1` record for the unit
(Starting, Deactivated and Finished) carries the run's `INVOCATION_ID` and that
exactly one is the unit-start message. In the Rocky 10 guest, `systemctl show`
still reported the finished run's `ExecMainPID` (8132 in the recorded run, with
`ActiveState=inactive`) and start time; the outcome record's structured `_PID`
equalled that PID, carried `_SYSTEMD_INVOCATION_ID` and a 32-character
`_STREAM_ID` on the `stdout` transport, and was stamped after the start; that
stream held only the one outcome line, so it has no earlier line to vouch for
it; and `systemd_run_facts` ran against the real `systemctl` and agreed. This
establishes that the fallback's inputs are readable after exit and consistent
with the journal's `_PID` for an attributed record. It does not establish the
cause of a missing invocation ID: that run's record was attributed, so the
late-stream hypothesis (journald processing the stream after the unit stopped)
remains unconfirmed until a failure's attribution diagnostics show it.

The tests are layered. `tests/test_codegraph_fixture_observation.py`,
`..._liveness.py`, `..._diagnostics.py` and `..._procfs.py` are unit tests over
scripted readings. `tests/test_codegraph_fixture_properties.py` and
`..._liveness_properties.py` state the invariants with Hypothesis.
`tests/test_codegraph_fixture_behaviour.py` runs the liveness reader and the
failure-sequence script as real subprocesses with fake `journalctl` and
`systemctl` first on `PATH`, covering success and failure. The Molecule
scenario also exercises the reader's failure path in the guest: `liveness.yml`
runs it for an invocation that matches nothing and treats exit status 1 as the
passing outcome (`failed_when` on any other status), then asserts empty stdout
and the cause and diagnostics on stderr. The failure sequence's own error
handler is covered by a subprocess test that points the script at a launcher
that cannot exist, so it does not depend on the host.

The design rationale for the shared engine and its restart policy is recorded in
`docs/adrs/adr-0008-codegraph-resident-daemon.md`. The dedicated user, shared
storage and staging decisions are recorded in
[ADR 016](adrs/adr-0016-codegraph-dedicated-user.md), which supersedes ADR
008's user-scoped placement.

`codex_cli_subagent` coordinates a subagent TOML file and its registry entry in
`config.toml`. If a registry write fails after the subagent file has changed,
catch only the registry failure shape, restore both the subagent file and
registry file snapshots with `restore_snapshot`, then inspect the restore
result before failing the module at the Ansible boundary. Re-raise all other
exceptions so unexpected defects surface during testing instead of being
converted into ordinary Ansible validation failures.

## Codex Subagents

`codex_cli_subagent` manages two coordinated Codex surfaces:

- a subagent TOML file under `~/.codex/agents` or `.codex/agents`;
- a registry entry under `[agents.<slug>]` in the matching `config.toml`.

The module validates the subagent and registry data before writing. When a
registry update fails after the subagent file has changed, the module restores
the previous file snapshots, so the two surfaces do not remain partially
updated.

Definition construction is split into a validation pipeline. Use
`validate_subagent_definition_params()` for framework-independent checks such
as required present-state fields and non-blank optional model settings.
`build_validated_subagent_definition()` is the Ansible-facing wrapper: it calls
the validator, reports the first validation error with `fail_json`, and then
delegates to `build_subagent_definition()` to return the cleaned TOML mapping.
`build_subagent_definition()` applies `clean_dict()` after merging validated
managed fields with allowed `extra` values, so absent optional fields do not
leave empty TOML keys behind.

The module API accepts `mcp_servers` as a list of server names because the
shared `agent_tools` manifest selects by name. `build_subagent_definition()`
omits the `mcp_servers` key when the value is omitted or explicitly `None`. An
explicit empty list stays distinct from omission: it renders as an empty
`mcp_servers = {}` configuration mapping. A non-empty list renders as a
map-shaped `mcp_servers` TOML table with concrete per-server definitions,
matching Codex's ordinary `config.toml` schema for custom agent files.
Subagents that communicate with a planning agent should select `context_pack`;
this is the canonical MCP channel for passing structured context and artefacts
between the parent session and the spawned subagent.

Atomic write safety depends on explicit file snapshots. `FileSnapshot` stores
the previous path, content, and mode for each surface before coordinated writes
begin. `snapshot_path()` captures those values and returns a
`(FileSnapshot | None, str | None)` tuple: the first item is the snapshot on
success, and the second item is a filesystem error message on failure. On
registry failures, `restore_snapshot()` rolls the changed files back and
returns a `(bool, str | None)` tuple: the first item reports restore success,
and the second item carries the restore error message when restoration fails.
`_log_snapshot_rollback()` records rollback diagnostics, and `error_message()`
extracts the stable error text used in failure and rollback logs.
`codex_registry.py` converts those tuples into `fail_json()` calls so the
rollback primitives stay reusable outside Ansible modules.

Internally, `SubagentContext` carries the resolved subagent path, registry
`config.toml` path, and slug from `main()` into the state handlers. Keep
`_handle_present` responsible for building and writing the subagent file before
registering it, and keep `_handle_absent` responsible for removing the file and
registry entry together. `RegistryModuleProxy` wraps the active Ansible module
while registry writes run, converting registry `fail_json` calls into
`RegistryWriteError` so the handlers can restore snapshots before returning the
final module failure.

Codex subagent operations hold the `config.toml` sibling lock while taking
snapshots, changing the subagent file, updating the registry, and rolling back
after a registry failure. They hold that lock across the paired writes and call
`manage_named_toml_entry_locked`, the public entry point for a caller that
already holds it; other callers use `manage_named_toml_entry`, which acquires
the lock itself. The lock does not independently protect the subagent path from
writers using another registry or from processes that do not cooperate with the
lock.

`agent_tools` deliberately leaves
`features.multi_agent_v2.hide_spawn_agent_metadata` and
`features.multi_agent_v2.tool_namespace` unmanaged. Codex owns the defaults,
and a playbook refresh must not overwrite a user's preferences while
registering managed subagents.

## Claude Code Subagents

`claude_code_subagent` is the Claude Code counterpart to `codex_cli_subagent`.
It manages a single Markdown file with YAML front matter under
`~/.claude/agents` (user scope) or `.claude/agents` (project scope), matching
the format documented at <https://code.claude.com/docs/en/sub-agents>: the
front matter declares `name`, `description`, optional `model`, and optional
`tools`; the body is the subagent's system prompt.

The module is pure where it can be. `validate_subagent_params()` is
framework-independent: callers receive a list of error strings without needing
an `AnsibleModule`. `build_frontmatter()` returns a `(frontmatter, errors)`
tuple, and `resolve_path()` returns a `(path, error)` tuple, so the same
helpers can be unit-tested without constructing a module and without faking
`fail_json`. `main()` wires the pure helpers to `module.fail_json` so an
operator still sees the standard Ansible failure shape on error.

Identifier validation enforces the Claude Code documented contract: the regex
`^[a-z]+(-[a-z]+)*$` (held in `_IDENTIFIER_PATTERN`) applies to both `name` and
the optional `slug`. Whitespace-only descriptions are rejected, and
`extra_frontmatter` may not override the managed keys `name`, `description`,
`model`, or `tools`. The validator is exercised by both example-based unit
tests and Hypothesis property tests covering the documented identifier shape
and its complement.

Atomic write safety reuses the shared `manage_markdown_file()` helper from
`agent_config_common.py`, which renders front matter through
`render_markdown()`, writes the file atomically through
`write_text_if_changed()`, and removes the file when `state=absent` via
`remove_path()`. The slug returned in `module.exit_json` is the file stem of
the resolved path (via `_resolved_slug`), so the reported slug always matches
the actual filename even when an explicit `path` is supplied.

`agent_tools` wires the module to the neutral manifest at
`agents/subagents.yml` in the public agent-helper-scripts repository, loaded
from that repository's local checkout at runtime. The
`Configure Claude Code subagents` task resolves the per-entry `claude_provider`
mapping via `(item.providers | default({})).claude | default({})`, gates on
`claude_provider.enabled | default(false)`, and loops over the manifest with
`| default([])` so partial manifests fail softly rather than crashing the role.

Claude MCP wildcard derivation lives in `claude_dom.build_frontmatter()`, after
`mcpServers` shape validation and before managed front matter is merged. Keep
this provider-specific behaviour in the Claude domain builder; shared helpers
such as `frontmatter_common.py`, `config_markdown.py`, and `subagents.py`
remain Claude-agnostic.

## Factory Droid Subagents

The `Configure Factory Droid subagents` task provisions user-scoped Markdown
files under `~/.factory/droids` through
`df12.agent_configs.factory_droid_droid`. It uses the same neutral
`agents/subagents.yml` manifest as the Codex CLI and Claude Code tasks, mapping
`name`, `description`, and `instructions` to the module's `name`,
`description`, and `body` arguments. The optional manifest `slug` is passed
through unchanged, `state` defaults to `present`, and `scope` is always `user`.

The task runs only when `agent_tools_run_runtime_config`,
`agent_tools_factory_droid_requested`, and
`agent_tools_configure_factory_droid_runtime` are all true. The runtime gate
also ensures the manifest has been loaded and validated before the task loops;
the loop does not silently substitute an empty manifest. The module validates
that an explicit slug is a filename-only value and resolves inside the scoped
droids directory before it writes or removes a file.

The role registers the loop results and offers a bounded verbosity-one
diagnostic for each droid: its name, whether the module changed it, and the
managed path. Keep the instructions body out of this optional diagnostic so
increased-verbosity output does not disclose deployed prompts.

## Subagent scripts

The optional `agent_tools_subagent_scripts` manifest key is described in the
[users' guide](users-guide.md#subagent-scripts). Its schema is shared with the
installer in agent-helper-scripts, which serves hosts that Ansible does not
manage, so change the two together.

The role splits the work into five task files, each included under
`agent_tools_run_runtime_config`:

- `subagent_scripts_check.yml` validates the declared list and refuses the name
  of an executable the role uses in `~/.local/bin`. When the role gains one,
  add it to `agent_tools_helper_executables` or
  `agent_tools_reserved_executables` in `vars/main.yml`.
- `subagent_scripts_paths.yml` refuses a directory or, for a present script, a
  link to one at a destination, and checks that every present source is a file.
- `subagent_scripts_containment.yml` checks that every present source resolves
  inside the checkout. It runs `realpath --canonicalize-existing` on the
  managed host, in check mode too, so the host must provide the GNU coreutils
  `realpath`.

  The three checks run in that order straight after the manifest load. Only the
  repository checkouts are written earlier.
- `subagent_scripts_install.yml` copies the present scripts from the managed
  host's checkout (`remote_src: true`), before the first agent render loop.
- `subagent_scripts_retire.yml` removes the `absent` names after the last render
  loop, so a failed render leaves the old scripts in place. A new render loop
  must go above this include.

Each task file lists its inputs at its top. `main.yml` alone decides the
dry-run policy. `agent_tools_subagent_manifest_deferred` marks a dry run on a
host without the checkout, which cannot read the manifest because check mode
does not clone: `main.yml` then reports this and supplies an empty manifest,
only when `agent_tools_clone_remote_repos` is true; a real run still fails.
`agent_tools_local_bin_available` says whether the copies can run, and a dry
run that skips them reports it.

`tests/test_agent_tools_subagent_scripts_properties.py` evaluates the check
file's assertion expressions over generated inputs.
`tests/test_agent_tools_subagent_scripts.py` runs the role's own tasks against
a temporary home, and `tests/test_agent_tools_subagent_scripts_check_mode.py`
runs them as a dry run. `tests/test_agent_tools_subagent_scripts_names.py`
checks that a name the role uses is refused. All three use the harness
described under [Test Utilities](#test-utilities), whose task selection
`tests/test_agent_tools_subagent_scripts_harness.py` covers. The `rocky10`
Molecule scenario covers installation, removal, idempotence and a missing
source.

## Firecrawl MCP

The Firecrawl MCP integration is split across two roles:

- `node_packages` installs the `firecrawl-mcp` Bun package and links
  `~/.local/bin/firecrawl-mcp` to the Bun global executable.
- `agent_tools` registers the Codex, Claude Code, and Cursor MCP servers and
  passes `FIRECRAWL_API_KEY` from its `agent_tools_firecrawl_api_key` argument.
  An assertion before the first Firecrawl task fails the role, naming the
  argument, when it is empty. `ansible/group_vars/all/agent_tools.yml` maps the
  vaulted `firecrawl_api_key` onto it.

Each Firecrawl task uses `no_log: true` because the MCP environment contains a
secret. Tests assert this on the secret-bearing task blocks themselves, not by
searching the whole role file.

## node_packages Role

The `df12.workstation.node_packages` role owns the concrete Bun package
profile. The default profile installs these developer-facing commands:

- `@earendil-works/pi-coding-agent`, which provides the `pi` command and does
  not require post-install trust;
- `@astudioplus/codegraph-mcp`, which provides `codegraph-mcp` and requires
  trusted post-install execution for its native server setup.

Both commands are published in Bun's global bin directory and are expected on
the managed shell `PATH`. The task "Install Node packages globally via bun"
sets that directory to `~/.bun/bin` through `global_bin_dir`, because later
tasks run and link commands there. A `BUN_INSTALL_BIN` in the environment of
the Ansible run does not change it. Keep the package selection in
`ansible/ansible_collections/df12/workstation/roles/node_packages/tasks/main.yml`.
When changing a package's lifecycle behaviour, update its `trust_postinstall`
and `trust_postinstall_reason` fields and the corresponding assertions in the
Rocky 10 Molecule scenario. The `mcp_cli` role depends on `codegraph-mcp`, so
preserve the `node_packages`-before-`mcp_cli` ordering in `ansible/site.yml`.
The site playbook also runs `node_packages` before `agent_tools`, which is
required because the engine's root entry point stages the CodeGraph native
server that `node_packages` installs globally.

The role links `~/.local/bin/tsc` to `~/.bun/bin/tsgo`, the executable that Bun
publishes for `@typescript/native-preview`. Do not point the link at
`~/.local/bin/tsgo`: nothing creates that file.
`tests/test_node_packages_tsc_link.py` runs the whole role with the real
`bun_global` module and the Molecule scenario's `fake-bun.py`. It starts from
an absent link and from a dangling one, runs `tsc --version`, repeats the run,
and covers check mode and an inherited `BUN_INSTALL_BIN`. Its `home` fixture
installs `fake-bun.py` as the owner's own `~/.bun/bin/bun`, where the role
looks for the runtime. The helpers in `tests/test_fake_bun_utils.py` do not fit
here: they load the `agent_tools` scenario's fake Bun, which does not answer
`tsc --version`.

The role bootstraps Bun itself from a pinned, checksummed release archive
rather than the upstream `curl | bash` installer. That download follows the
external-artefact policy: `node_packages_download_timeout`,
`node_packages_download_retries`, and `node_packages_download_delay` bound it,
and the archive is staged in a temporary directory that an `always` section
removes whether or not the download succeeded.

`node_packages_bun_version` currently pins Bun `1.4.2`. The role reads
`~/.bun/bin/bun --version`, including in check mode, and installs the pinned
archive when Bun is absent or older. Equal and newer versions remain untouched.
Check mode reports a pending installation without staging or downloading it.
The read-only probe fails if the existing executable cannot report a version;
it does not silently replace a broken installation. The version decision and
complete archive installation are covered by
`tests/test_bun_runtime_upgrade.py` through the local role harness. Its
Bun-only fixture serves a checksummed archive from localhost, preserves the
production task sequence, and stubs only unrelated global package work. Keep
the fixture scoped to runtime installation tests; package lifecycle tests use
the existing fake Bun fixture. Its private postcondition helper is scoped to
this Bun runtime test's staging cleanup and check-mode message assertions. At
verbosity 1, the role reports the installed state (`absent`, `older`, `equal`,
or `newer`), target version, install decision and check-mode flag. The named
download task reports archive failures through Ansible's normal task output.

## Optional Playwright MCP wrapper

The Playwright MCP server runs inside a rootless Podman container. Rather than
embed a `podman run ... bash -lc 'npx @playwright/mcp@latest'` blob in every
client's MCP stanza, the bootstrap lives in a single shipped Bash wrapper,
`ansible/ansible_collections/df12/workstation/roles/agent_tools/files/playwright-mcp-podman`.
The `agent_tools` role installs it at `agent_tools_playwright_wrapper_path`
(`~/.local/bin/playwright-mcp-podman`, mode `0755`) for independently managed
client configurations. The role does not add Playwright to managed agent MCP
inventories or remove existing independently managed entries.

The wrapper exists for three reasons:

- Standard-output cleanliness. The stdio MCP transport multiplexes the protocol
  over the child process's standard output, so a stray `podman pull`,
  `npm install`, or `playwright install` line corrupts the handshake. The
  wrapper redirects every bootstrap step to standard error (`1>&2`) and `exec`s
  the MCP server so it inherits a pristine standard output. The
  `test_wrapper_script_redirects_bootstrap_output_to_stderr` and
  `test_wrapper_script_keeps_stdout_clean` tests in
  `tests/test_playwright_wrapper_script.py` pin this invariant by static
  inspection.
- Version alignment. Installing `@playwright/mcp` into a persistent mounted npm
  project lets the MCP package and its matching browser revision refresh
  independently of the base image.
- Manual configuration consistency. Independently managed client entries can
  point at one wrapper instead of embedding a `podman run` command.

Because several clients can launch the wrapper at once, the bootstrap is
serialized with an exclusive `flock` on `${STATE_DIR}/bootstrap.lock`, held
only around the image pull and the npm/playwright install so concurrent writes
to the shared image store and work project cannot interleave. The wrapper
registers an `EXIT` trap that releases the lock and closes the descriptor, so a
bootstrap failure under `set -Eeuo pipefail` still unblocks waiting sessions
rather than leaving the lock acquired. The lock is also released explicitly
before the long-running `exec podman run` serve step; the trap then no-ops on
the already closed descriptor.

**Failure modes and diagnosis.** When the wrapper exits non-zero, the `ERR`
trap logs the failing line number and exit code to standard error before the
`EXIT` trap releases the lock. Look for lines of the form
`HH:MM:SS [playwright-mcp-podman] command failed at line N with exit code N` in
the MCP client's captured standard error. Common failure boundaries are:
`podman pull` (registry unreachable or rate-limited — check network
connectivity and the image name in `PW_MCP_IMAGE`); `npm install` or
`playwright install` (network or disk-space failure inside the container — check
`journalctl` for OOM events and available disk in
`~/.local/state/playwright/`); and the serve `exec podman run` (missing mount
sources or SELinux denial — check `podman info` and `ausearch -m avc`).
Elapsed-time log lines for each long operation (image pull, npm/playwright
install) are emitted to the same stderr stream and help distinguish
slow-but-successful runs from failures.

Site-local policy stays in the `agent_tools` defaults, honouring the collection
boundary through `agent_tools_playwright_wrapper_path`. Operators configuring
Playwright independently should choose any client-specific timeout settings.

## Factory Droid Custom Models

`factory_droid_model` manages one entry in Factory Droid's `customModels` list
inside `~/.factory/settings.json`. Entries are keyed by the provider model ID,
which lets the module update or remove one custom model without replacing other
user-managed models.

The `agent_tools` role uses this module to configure the DeepSeek Anthropic API
endpoint at `https://api.deepseek.com/anthropic` for `deepseek-v4-pro[1m]` and
`deepseek-v4-pro`. The API token comes from the `agent_tools_deepseek_api_key`
argument (the site maps the vaulted `deepseek_api_key` onto it), an assertion
before the task fails the role, naming the argument, while it is empty, and the
task must keep `no_log: true` because the rendered model entry contains the
token.

## Cursor CLI Role

The `cursor_cli` Ansible role installs the Cursor `cursor-agent` binary from
the official Linux and WSL installer script. The role is idempotent: the shell
task declares `creates: ~/.local/bin/cursor-agent`, so the installer runs only
when the binary is absent.

The role must appear before `agent_tools` in `site.yml`. This ordering ensures
the `cursor-agent` binary exists before `agent_tools` configures Cursor MCP
servers and skills.

## Infrastructure tooling in check mode

The `infra_tools` role runs its read-only TFLint and Conftest version probes in
check mode and reports planned installations. It skips their download and
extraction blocks because `tempfile` cannot create staging paths in check mode.
Each probe first checks whether its executable exists without reading its
contents. An absent executable is a planned installation. If an existing
executable cannot report its version, the dry run fails with its return code,
standard error, and command message instead of treating the probe error as a
planned upgrade. Normal deployment keeps the existing replacement decision.

A missing or outdated binary is planned only after the role validates its
release pins. Each tool's assertion runs in both modes whenever that tool needs
installation: a missing architecture mapping, or an empty checksum for the
selected architecture, fails the run with the pin diagnostic before that tool's
archive is staged, downloaded, or installed. The validation is per tool, so a
valid TFLint installation can still run before Conftest's pins are checked. A
matching installed version skips the assertion and reports no change.

The installer scenarios for `shellcheck`, `dafny` (fresh and version repair),
and `infra_tools` run Molecule's `check` action before convergence and again
after idempotence. This invokes the converge playbook with `--check`, matching
the `ansible_check_mode` boundary used by `make check`. Check-only pre- and
post-tasks compare the managed paths' existence, contents, permissions, and
timestamps, excluding access time because read-only probes may update it. The
assertions also distinguish a pending installation or upgrade from an
already-converged tool. Dafny's fixture command log must remain unchanged.

`ansible/ansible_collections/df12/workstation/roles/infra_tools/molecule/rocky10/`
owns local checksummed TFLint and Conftest archives and a preinstalled fixture
OpenTofu RPM. These substitutes are scoped to the archive installation and
dry-run contracts; they avoid external release and repository availability
while exercising the complete role. The scenario also requires dry runs and
successful installers to leave no new archive staging directories. The separate
`rocky10-update` scenario seeds older TFLint and Conftest executables before
the first check action. It verifies that both upgrades are planned without
changing the installed files, then installs the pinned builds and checks the
settled state after idempotence. The infrastructure scenarios keep an
`expected-state` marker under their fixture directory: preparation records
absent or outdated tools, and only a successful real convergence records the
pinned state. Before each dry run, an independent fixture probe verifies the
marker against the installed binaries. After the role, assertions use that
fixture state to check query execution, return codes, exact output, and planned
changes; they never derive the expected plan from the role's query result. The
dry-run path snapshot includes the marker so the role cannot change its oracle
during a check.

Preparation is repeatable on an existing container. It derives the marker
rather than assuming a bare instance: it stats both installed paths, runs
`--version` only where the path exists, and records `pinned` only when both are
executable regular files whose output exactly matches the fixture's current
TFLint and Conftest version lines. Any other pair — one missing, one stale, a
failed probe, or a changed version — has both executables removed first and is
recorded as `absent`, so the marker can never claim a pair that is not
installed. The `rocky10-update` scenario imports the shared preparation and
then reseeds its own `0.1.0` executables and `outdated` marker, which stays
consistent with what it installs.

Each local archive is rebuilt from its source when its published bytes no
longer match. Preparation hashes the source script and the archive's root
member — read through `bash -o pipefail` and `sha256sum` — and treats a
missing, unreadable, corrupt or partial archive, or a missing member, as stale.
Matching bytes are not sufficient on their own: a member marked as a symlink, a
ZIP whose integrity test fails, or a tar stream missing its end-of-archive
blocks can hash like the source and still extract into something the role
cannot install. Preparation therefore also requires a valid container, an
executable regular root member, and, for the tar stream, the zero
end-of-archive blocks. The archive must list exactly its declared root member:
both readers concatenate every entry carrying that name, so a duplicate entry
could supply the bytes the source hash expects while extraction used an
earlier, unusable entry, and a later symlink entry can replace the checked
regular file on extraction. A stale archive is built into a staging file beside
the published one and renamed over it, so a reader sees either the previous
archive or the complete new one, and a failed build leaves nothing
half-published. An unchanged rerun rebuilds nothing and keeps every checksum.
The structure checks read the archive path and member from shell positional
arguments rather than interpolating them into the command text, so a fixture
root containing spaces cannot split an archive path and mark a valid archive
stale. The retained-instance experiment forces two preparations under such a
root and requires the second to leave both archives in place, which a byte
comparison alone cannot show because a rebuild of the same source reproduces
the same bytes. `molecule/rocky10/fixture_archives.yml` keeps serving whichever
bytes the published archives now hold.

## vk_watch Role

The `vk_watch` role installs a GitHub App's private key and names the App, so
that `vk watch` can authenticate as it. It acts only when both
`vk_watch_app_id` and `vk_watch_private_key` are set. Clearing them later
leaves the installed files in place.

The role pipes the key to `openssl pkey` and refuses a value that `openssl`
cannot read, before any task that writes to the host. `copy` with `validate` is
not enough: it replaces a symlinked destination with an empty file before it
validates. The tasks that handle the key set `no_log`, so a separate assertion
reports the refusal.

`tests/test_vk_watch_role.py` runs the role through the role harness against a
temporary home. Its property tests check that no generated damage replaces an
installed key, and that any positive App ID is written intact. The Rocky 10
scenario, `make molecule-scenario-vk-watch-rocky10`, covers another account's
home and checks that Ansible never prints the key. `make test-podman` includes
it, and `make molecule-cleanup-vk-watch-rocky10` removes its container.

## ShellCheck Role

The `shellcheck` role installs ShellCheck from a pinned upstream binary release
because it has no package in the Rocky 10 DNF repositories and is not a Rust
crate. It runs in the `servers` play in `site.yml`, after `packages`, and
writes to system locations, so it escalates privileges.

The release is pinned in
`ansible/ansible_collections/df12/workstation/roles/shellcheck/defaults/main.yml`:

- `shellcheck_version` pins the upstream version (currently `0.10.0`).
- `shellcheck_arch_map` maps `ansible_architecture` (`x86_64`, `aarch64`) onto
  the upstream asset suffix; unmapped architectures resolve to an empty
  `shellcheck_arch` and fail the role's opening assertion.
- `shellcheck_checksums` holds the per-architecture `sha256:` checksums, keyed
  by resolved architecture, and must be updated together with
  `shellcheck_version`.
- `shellcheck_download_timeout` (default `30`) bounds each request in seconds,
  `shellcheck_download_retries` (default `3`) bounds retries for transient
  archive-download failures, and `shellcheck_download_delay` (default `5`) sets
  the delay in seconds between retries.
- `shellcheck_install_root` (`/opt/shellcheck`) and `shellcheck_bin_dir`
  (`/usr/local/bin`) control the versioned install directory and the PATH entry.

The task flow ensures `xz` is present, then downloads the official
`linux.<arch>.tar.xz` with `get_url` checksum verification, extracts the binary
into `/opt/shellcheck/<version>/shellcheck`, removes any legacy DNF-managed
`shellcheck` RPM, publishes `/usr/local/bin/shellcheck` as a symlink, and
asserts `shellcheck --version` reports the pinned version. Download and
extraction run inside a `block`/`rescue`: extraction is conditioned on the
registered download result (`shellcheck_download is succeeded`) so the
dependency between the fallible tasks is explicit, and the `rescue` emits the
resolved URL, checksum, and download result before re-failing. A verbosity-gated
`debug` task reports the resolved release source and the download/extraction
state for `-v` diagnostics. Failed checksum-verified archive downloads are
retried within the configured bound, with the configured delay between
attempts; the request timeout bounds each attempt, so a stalled connection
cannot outlast the retry budget. The download and extraction are guarded by a
`stat` check on the installed binary, so re-runs are idempotent.

Check mode skips the version command and its dependent assertion because the
planned binary installation and symlink changes have not taken place. On a
fresh host it reports the pending install and skips download, extraction, and
publication of a link whose source is still absent. An existing pinned binary's
PATH link can still be inspected in check mode. The separate `rocky10-link`
Molecule scenario stages the pinned binary without its PATH link in `prepare`.
Its first check action requires the role to report link publication while
leaving every managed path unchanged; normal convergence then publishes the
link, and the second check action verifies the settled state.

The Molecule scenario at
`ansible/ansible_collections/df12/workstation/roles/shellcheck/molecule/rocky10/`
exercises the upgrade path: `prepare.yml` builds and installs a stand-in
`shellcheck` RPM that owns `/usr/bin/shellcheck` (ShellCheck has no real Rocky
10 package), and `verify.yml` checks ShellCheck with `command -v shellcheck` and
`shellcheck --version`, asserts the PATH symlink targets the versioned install
directory, and asserts both the legacy RPM and its `/usr/bin/shellcheck` are
gone.

## bash_completion Role

The `bash_completion` role installs bash-completion from a pinned RPM built by
the `leynos/bash-completions-rpm` release pipeline. The Rocky 10 repositories
ship 2.11, which predates the `_comp_` API and the on-demand loader that
current completion scripts expect. It runs in the `servers` play in `site.yml`,
after `packages`, and writes to system locations, so it escalates privileges.

The release is pinned in
`ansible/ansible_collections/df12/workstation/roles/bash_completion/defaults/main.yml`:

- `bash_completion_version` and `bash_completion_rpm_release` pin the upstream
  version (currently `2.18.0`) and the RPM release (`1.el10`).
- `bash_completion_release_tag` selects the GitHub release (currently
  `v2.18.0-1`) the asset is fetched from.
- `bash_completion_evr` is the expected `Epoch:Version-Release`
  (`1:2.18.0-1.el10`). The rebuild keeps the distro's `Epoch: 1`, so the pinned
  package upgrades cleanly over the Rocky RPM and `dnf upgrade` does not
  supersede it.
- `bash_completion_checksum` holds the `sha256:` checksum of the release asset
  and must be updated together with `bash_completion_release_tag`.
- `bash_completion_download_timeout` (default `30`),
  `bash_completion_download_retries` (default `3`), and
  `bash_completion_download_delay` (default `5`) bound the release download,
  following the external-artefact download policy above.

The task flow follows the `shellcheck` role's pinned-release pattern. It
queries the installed EVR with `rpm -q`, and only when that differs from the
pinned EVR does it download the asset with `get_url` checksum verification,
install it via DNF, and remove the downloaded file. The download carries the
policy's explicit request timeout and retries until its registered result
succeeds, so a slow or briefly unavailable GitHub release does not fail the
converge on the first attempt; exhausting the retries still fails the
deployment through the block's `rescue` diagnostics. The release RPMs are
unsigned, so the DNF step sets `disable_gpg_check: true`; integrity is enforced
by the checksum on the download instead. Download and install run inside a
`block`/`rescue`: the install is conditioned on the registered download result
(`bash_completion_download is succeeded`), and the `rescue` emits the resolved
URL and download result before re-failing. A verbosity-gated `debug` task
reports the resolved release source for `-v` diagnostics.

Check mode is handled explicitly. `get_url` does not write its destination under
`--check`, so the DNF step would have no file to install; the role instead
reports the pending install and skips both the install block and the closing
verification, which would otherwise assert against state check mode has not
changed.

The Molecule scenario at
`ansible/ansible_collections/df12/workstation/roles/bash_completion/molecule/rocky10/`
exercises the upgrade path: `prepare.yml` installs the distro bash-completion
first, so the converge upgrades a DNF-managed older release rather than
installing onto a bare host. The scenario deliberately has no `verify.yml` or
Molecule `verify` step. Instead,
`tests/test_bash_completion_provisioning_behaviour.py` observes the live
container and checks the installed EVR, the pinned version reported by an
interactive shell, and on-demand `_comp_load` registration.

The `bash_completion` part of `make molecule` runs in four stages. It first
destroys any stale instance, then runs the Rocky 10 scenario with
`--destroy=never` so the container remains available for the live assertions.
It invokes the BDD suite through `MOLECULE_BDD_RUN`, the same locked
`tools/molecule-bdd` environment that `make test` and `make typecheck` use. The
equivalent direct command is:

```console
PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1 UV_CACHE_DIR=.uv-cache \
  UV_TOOL_DIR=.uv-tools PYTHONPATH=ansible uv run --locked \
  --project "$PWD/tools/molecule-bdd" --python 3.12 \
  pytest -v tests/test_bash_completion_provisioning_behaviour.py
```

The project's manifest limits pytest to `>=8,<9.2` because pytest-bdd 9.0 uses
an internal fixture attribute removed in pytest 9.2. The committed lock already
holds a release inside that range; the bound is what stops a later `uv lock`
from resolving past it. Lift it when a pytest-bdd release supports pytest 9.2.

The target passes `MOLECULE_INSTANCE_SUFFIX` and `CONTAINER_DRIVER` to
Molecule. The suffix is generated automatically to keep concurrent container
names distinct; override it when a stable name is needed. `MOLECULE_DRIVER`
selects Podman or Docker (it defaults to Podman when available), and `MOLECULE`
selects the Molecule executable. The `UV`, `UV_ENV`, and `PYTHON_VERSION`
Makefile variables select the `uv` executable, its cache/tool environment, and
the Python interpreter (default `3.12`). `make test-podman` replaces `MOLECULE`
with the `uv` runner, which supplies Ansible Core, Molecule, and the selected
`molecule-plugins` driver. The BDD command receives
`BASH_COMPLETION_MOLECULE_INSTANCE` as
`bashcomp-rocky10-<MOLECULE_INSTANCE_SUFFIX>`; when running it directly, set
that variable or provide `MOLECULE_INSTANCE_SUFFIX` so the test can derive the
container name. Set `CONTAINER_DRIVER` when the runtime is not Podman.

The target's exit trap destroys the live instance after the BDD suite whether
the suite succeeds, fails, or is interrupted. A `cleanup_done` guard makes this
destruction happen once, so the signal and normal-exit paths cannot
double-clean the container.

## uv_tools Role

The `uv_tools` role installs user-scoped Python CLIs through
`df12.packaging.uv_tool`. It first ensures `uv` is available, then converges
the required tools in one module run (the module's `tools` vector) with the
explicit `uv_path` set to the `uv_tools_uv_path` role variable. The default is
`{{ ansible_facts['user_dir'] }}/.local/bin/uv`; override it for hosts that
install `uv` somewhere else. The `uv_tools_man1_dir` default follows
`$XDG_DATA_HOME/man/man1`, falling back to `~/.local/share/man/man1`, and may
be overridden for an alternative user manpath.

The uv-managed tool declarations omit version and immutable-commit constraints.
The `uv_tool` module consequently accepts any installed version as satisfying
`state: present`. This is intentional so a user's tool update is not
overwritten or rolled back when the playbook is applied again. Released tools
use their PyPI package names. The one Git-sourced tool, the post-turn quality
stop hook, is the exception and is pinned; see
[Post-turn quality hook pin](#post-turn-quality-hook-pin). The uv executable
itself is a separately checksummed bootstrap runtime; its executable-file
presence guard also preserves a user-updated installation.

Before the install loop, the role reads `uv-receipt.toml` from the directory
reported by `uv tool dir`. It removes `git-donkey` and `lading` only when their
receipt records a Git source, and removes the obsolete `nixie` environment. The
following install loop then replaces them with the `git-donkey`, `lading`, and
`nixie-cli` PyPI packages. A receipt already naming a registry requirement is
left untouched, preserving the floating-version contract.

The role deliberately detects `uv` with `ansible.builtin.stat` against
`uv_tools_uv_path` instead of probing `PATH`. Ansible tasks run in a non-login,
non-interactive environment, so user profile additions such as `~/.local/bin`
are not reliable during role execution. The installer block runs only when the
configured path is missing, is not a regular file, or is not executable; a
stale directory, truncated file, or other corrupt fixture therefore triggers
repair instead of suppressing installation. A verbosity-gated debug task
reports the resolved path, stat result, and install decision for `-v`
diagnostics.

`uv_tools` bootstrap is expected to run serially per host/user. The role does
not take an in-role lock around the `stat`-then-install sequence; if multiple
automation entrypoints can target the same host and user concurrently,
coordinate them with a host-local guard, such as a file lock around the role
entrypoint, so concurrent uv archive extraction and `uv tool` provisioning do
not race. `serial: 1` only serializes hosts within one playbook run; it does
not protect the same host/user from independent automation runs started
elsewhere.

When installation is required, the role downloads the pinned uv release archive
from `uv_tools_uv_download_url`, verifies it with `uv_tools_uv_checksum`, and
extracts `uv` and `uvx` into `{{ uv_tools_uv_path | dirname }}`. The download
carries the external-artefact policy's explicit request timeout
(`uv_tools_download_timeout`) and retries (`uv_tools_download_retries`,
`uv_tools_download_delay`) until it succeeds. The download and extraction are
registered, and the installer block has a `rescue` section that reports the
resolved path, URL, checksum, and registered module results before failing the
play. The `always` section removes the temporary download directory so failed
and successful attempts leave no staging files behind.

### Diagnostics

Run the play with `-v` to show role-level diagnostics. The install task
registers `uv_tools_tool_results`, and the `Report uv tool install results`
task prints its `results` list, one `df12.packaging.uv_tool` result per tool,
at verbosity level 1. Use this payload to confirm which tool changed, which
command ran, and which version was detected before or after the operation.

The role also runs `{{ uv_tools_uv_path }} tool list` after provisioning and
registers the result as `uv_tools_installed_tools`. The
`Report uv-managed tool inventory` task prints `stdout_lines` at verbosity
level 1 so an operator can see the final uv-managed inventory in the same play
output as the install decisions. Treat a failure in this task as a post-deploy
verification failure: the role may have installed tools, but the managed `uv`
inventory could not be queried reliably.

The `uv_tool` modules emit structured module logs when Ansible exposes
`module.log`. Each log message is JSON with this stable shape:

```json
{
  "action": "present",
  "changed": true,
  "name": "ruff",
  "operation": "uv_tool",
  "state": "present",
  "version": "0.15.0"
}
```

Use the `operation` field to filter for uv-tool events. `action` is `present`,
`absent`, or `unchanged`; `state` records the requested final state; `changed`
matches the module result; and `version` records the installed or previous
version when one is known. In production, collect these messages through the
active Ansible logging path, such as the configured callback output, syslog, or
journal integration.

The role installs Ansible workflow tools:

- `ansible`, with executables linked from `ansible-core` and `ansible-lint`,
  for ad hoc Ansible commands, `ansible-playbook`, and Python package
  availability;
- `molecule`, with `molecule-plugins[podman]`, for local role scenario tests
  that use the Podman driver;
- `ansible-lint`, for playbook and role linting.

It also installs the broader Python tooling used by this repository and the
managed host workflow:

- `ruff`, for Python formatting and linting;
- `pyrefly`, `ty`, and `basedpyright`, for Python type checking;
- `yamllint`, for YAML linting;
- `copier`, for project templating;
- `mbake`, for Makefile validation;
- `pyscn`, for static analysis of Python structural problems, unused code and
  excessive cyclomatic complexity;
- `py-spy`, for sampling Python processes without code instrumentation;
- `repomix`, for repository packaging;
- `python-slugify`, for slug generation;
- `git-donkey`, `nixie-cli`, and `lading`, from PyPI;
- `post-turn-quality-stop-hook`, from its Leynos Git repository at a pinned
  commit.

The `git-donkey` wheel stores its section-one manual pages under the isolated
tool environment. After installation, one `df12.packaging.uv_tool_links` call
discovers those files below `$(uv tool dir)/git-donkey/share/man/man1`, creates
`uv_tools_man1_dir` and creates corresponding symlinks under it. A destination
that is neither free nor already a symlink belongs to the operator and is left
alone. This keeps `man git-donkey`, `man git-plonk`, and the other packaged
command pages discoverable through the user's standard manpath.

After installation, `pyscn` is available on the managed user's `PATH` as
`pyscn`.

### Batched module interfaces

The role makes one remote module call where it used to loop, because each loop
item costs a remote dispatch on every converge. The interfaces, in the order
the role uses them:

- `df12.agent_configs.molecule_rocky_repo_rewrite` is for Molecule
  fixtures only and fails unless one of `container_markers` exists. It takes
  `directory`, `patterns` (file-name globs, `rocky*.repo` by default),
  `substitutions` (entries with `regexp` and `replace`, applied in order, with
  `ansible.builtin.replace` group references) and `container_markers`. Every
  regexp compiles before any file is read, so a bad one changes nothing. A file
  is written atomically, keeping its mode and owner, only when its text
  changes, and check mode writes nothing. Files are read and written without
  newline translation, so a `\r` before a line end reaches the regexp. The
  result lists `files` in name order, each with `path`, `changed` and
  `replacements`, the match count of each substitution across the whole file
  (every section counts). A read, decode or write error fails the run with the
  files already completed in `files`.
- `df12.packaging.uv_tool` accepts `tools` (entries with the per-tool options)
  or `names` (bare names) instead of `name`. It decides from one `uv tool list`
  snapshot taken before the first tool (each tool owns its own inventory entry,
  and the single-tool path's confirmation reads still follow a change),
  converges each tool in order with the single-tool decisions, commands and
  failure messages, and returns `results`, one entry per tool. A malformed
  vector (empty, blank or repeated names) fails before anything changes, and
  the first failing tool ends the run with `failed_tool` and the `results` of
  the tools before it. The batch and the single-tool options are mutually
  exclusive.
- `df12.packaging.uv_tool_receipt_info` is read-only. It reports, per named
  tool, whether `uv-receipt.toml` exists and its text. What a receipt means,
  such as a Git source that needs migrating, stays in the role.
- `df12.packaging.uv_tool_links` creates the destination directory and links
  each matching regular file. It replaces stale or dangling links atomically
  and never touches an operator-owned file or directory, which it reports as
  `preserved`.
- `df12.agent_configs.path_stat_info` observes a vector of paths with
  `ansible.builtin.stat` field names, for scenario verifiers. It reports what
  is on disk; the expectation stays in the verifying play.
- `df12.packaging.cargo_binstall` accepts `names` or `crates` (entries with
  `version`, `git`, `tag`, `locked` and `force`) instead of `name`, and
  `df12.packaging.bun_global` accepts `packages` (entries with `spec`,
  `version`, `trust_postinstall`, its reason, and `enabled`). Both reuse the
  single-item convergence through `batch_converge`, which turns each item's
  `exit_json` or `fail_json` into a result: `results` holds one entry per item
  in request order, a disabled Bun entry is `skipped`, and the first failure
  ends the run with `failed_crate` or `failed_package` and the earlier
  `results`. Validation, mutual exclusion and check mode follow the `uv_tool`
  rules. The `node_packages` and `rust_crates` roles make one call each, and
  `agent_tools` reads the Lody package change from the Bun `results` by `name`.
  The Weave probes keep their two-item loops because each runs a different
  binary.

### Post-turn quality hook pin

`uv_tools_post_turn_hook_rev` is the single place that names the commit of the
hook's `v0.1.0` tag, with `uv_tools_post_turn_hook_repository` beside it.
`tests/test_uv_tools_hook_pin.py` fails when the value is not a full lower-case
commit or when the commit appears in any other file under `ansible/`, so the
Molecule scenario reads it from the role defaults instead of repeating it.

Bump procedure:

1. Resolve the release tag to its commit with
   `git ls-remote https://github.com/leynos/post-turn-quality-stop-hook 'refs/tags/<tag>^{}'`.
   An annotated tag needs the peeled `^{}` line; a lightweight tag has only
   the plain ref.
2. Replace `uv_tools_post_turn_hook_rev` and the tag named in its comment.
3. Run the gates and the `uv_tools` Molecule scenario. No test or fixture needs
   editing for a bump.

`uv_tool` treats any installed tool as current when no `version` is given, and
the hook's package version does not change between two commits, so the module
cannot detect a stale source by itself. The role decides instead, because the
receipt is per-tool evidence: it reads
`$(uv tool dir)/post-turn-quality-stop-hook/uv-receipt.toml`, requires
`git = "<repository>?rev=<commit>"`, and follows the console-script path the
receipt records (`install-path`) to require an executable regular file. It
passes the result to the new `reinstall` option of `uv_tool`.

This extends the shared module rather than copying the `admission` role's
task-level `uv tool install --reinstall --force` command. The module already
owns command construction, check mode, `--diff` reporting and failure
diagnostics, so a caller that has its own staleness evidence reuses them, and
the receipt policy stays out of the module, which would otherwise have to learn
every tool's source model. `reinstall: true` runs
`uv tool install --force --reinstall` without a separate uninstall. That does
not make the replacement atomic: uv can remove the old executables, or recreate
the tool environment, before writing the new ones, so the hook can be briefly
absent. An agent turn that ends in that window can fail to run the hook. The
role reinstalls only when the receipt does not record the pinned commit or the
command is missing or not executable, so the window arises on a pin change or a
repair, not on every run.

The scenario's `prepare.yml` seeds an unpinned install, so the first converge
exercises the migration. `verify.yml` asserts the receipt records the pin, that
a second converge changes nothing, and that an unpinned receipt or a missing
console script is repaired once.

### fake-uv Concurrency Model

The `uv_tools` Molecule scenario uses `files/fake-uv.py` as a deterministic
stand-in for `uv tool` commands. The fixture serializes state reads and
mutations with an exclusive `fcntl.LOCK_EX` advisory lock on a `.lock` sibling
of the state file. Lock acquisition uses non-blocking retries and fails after
the configured timeout instead of waiting forever.

A `tool list`, `tool install` or `tool uninstall` command that cannot take the
lock within `UV_FAKE_LOCK_TIMEOUT_SECS` logs one ERROR record and prints
`fake uv tool <subcommand> failed: <reason>` to standard error. It exits with
status 75, the `EX_TEMPFAIL` value from `sysexits.h`, so a caller sees a
retryable fixture failure instead of a traceback. The record names the
subcommand and the lock path, but never the argument vector, tool
specification, Git URL or `PATH`. Only a `LockTimeoutError` from lock
acquisition takes this path; any other `TimeoutError` propagates unchanged.

The post-operation corruption hook takes the same lock, so it can time out
after an install or uninstall has already been applied. Its ERROR record says
so; the timeout does not roll back the completed state, receipt or shim changes.

State writes are atomic. The fixture writes the JSON payload to a `.tmp`
sibling, flushes and fsyncs that file, then publishes it with `os.replace`.
Both the lock file and temporary state file are created and chmodded to `0o600`
so only the owning user can read or write them.

## CodeRabbit CLI Role

The `coderabbit_cli` Ansible role delegates installation to the
`df12.agent_configs.coderabbit_cli` module. The module resolves the required
`home_dir` and `install_dir` paths, downloads and validates the platform
release archive, and publishes the `coderabbit` executable and `cr` alias. It
supports check mode and returns the resolved home, install, binary, and alias
paths. An existing executable is treated as already installed.

The module accepts these typed arguments:

- `home_dir` (`path`, required): home directory used for authentication.
- `install_dir` (`path`, required): directory for `coderabbit` and `cr`.
- `download_url` (`string`): release base URL, defaulting to
  `https://cli.coderabbit.ai/releases`.
- `version` (`string`): exact release; when omitted, the module resolves the
  current release.
- `channel` (`string`): release channel label, inferred from the release URL
  when omitted.
- `download_retries` (`integer`): positive number of download attempts,
  defaulting to `3`.
- `download_timeout` (`float`): positive per-request timeout, defaulting to
  `300.0` seconds.

The module validates `download_retries` and `download_timeout` before it
constructs `InstallConfig`. Zero and negative values are rejected without
starting installation; neither value is clamped or silently replaced.

The role's defaults pass those module arguments through as follows:

- `coderabbit_cli_user`: the account the role runs as; the default is the login
  of the account the play runs as, and the site sets it to `owner_user`.
- `coderabbit_cli_home_dir`: `~{{ coderabbit_cli_user }}`.
- `coderabbit_cli_install_dir`:
  `{{ coderabbit_cli_home_dir }}/.local/bin`.
- `coderabbit_cli_download_url`: `https://cli.coderabbit.ai/releases`.
- `coderabbit_cli_version`: empty, selecting the current release.
- `coderabbit_cli_channel`: empty, inferring the release channel.
- `coderabbit_cli_download_retries`: `3`.
- `coderabbit_cli_download_timeout`: `300.0`.

Both path variables accept `~`, `~/...`, `~user`, and `~user/...` shorthand.
The module resolves them before creating the install directory. The role then
ensures that `cr` points to `coderabbit` and asserts that both paths are
executable and resolve to the same target.

The role authenticates the CLI by running `coderabbit auth login --api-key` with
`coderabbit_cli_api_key`, a `no_log` role argument that is empty by default.
The site assigns it the host's entry in the vaulted `coderabbit_api_keys`
mapping, so the role reads no vault name. That command task must keep
`no_log: true` because the command contains a secret. The role creates the
resolved home directory's `.coderabbit` directory with `0700` permissions
before authentication and skips login when `.coderabbit/auth.json` already
exists. It restricts that file to `0600`.

Installation and authentication each run inside a `block` with a `rescue` that
reports the host, the install directory, and the return code before re-raising
the failure. The install rescue also reports the module's failure message, and
the install task's `failed_when` treats a result without a `binary_path` as a
failure so the rescue always has context. A failed `coderabbit -V` verification
carries its real return code and bounded output into the module failure, so the
rescue's `rc=` reflects the command; a timeout, launch failure, or
signal-terminated command reports `rc=unavailable` because no ordinary process
status exists. Verification runs against an executable staging copy inside the
install directory before publication, so an archive without executable mode
bits, or a `noexec` temporary filesystem, does not cause a false verification
failure. A failed verification never publishes an artefact, so a retry
reinstalls and verifies again instead of accepting an unverified binary as
installed. The authentication rescue deliberately omits the command's stdout
and stderr because the CLI may echo the API key back on failure; keep that
omission when editing the diagnostics.

The role escalates once, with `become: true` and
`become_user: "{{ owner_user }}"` on the entrypoint block, so every task that
touches user-local CodeRabbit files runs as the managed owner. It takes that
account from the `owner_user` role variable rather than running `id -un` in a
subprocess.

Because the CLI creates `auth.json` itself, the role cannot rely on the later
`file` task alone: between the CLI's write and that task the credential could
be group- or world-readable. The auth task therefore invokes the binary through
`/bin/sh -c 'umask 077; exec "$@"'`, so the process that writes the file
inherits a restrictive umask and creates it with owner-only permissions from
the first write. The `file` task remains as a defensive backstop for upgrades
where the file already exists with looser permissions. The behaviour test suite
includes a concurrent permission monitor that fails if it ever observes a mode
with group or other permission bits, and it runs Ansible under a permissive
`022` umask so the role's own `umask` is what the test exercises.

`umask` alone is not sufficient: `chmod` on a directory sets its access ACL but
leaves any default ACL in place, and a default ACL inherited from an ancestor
overrides the umask for files created inside the directory. A probe in this
repository reproduced that leak: with a default ACL on the home directory, a
file created in a `0700` `.coderabbit` directory under `umask 077` came out as
mode `0664`.

The role therefore probes the inheritance, clears it, and probes again. Both
probes run
`ansible/ansible_collections/df12/workstation/roles/coderabbit_cli/files/acl_probe.sh`,
a small script that creates a temporary file under `umask 077` with shell
noclobber (`set -C`), prints the mode it was given and the chosen path, then
deletes the file. Numbered names let a stale probe left by an interrupted run
be skipped rather than reopened, and keep concurrent role runs off each other's
probe. A failed create on a name that exists advances to the next numbered
name. A failed create on a name that no longer exists, because a peer's probe
vanished between the create and the check, is retried on the same name up to
100 times before it counts as a failure. Any other failure is reported as what
it is, and an exhausted range names the files to remove. A mode it cannot read
(for example when `stat` fails) is refused rather than reported as empty,
because Jinja would convert an empty value to zero and the gate would accept it.

The clear step runs `setfacl --remove-default` only when the first probe
reported a permissive mode, and reports changed only when `setfacl` actually
ran. The second probe gates authentication: when it still reports group or
other access, the role stops with a `[coderabbit-cli-auth-acl]` diagnostic
before the CLI writes anything. The fake CLI in the test fixture records the
credential's mode at creation time, and the concurrency suite authenticates two
simultaneous runs against a single shared home, under the permission monitor,
and requires both attempts to record a private creation mode. A property test
drives the fail condition over every mode from `0000` to `0777`, and another
drives the probe's name selection over generated subsets of the ten candidate
names.

The role has a Molecule `rocky10` scenario. The scenario installs the module's
RPM prerequisites, builds a local fake CodeRabbit release archive under
`/tmp/coderabbit-releases`, sets `coderabbit_cli_download_url` to that fixture,
and verifies the installed binary, `cr` symlink, auth file, agent review mode,
module output, permissions, ownership, and idempotence. This keeps the e2e test
deterministic and does not depend on CodeRabbit's public release service.

Role-contract tests share a localhost harness in
`tests/coderabbit_cli_role_test_utils.py`. `RoleRunConfig` describes one run:
temporary directory, home directory, release fixture, optional API key, install
directory, fixture script, download URL, and whether to assert idempotence.
`run_role(config)` writes the reference release, generates the playbook, runs
`ansible-playbook`, and returns the completed process. Failure-path fixtures
live in `tests/coderabbit_cli_role_fixtures.py`: `AUTH_FAILURE_SCRIPT` for a
rejected key that echoes the credential on stderr,
`VERIFICATION_FAILURE_SCRIPT` for a failed `coderabbit -V`, and the signal and
timeout variants. Success-path assertions live in
`tests/test_coderabbit_cli_role_behaviour.py` and failure-path assertions in
`tests/test_coderabbit_cli_role_failure_behaviour.py`, keeping both modules
under the 400-line ceiling while exercising the same generated playbook.

Module failures should remain observable without exposing secrets. The
installer utilities emit structured stderr lines with timestamp, stage, level,
duration, and retry count for download, extraction, and publication. The role
keeps installation and authentication as separate tasks: only the latter uses
`no_log: true`, because it carries the vaulted API key. The role's post-install
assertions keep a module success from being reported when the expected binary
or alias is missing.

Path validation should keep exercising expansion and joining edge cases. Add
Hypothesis coverage when this role grows path logic: vary home directories with
spaces, Unicode, symlinks, trailing slashes, relative install directories, and
`~user` forms, then prove the derived paths match the alias source and binary
path checked by the role.

The installer utilities split path preparation, download, extraction, and
publication into typed Python functions. `expand_home_dir()` resolves paths with
`pathlib` and `pwd` before the install directory is created, so supported
shorthand forms are either converted to concrete paths or rejected before any
files are written. `download_file()` uses `httpx` and receives the module's
typed retry and timeout values. Each attempt logs a redacted download-stage
event with elapsed time and retry count, and the helper raises a typed
installer error when all attempts fail.

`install_cli()` validates extraction before publication. It downloads into a
private temporary directory, extracts with `zipfile`, and emits an
extract-stage error instead of a success event when archive validation fails.
Publication uses PID-scoped same-directory staging paths, removes only this
process's staging files before creating new paths, rejects directory collisions
at `coderabbit` and `cr`, and then publishes with atomic `os.replace`
operations. The binary is published before the alias; the alias points to the
relative sibling target `coderabbit`, so the short update window still resolves
to a complete executable.

## Rust cleanup role

The `rust_cleanup` role installs the standalone
[leynos/rust-cleanup](https://github.com/leynos/rust-cleanup) tool as a
user-scoped `uv` tool and schedules it with a user systemd service and timer.
The tool's source, tests and architecture notes live in its own repository;
this repository keeps the role, its rendered units, its tests and its Molecule
scenario. Operator behaviour is in the
[users' guide](users-guide.md#rust-cache-cleanup) and the
[migration notes](migration-0.2.0-rust-cleanup-pressure-aware.md), with later
changes in the
[partial-output migration note](migration-0.2.0-rust-cleanup-partial-output.md).
The [Cargo lease migration note](migration-0.2.0-rust-cleanup-cargo-lease.md)
covers the change to rustup's self-update on leasing hosts.

### The pin

The role installs `rust-cleanup @ git+<repository>@<commit>` with
`uv tool install --python 3.14 --reinstall --force`, the way the `admission`
role installs `buildlimits`. The pin lives in one place:
`rust_cleanup_package_rev` in
`ansible/ansible_collections/df12/workstation/roles/rust_cleanup/defaults/main.yml`,
with the repository in `rust_cleanup_package_repository`. The argument spec
declares both and repeats the default, because the role variable contract
requires it; `tests/test_rust_cleanup_role_config.py` holds the two equal.

With `rust_cleanup_lease_cargo` true the pin also has to keep shipping the
`rust-cleanup-lease` launcher the Cargo shim calls; see
[The Cargo lease](#the-cargo-lease).

To adopt a newer release:

1. Choose a commit on the tool's default branch, and read its users' guide and
   release notes for changed flags or configuration keys the role's service
   passes (`--config`) or the operator's file uses.
2. Replace `rust_cleanup_package_rev` with the full 40-digit lower-case commit
   in `defaults/main.yml` and `meta/argument_specs.yml`, and update the
   revision in `tests/test_rust_cleanup_role_install.py`, which pins the
   default.
3. Run the role contract tests, then `make test-podman`, whose
   `molecule-scenario-rust-cleanup-rocky10` scenario installs the commit from
   GitHub and runs the installed command.

The role asserts the revision is 40 lower-case hexadecimal digits before any
task changes the host; an abbreviated or upper-case commit would never match
the receipt `uv` writes, so every run would reinstall.

### The install decision

`tasks/install.yml` decides from `uv`'s own record rather than a marker file.
It reads `uv tool dir`, reads the tool's `uv-receipt.toml` with the read-only
`df12.packaging.uv_tool_receipt_info` module, and treats the install as current
only when all of these hold:

- the receipt names `git = "<repository>?rev=<commit>"` for the pin;
- the receipt records `python = "3.14"`;
- the entry point is a symbolic link to
  `<tool dir>/rust-cleanup/bin/rust-cleanup`;
- that script is an executable regular file.

The earlier copied-source install has a `directory = ...` requirement, so it
never matches and the first run replaces it. `df12.packaging.uv_tool` was not
used: it compares an installed version with a requested one, which cannot see a
Git revision. The install is a plain `command` guarded by the receipt decision,
with a check-mode `debug` task that reports it as a change without running `uv`.
`tests/test_rust_cleanup_role_install.py` evaluates the decision expression
against receipts for the pinned install and for each way a host can differ, so
a decision that stopped discriminating fails there.

The install runs before the service and timer tasks. `uv` builds the new
environment before it replaces the old links, so a failed install leaves the
previous entry point working and the units untouched. Once it succeeds the role
removes `~/.local/src/rust-cleanup`, the tree that earlier versions copied from
this repository (`rust_cleanup_legacy_source_dir` in `vars/main.yml`). The
retired `rust_cleanup_source_dir` variable has no alias.

### The managed scan roots

With `rust_cleanup_manage_scan_roots` true the role writes the scan root list
into the owner's configuration file with `toml_file`. The users' guide
describes the settings.

**Requirement.** The host's Python must provide `tomlkit`; on Rocky Linux that
is `python3-tomlkit` from EPEL. The role does not install it, and a run that
would write the file fails without it. Check mode needs only the standard
library.

### The Cargo lease

With `rust_cleanup_lease_cargo` true the role routes Cargo through the pinned
package's `rust-cleanup-lease` launcher. That adds a tooling requirement and an
architectural boundary, both recorded here.

**Requirement.** The pinned `rust-cleanup` package must ship an executable
`rust-cleanup-lease` at `rust_cleanup_lease_launcher` (by default
`~/.local/bin/rust-cleanup-lease`, installed beside the entry point). The role
asserts that before it changes anything. In check mode, while the pinned
install is still pending, the launcher cannot exist yet and the assertion is
skipped; a real run and a dry run on an installed host stay strict. The role
does not install or version the launcher itself: moving the pin moves it.

**Requirement with compile admission.** On a host that also uses compile
admission, the pinned `buildlimits` package must include
leynos/buildlimits#131, which closes the lease descriptors in everything the
compiler adapters start. An older adapter can hand the lease to an sccache
server, which then keeps the tree from ever being cleaned. The admission role's
default pin satisfies this; the `rust_cleanup` role does not check it, so a
site that overrides the pin must. The users' guide gives the operator steps
under
[Run Cargo under the build-tree lease](users-guide.md#run-cargo-under-the-build-tree-lease).

**Launcher interface the shim depends on.** The shim calls the launcher two
ways, and a new pin must keep both:

- `rust-cleanup-lease --help` is the health check, made before every leased
  run. A non-zero status, or output that does not name `--unleased-on-refusal`,
  means the launcher cannot be used: the shim journals `launcher-failed` and
  runs Cargo itself. It exists because the next call execs, after which nothing
  is left to fall back.
- `rust-cleanup-lease --unleased-on-refusal <journal> -- <proxy> <cargo words>`
  takes the shared lease, waits for a cleaner that holds the tree, and execs
  the command, so signals and the exit status are Cargo's own. On a refusal it
  appends `<time> kind=refused pid=<pid> class=<class> detail=<reason>` to the
  journal and execs the command unleased, still waiting for any tree it can
  name. It exits 2 instead when it
  [cannot tell whether a cleaner holds one](users-guide.md#when-a-build-exits-2-under-the-lease),
  and the shim passes that status on.

**Boundary.** Four parts, each owning one thing, as decided in
[ADR 0029](adrs/adr-0029-replace-rustup-cargo-proxy-for-build-tree-lease.md):

| Part                                    | Owns                                                             |
| --------------------------------------- | ---------------------------------------------------------------- |
| `tasks/lease_cargo.yml`                 | Preconditions, identity of the Cargo entry, install and restore. |
| `tasks/self_update_read.yml`            | Rustup's self-update mode, and the one it should have.           |
| `tasks/self_update_apply.yml`           | Setting that mode and keeping the record to put back.            |
| `files/read_auto_self_update.py`        | Reading the mode from rustup's settings on the host.             |
| `tasks/shim_repair.yml`                 | Installing and removing the repair.                              |
| `templates/repair-cargo-shim.sh.j2`     | Putting the shim back over rustup's proxy before a sweep.        |
| `templates/cargo-lease-shim.sh.j2`      | Which commands are leased, the unusable-launcher fallbacks.      |
| `rust-cleanup-lease` (pinned package)   | Resolving output trees, the lease, and journalling its refusals. |
| rustup's proxy, reached by private link | Toolchain selection and running Cargo itself.                    |

*Table: Responsibilities of the Cargo lease parts.*

**Keeping the shim in place.** Rustup recreates its proxies whenever it updates
itself, and with `auto-self-update` at `enable` it does so after every
toolchain install or update, newer rustup or not. The role therefore sets the
mode to `disable` through `rustup set` while leasing is on. It reads the mode
as TOML with `tomllib` under the host's `python3`, and records any mode other
than `disable` over what was recorded, so the newest choice is the one
restored; its own `disable` only fills a missing record. The repair is the same
rule as the role's: replace the entry only when it is the configured rustup, by
device and inode. It works from a copy of the rendered shim in the lease
directory, and it takes `repair.lock`. Switching leasing off removes that copy
under the same lock before anything else, so no repair is in progress when the
entry is inspected, and none can start afterwards. Keep that task first in
`lease_cargo.yml`, and never delete `repair.lock`: a repair may have it open
before it holds it. The role and the repair both check the entry first and
write afterwards, so neither protects a file that another writer puts there in
between; ADR 0029 records the gap. The repair's rename leaves no moment without
`cargo`, although rustup's own relinking does.

Each host that leases needs `python3` 3.11 or newer, because the role reads
rustup's settings with `tomllib`. On an older one it stops before it lays the
shim.

`rust_cleanup_rustup_home` (default `<rust_cleanup_home>/.rustup`) is rustup's
home: the role reads the mode from its `settings.toml` and passes it as
`RUSTUP_HOME` to `rustup set`. It must equal the `RUSTUP_HOME` that builds use,
or their toolchain installs read another mode. The repair does not use it: it
finds the proxy by comparing the entry with `rust_cleanup_rustup`.

The role never rewrites rustup. It recognizes rustup's proxy by device and
inode of the file `rust_cleanup_rustup` names, replaces the Cargo entry by
rename, and restores a link to that file when leasing is switched off. The shim
decides only whether to lease (`cargo install` is leased unless it is
`install --list`, and `binstall` unless it only asks for help, a version or a
dry run); it never inspects output directories, which stay the launcher's
concern. `binstall` is leased because its source-build fallback runs
`cargo install` as `$CARGO`, the toolchain's own Cargo, which bypasses the shim.

The ADR records why the role replaces rustup's `cargo` entry instead of
shadowing it on `PATH` or hooking Cargo's compiler wrapper, how that differs
from the rejected `PATH` shim in the
[concurrent build limits RFC](rfc-concurrent-build-limits.md), and the known
gaps (callers that run a toolchain's own Cargo, and unresolvable command
shapes).

### The cleaner service unit

Every path written into `templates/rust-cleanup.service.j2` goes through its
`systemd_arg` macro, which quotes one argument and escapes backslash, double
quote, `%` and `$`, so systemd expands nothing in it. `ExecStart` passes the
entry point and configuration path to the login shell as positional parameters,
never as shell text. `tests/test_rust_cleanup_unit_escape_properties.py`
enforces that each supported path reaches both command lines as one unchanged
argument.

Quoting cannot carry every character, so `tasks/unit_paths.yml` runs first and
refuses a path that holds a control character other than tab, a surrogate or a
Unicode noncharacter. `tests/test_rust_cleanup_unit_path_refusal.py` enforces
that. A new path in the unit needs the macro, an entry in that task and a place
in both tests.

### Tests and the Molecule scenario

- `tests/test_rust_cleanup_role.py` and `tests/test_rust_cleanup_role_config.py`
  pin the timer lifecycle, the rendered units (a Syrupy snapshot) and the
  scan-root configuration.
- `tests/test_rust_cleanup_role_install.py` pins the pin and its assertion, the
  install command, task ordering, the receipt decision, the retired variable
  and the absence of any `df12.*` collection name in the files deployed to the
  host.
- `tests/test_rust_cleanup_cargo_shim.py` renders the Cargo lease shim and runs
  it against stand-in launcher and proxy scripts
  (`tests/rust_cleanup_cargo_shim_support.py`): which commands are leased and
  that the launcher check precedes the hand-over.
  `tests/test_rust_cleanup_cargo_shim_unleased.py` covers the unleased
  fallbacks, their journal and the bypass.
- `tests/test_rust_cleanup_shim_drift.py` runs the service unit's rendered
  `ExecStartPre` check against a shim, a replaced entry and a missing one, and
  checks that the repair runs before it.
- `tests/test_rust_cleanup_shim_repair.py` runs the production tasks and the
  installed repair against a stand-in rustup that relinks as rustup does
  (`molecule/rocky10/files/stand-in-rustup.sh`, shared with the scenario): the
  self-update mode and its return, check mode, what the repair touches,
  concurrent repairs, a failed repair and switching leasing off.
  `tests/test_rust_cleanup_shim_repair_lock.py` covers the repair lock, and
  what a repair says when it cannot get the lock or finds no shim copy.
- `tests/rust_cleanup_systemd_support.py` restates how systemd reads a unit's
  command line (quoting, C-style escapes, `%` specifiers and `$` substitution)
  for the tests above and the escaping tests. It is stricter than systemd: an
  unknown escape or any expansion is an error. It exists because ordinary
  pytest must not run the host's unit verifier (see
  [Host systemd verifier safety](#host-systemd-verifier-safety)).
- `tests/test_rust_cleanup_cargo_shim_properties.py` drives the shim with
  Hypothesis over generated command lines (`+toolchain`, global options with
  and without values, `--opt=value`, `--`, `install` and `binstall` with and
  without their no-build requests). The oracle is fixed by how each line is
  built, not by parsing it: the launcher is reached exactly when the command
  can build, so no command that can build reaches Cargo directly, and every
  word arrives intact. Cargo's exit status is the shim's, and each unleased run
  leaves one journal line.
- `tests/test_rust_cleanup_lease_cargo_transitions.py` runs the production
  tasks through `RoleHarness` for generated starting entries (proxy link, hard
  link, managed shim, foreign file, link to another program, missing) and
  sequences of role runs (enable, disable, dry run), rustup commands (toolchain
  install, self update) and repairs, against a four-state model of the entry
  plus the self-update mode and whether the repair is installed: the role
  replaces only the proxy and the shim and restores only the shim, the repair
  replaces only the proxy, and anything else stays byte for byte as it was.
- `tests/test_rust_cleanup_lease_cargo_role.py` pins the shim tasks: the
  opt-in default, the precondition assertion, replacement by rename, and the
  restore.
- `tests/test_rust_cleanup_lease_cargo_behaviour.py` runs the production
  `lease_cargo.yml` through `RoleHarness` against a temporary home, with no
  container: which Cargo entries are replaced (same device and inode as the
  configured rustup, never a look-alike), what the restore links to, and how a
  dry run treats a launcher the pinned install has not provided yet.
- `tests/test_vendored_rust_cleanup_removed.py` fails if the vendored package
  directory returns or any file outside the historical records names it.
- `tests/test_rust_cleanup_molecule.py` checks the scenario's structure and that
  its verification names each promised outcome.

The `rocky10` scenario of the role
(`make molecule-scenario-rust-cleanup-rocky10`, part of `make test-podman`)
boots a systemd container with `uv`, `git` and `python3-tomlkit`. The last
comes from EPEL, whose packages need the CRB repository, so prepare installs
`dnf-plugins-core`, enables CRB, installs `epel-release` and only then installs
it. Keep that order when changing `molecule/rocky10/prepare.yml`. Prepare also
plants a real copied-source install: a stand-in package of the same name,
installed with `uv tool install` from `~/.local/src/rust-cleanup`, so the
receipt is the one the earlier role left. The first converge is therefore the
upgrade, and Molecule's idempotence stage is the second run. Verify then:

- checks the receipt, the removed copy, the link and the installed command, and
  the enabled, active timer;
- runs the role with `rust_cleanup_manage_scan_roots` on: check mode previews
  the write, the run replaces the root list and keeps the rest of the file, and
  a second run and a second check report no change;
- runs the installed command against disposable roots: a dry run that lists the
  eligible tree and removes nothing, a real sweep that reclaims the eligible
  tree and preserves the recently active one;
- reruns the role through the real entry point in check mode on a current host
  (no change), with a branch name as the revision (fails at the assertion with
  the units and receipt unchanged), with a well-formed commit the repository
  does not hold (fails at the install, the previous command still runs), in
  check mode with no installation (reports the install, installs nothing), and
  twice for a fresh install (the first installs the pin, the second changes
  nothing);
- plants a stand-in rustup (hard-linked as `cargo`), switches
  `rust_cleanup_lease_cargo` on and checks that rustup is untouched, that a
  build and a `cargo install --target-dir` hold lease descriptors, that
  `--version` and `install --list` do not, that a `--config` build runs
  unleased with a warning and one journal line, that a rerun changes nothing,
  that a toolchain install leaves the shim, that the service puts it back after
  a self update, that it leaves and reports a foreign entry, that a unit with
  awkwardly named paths passes them unchanged under the real service manager,
  and that switching it off restores the proxy link and the self-update mode
  and removes the repair;
- replaces the stand-in with rustup itself, installed by the `rustup` role's
  pinned `rustup-init`, and checks that a real toolchain install leaves the
  shim, and that the sweep restores it after a real `rustup self update`.

The scenario installs from GitHub, so it needs network access, and it runs as
root with root's user manager. It does not exercise a host whose owner is not
root, a pin bump between two real releases, or an active tree held by a live
Cargo process: the tool's own repository tests those, and the scenario's active
tree is protected by recent activity alone.

## Rust Glancer role

The `rust_glancer` role in `df12.workstation` installs the
[Rust Glancer](https://github.com/rust-glancer/rust-glancer) language server
for Claude Code. Operator behaviour is in the
[users' guide](users-guide.md#rust-glancer-for-claude-code); the role's own
README lists its variables. This section records why the role is built as it
is, what Claude Code does with the files it writes, and how to maintain it.

### Design

One role, with templated plugin files, does the whole job. A generic
`claude_plugin` module or a generic plugin role was considered and not built:
this is the only plugin the collection manages, and a second consumer can
justify the abstraction later. The three plugin documents (marketplace, plugin
manifest and `.lsp.json`) are mappings in `vars/main.yml`, rendered by
templates that do nothing but `to_nice_json` them, so no value is ever spliced
into JSON text. `tests/test_rust_glancer_role.py` holds that shape.

`rust_glancer_provider` is the one selector: `unmanaged` (the default, so
upgrading the collection changes nothing), `rust_glancer` and `rust_analyzer`
(rollback). The settings edits go through `df12.agent_configs.json_file`, one
key per call, so every other key in the user's `settings.json` survives and an
unchanged key reports no change. The module sorts keys when it writes, so a
hand-ordered file is reordered once. Rust Glancer replaces rust-analyzer, and
Claude Code starts the first enabled plugin that declares `.rs` (experiment
below), so enabling Glancer beside rust-analyzer would leave rust-analyzer
serving. `json_file` sorts keys, which would also put `rust-analyzer-...` before
`rust-glancer-...`. The role therefore disables everything that could serve
Rust. `files/rust_lsp_plugins.py` is the read-only helper that finds it: for
each enabled plugin it reads the language server declaration from the plugin's
installed copy (found through `plugins/installed_plugins.json`) and from its
marketplace entry (found through `known_marketplaces.json`, a directory
marketplace in the settings, or the default marketplace directory), and reports
plugins that map `.rs` as `serving_rust`, plugins whose declarations were all
found, read and do not as `other`, and every other plugin as `unidentified`,
with the reason in `problems`. "All found" means the plugin's marketplace entry
was seen, in the marketplace or as the `entryDeclarations` Claude Code records
in `installed_plugins.json`, because the official plugin declares its server
only in the entry: an installed copy that declares nothing, with no entry on
disk, is unidentified. The converse holds as well: an entry alone is not
enough, because the plugin's own `.lsp.json` or `plugin.json` may declare Rust
too. The plugin's own files must have been read, from the installed copy or
from a local marketplace directory its entry names, so an entry with a remote
source that is not installed, or a local source directory that is absent, is
unidentified. A manifest that is present but unreadable, and a named language
server file that is missing, are unidentified too; an absent optional file is
an empty declaration. The command exits 1 on a settings file that exists but
cannot be read, so the audit never reports clean for settings it could not
read. The three layouts it reads are the ones seen in the real marketplaces:
servers inline in the marketplace entry (`claude-plugins-official`,
`strict: false`), inline in the installed `plugin.json` (Claude Code's built-in
`anthropic-plugin-directory`), and in a `.lsp.json` file.
`tests/test_rust_lsp_plugins.py` builds each.

The helper is two files because of the repository's 400-line module ceiling:
`rust_lsp_plugins.py` holds the verdicts, the report and the command line, and
`rust_lsp_declarations.py` reads Claude Code's files. `script` transfers one
file, so `displaced.yml` copies both into a temporary directory, runs the
helper there and removes the directory in an `always` section.

A plugin is `other` only if every installation a session could load was read.
`installed_plugins.json` holds one record per scope and project. With Claude
Code 2.1.357, in a throwaway home: a session took one record, the first in the
list that applied to its directory (the user record everywhere, a project
record in that project), and when that record's copy was missing it reported
the plugin as not cached instead of using another record.
`claude plugin update` replaced the record of its scope, leaving the old
version's directory but no record. The record of a deleted project stayed. The
helper therefore does not depend on the order: it requires every record to be
readable, apart from project and local records whose `projectPath` is not a
directory, which no session can load and which it ignores altogether.
`tests/test_rust_lsp_plugins_installs.py` states these cases.

| Step            | Effect on `enabledPlugins`                                                                                                                 |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| enable          | Rust Glancer written `true`                                                                                                                |
| displace        | each known or found Rust plugin written `false`, unless already so                                                                         |
| record          | each one's earlier state (`enabled`, `disabled`, `absent`) is kept                                                                         |
| `rust_analyzer` | recorded `enabled` entries still `false` set `true`; recorded `absent` entries removed; recorded `disabled` left; Rust Glancer set `false` |

*Table 1: What each provider does to the plugin entries.*

The record, `<data dir>/displaced-plugins.json`, is why rollback is exact. A
second run reads `disabled` for entries the role itself disabled, so it keeps
the first recorded state rather than overwriting it. Without the record the
role could not tell a plugin the user never had (which must not be enabled)
from one the user disabled themselves, now that absent known identifiers are
written `false` explicitly.

Rollback prints a message naming the entries to enable when it restores no
rust-analyzer entry (the user had it disabled, or never had it), since the
faithful outcome is then no Rust server. The scenario asserts it in the
absent-entries case and its absence in the displacement case.

An enabled plugin the helper cannot identify stops the run before any change:
it might be a Rust server, and guessing either way would be wrong. The consumer
resolves it with `rust_glancer_rust_analyzer_plugins` or
`rust_glancer_unrelated_plugins`. Project, local and managed settings are out
of scope for the role and documented as such; the helper is also the audit
command for them (see the users' guide).

Task order is the safety property: platform and checksum resolution, then the
read-only look at the settings and at which plugins serve Rust, then the
read-only `rust-src` check for the named toolchains, then the download,
verification, extraction and install of the executable, then `rust-src` itself
(`rust_src_add.yml`), the marketplace files, the record, and the settings last.
The configuration directory's mode is set only when the role creates the
directory, and the executable's directory is created with a mode only when it
is absent, because an existing one is the user's. A failure before the download
therefore leaves the executable and the settings as they were; the Molecule
scenario proves it for a checksum failure, an unsupported architecture, an
unpinned release, a toolchain that is not installed, a missing `rustup` and an
enabled plugin that cannot be identified. A failure after the executable is
installed but before the settings edits begin leaves the new executable and the
previous settings, since the role keeps no copy of the old executable. The
settings edits are separate tasks (register the marketplace, enable Rust
Glancer, disable the other Rust servers), so a failure during them can leave
the earlier edits in place.

### What Claude Code does with the files

Established by experiment with Claude Code 2.1.351 and Rust Glancer 0.5.3, in a
throwaway `HOME`, with the model API replaced by a local stub:

- Settings alone are enough. With the marketplace directory on disk and
  `extraKnownMarketplaces` and `enabledPlugins` in `settings.json`, a fresh
  headless process loaded the plugin, started `rust-glancer lsp` and answered a
  cross-file definition. Claude Code then wrote its own
  `known_marketplaces.json` and `installed_plugins.json` entries from the
  settings. Running `claude plugin marketplace add` and `claude plugin install`
  produces the same two settings keys and, in addition, a copy of the plugin
  under `plugins/cache/<marketplace>/<plugin>/<version>/`.
- A directory marketplace is read in place, not from that copy. After a CLI
  install, a changed `.lsp.json` and a bumped `plugin.json` version in the
  marketplace directory both took effect in the next fresh process, while the
  cache copy kept the old file and `installed_plugins.json` kept the old
  version. An upgrade therefore needs no reinstall and no cache edit; the role
  rewrites the marketplace files.
- The `LSP` tool is a deferred tool. A stubbed session must call `ToolSearch`
  with `select:LSP` before the first lookup. With the plugin disabled that
  search answers `No matching deferred tools found`, which the qualification
  suite uses as the rollback check.
- A cold server answers `the document analysis route is still being resolved`,
  and sometimes
  `the open document could not be associated with an analysis engine`, for a
  few seconds after first use. The qualification stub repeats a lookup while
  the result carries either text, up to 40 attempts two seconds apart.
- Rust Glancer runs `cargo metadata`, so the toolchain must be reachable from
  the server's environment. In a throwaway `HOME` that means `RUSTUP_HOME` and
  `RUSTUP_TOOLCHAIN`; without them the server logs that rustup could not choose
  a cargo and the lookup fails.

- With two enabled plugins that both declare `.rs`, only the first one's server
  starts. In the runs made, the plugin listed first in `enabledPlugins` served
  and the second was never started: with the real rust-analyzer plugin enabled
  first, a session started rust-analyzer and no Glancer, and with Glancer first
  it started Glancer and no rust-analyzer. Two Rust servers are therefore never
  both in play; the choice is the order, which the settings editor sorts
  alphabetically.
- The real rust-analyzer plugin has two identifiers. A GitHub marketplace
  added as `anthropics/claude-plugins-official` gives
  `rust-analyzer-lsp@claude-plugins-official`, with the server declared inline
  in the marketplace entry. Claude Code's built-in directory gives
  `rust-analyzer-lsp@anthropic-plugin-directory`, installed under
  `plugins/cache/anthropic-plugin-directory/...` with the server inline in
  `plugin.json`. A marketplace of local files cannot be named
  `claude-plugins-official`: a directory marketplace by that name loaded no
  plugin.
- Project and local settings outrank the user's. A repository's
  `.claude/settings.json` and `.claude/settings.local.json` that set
  `enabledPlugins.<rust-analyzer id>` to `true` started rust-analyzer in a
  session whose user settings said `false`.

For these reasons the role does not run the `claude` command, does not write
Claude's internal state, and does not need `claude` on the managed host's
`PATH`.

### Pins

`rust_glancer_pinned_sha256` in `vars/main.yml` maps a release to each
supported target's tarball SHA-256, and `rust_glancer_targets` maps
`<ansible_system>-<ansible_architecture>` to the upstream target triple. To add
a release or a platform:

1. Download each tarball from the release, hash it, and compare the hash with
   the digest GitHub publishes for the asset. Record only values that agree.
2. Add every supported target for the release. A partial row would pass the
   contract test for the default release while failing a host.
3. Change `rust_glancer_version` in `defaults/main.yml` and
   `meta/argument_specs.yml`, and the audited values in
   `tests/test_rust_glancer_role.py`, which hold the default release's digests.
4. Run the qualification suite, which downloads the real tarball through the
   pinned checksum.

`get_url` verifies the checksum before it moves the tarball into place, so an
unverified file is never extracted, and the role stages and extracts under
`rust_glancer_data_dir` and removes the staging directory in an `always` block.
The download follows the bounded external-download policy above. The extraction
names the one member it wants, and the extracted file must report the pinned
version before it replaces the installed one; the replacement is a `copy` that
renames a temporary file into place, so a running server keeps its old file.

### Tests for the Rust Glancer role

- `tests/test_rust_glancer_role.py` and `tests/test_rust_glancer_molecule.py`
  are the fast contracts: the off-by-default switch, the argument spec, the
  pins, the order of the tasks, the structured-only settings edits, and the
  scenario's verification names, each of which must be an assertion with
  conditions.
- `tests/test_rust_glancer_checksum.py` checks the pins and renders the role's
  own task that resolves the checksum, so the pinned digest for the platform is
  the one verified when the consumer supplies none.
- `tests/rust_glancer_expression_support.py` renders the role's `set_fact`
  expressions with Jinja, so `test_rust_glancer_displacement_expressions.py`
  tests what the record and rollback decide rather than the words they use. The
  record keeps `enabled`, `disabled` or `absent` for an entry, and
  `{value: ...}` for an entry enabled with anything but `true`, which rollback
  writes back as it was. `test_rust_glancer_displacement_properties.py` states
  the same rules as Hypothesis properties over generated entries: a second
  displacement changes nothing, a recorded state is never overwritten, rollback
  restores exactly what was enabled and touches nothing else, and the plugin
  classifier never reports `other` for a plugin whose own files were not read.
- `tests/rust_lsp_plugins_support.py` is shared by the helper's tests. `HELPER`
  is the path of `files/rust_lsp_plugins.py`; `load_helper()` imports it by
  that path with bytecode writes disabled, so no cache lands in the shipped
  role. `RUST` and `PYTHON` are server declarations for each language,
  `write_json()` and `write_settings()` write the files Claude Code keeps, and
  `install_plugin()` records an installed plugin. `tests/conftest.py` exposes
  the loaded module as the session-scoped `rust_lsp_plugins` fixture.
- `make test-podman` runs `molecule-scenario-rust-glancer-rocky10`. It needs no
  network: `prepare.yml` builds fake release tarballs, a fake `rustup` that
  logs every call, and a settings file with many unrelated keys. `converge.yml`
  installs; the idempotence run proves the second run; `verify.yml` then runs
  the role again, each case in its own `ansible-playbook` process so that its
  exit status, messages and recap are Ansible's own. The cases are first
  install, an upgrade while an old file is held open, a checksum failure, ten
  refusals, rollback and switching forward again, entries the user never had,
  convergence over the layout a hand-made pilot leaves, refusals over settings
  that are not JSON, not an object or hold an `enabledPlugins` that is not an
  object, the audited checksum used and verified when none is supplied, and
  displacement: a user with both rust-analyzer identifiers enabled, a Rust
  plugin from a third marketplace and a Python one, an unidentified plugin that
  stops the run, and rollback restoring exactly what was enabled.
- The qualification and displacement suites are not collected by default.
  `tests/conftest.py` adds `rust_glancer_qualification_suite.py` and
  `rust_glancer_displacement_suite.py` to `collect_ignore` unless the
  environment variable `RUST_GLANCER_QUALIFICATION_SUITE` is set, because they
  need the network, Claude Code and a Rust toolchain.
  `make test-rust-glancer-qualification` sets it, and nothing else does. The
  modules they share are not named `test_*.py`, and each is documented here:
  - `tests/rust_glancer_model_stub.py` is a scripted stand-in for the model API,
    served on a loopback port. `ToolStep` is one scripted tool call: `tool` and
    `arguments`, plus `retry_while` (markers), `max_attempts` (the total
    attempts, the first included) and `pause_seconds` (the pause before each
    repeat). While the latest result for a call contains any marker, the stub
    repeats the call with a new call id, so a language server that is still
    indexing is waited out within a bound; with no markers a call is never
    repeated. `StepResult` pairs a step with the text that came back.
    `ModelStub` takes the steps and an optional `after_result` callback, which
    runs under its lock as each result arrives with the step and its text, and
    exposes `url` (the value for `ANTHROPIC_BASE_URL`), `results` and `respond`.
    `result_text` renders one `tool_result` block as text, with any non-text
    part as JSON.
    It answers a main-turn request (one with at least four tools) with the next
    scripted call, and once the script is done with a text reply,
    `SCRIPT-COMPLETE`. Any other request gets a plain `ok`.
  - `tests/rust_glancer_session_support.py` runs one scripted session.
    `run_session` runs a fresh headless `claude` process, given the home, the
    workspace, the steps and an optional shim directory, against a `ModelStub`,
    and returns a `Session`: the return code, standard error, the `results`, the
    Rust Glancer server processes alive when each result came back, and how many
    rust-analyzer processes were seen and started. `lookup` builds a `ToolStep`
    for the `LSP` tool that retries on the transient markers up to
    `MAX_ATTEMPTS` times, `PAUSE_SECONDS` apart. `rust_analyzer_processes`
    counts rust-analyzer processes whose environment names the given home. The
    module also holds the two lookups, `DEFINITION` and `REFERENCES`, and
    `EXPECTED_REFERENCES`, the rendering Claude Code gives the references.
  - `tests/rust_glancer_qualification_support.py` keeps a real run away from the
    operator's own configuration. `apply_role` runs the role against a throwaway
    home and returns a `RoleRun` (return code, output and a `changed` count from
    the recap). `write_workspace` writes the two-file Cargo package the lookups
    run against. `claude_environment` builds an environment whose only
    credential is a placeholder no service accepts. `prepare_claude_home` marks
    onboarding done so a headless run starts without a dialogue. `run_claude`
    runs the real `claude` command. `server_processes` lists the running Rust
    Glancer servers as `ServerProcess` values (process ID and the parent's
    command line), and `tool_path` finds a tool on the path. `TRANSIENT_MARKERS`
    are the strings that mean the server is still indexing.
  - `tests/rust_glancer_displacement_support.py` builds the user states the
    displacement suite needs. `install_rust_analyzer` installs the real plugin
    through `claude` under either marketplace name,
    `install_other_marketplace_plugin` installs a rust-analyzer-like plugin from
    a marketplace the role has never heard of, `write_shim` writes a
    `rust-analyzer` script that records every start, `claude_command` runs
    `claude`, `enabled_plugins` reads the settings and `audit` runs the role's
    helper over them.
  - `tests/rust_glancer_qualification_suite.py` is the suite itself: fixtures
    for a throwaway `home`, the installed `executable` and one
    `glancer_session`, then tests that a second run of the role changes nothing,
    that a fresh process resolves a cross-file definition and finds references,
    that the answers came from the installed server, and that choosing
    `rust_analyzer` removes the `LSP` tool from the next session.
    `rust_glancer_displacement_suite.py` is its counterpart for displacement.
- `make test-rust-glancer-qualification` is the one thing Molecule cannot do.
  The Molecule image has no Claude Code, no Rust toolchain and, by design, no
  network, and Claude Code is not something CI may fetch. The suite applies the
  role with the real pinned download to a throwaway home, runs the real
  `claude` command with a local stub as its model API and no plugin-directory
  flag, and asserts a cross-file definition and a find-references lookup. It
  also checks that a process running the installed executable with `lsp` as its
  only argument, started by `claude`, was alive when each lookup was answered,
  and that choosing `rust_analyzer` removes the `LSP` tool from the next fresh
  session. It reads no credential and never touches the operator's own
  configuration directory. It runs on a machine that has the three tools; it is
  not part of `make test`.
- `tests/rust_glancer_displacement_suite.py`, in the same target, proves the
  goal that Rust Glancer replaces rust-analyzer. Each test builds a throwaway
  home as a user's Claude Code would have it, with the real rust-analyzer
  plugin installed through `claude plugin install` (under either marketplace
  name), or a rust-analyzer-like plugin from a marketplace the role has never
  heard of, or no rust-analyzer plugin at all. It applies the role, then starts
  a fresh session whose `PATH` begins with a `rust-analyzer` script that
  records every start, and asserts that Rust Glancer answered the lookup, that
  the script's log is empty, and that no process named `rust-analyzer` with the
  throwaway home in its environment was alive. A control shows the script
  catches an enabled rust-analyzer plugin when the role has not run, one test
  shows rollback makes rust-analyzer the server again, and the project and
  local settings tests show a repository switching rust-analyzer back on and
  the helper reporting it.

## Concurrent build limits

[RFC: Transparent concurrent Cargo compilation limits](rfc-concurrent-build-limits.md)
limits how many Cargo compiler groups run at once across the machine, with
[ADR 011](adrs/adr-0011-sccache-under-compile-admission.md) for cache
composition and [ADR 012](adrs/adr-0012-compile-admission-collection.md) for
the collection boundary, and
[ADR 0022](adrs/adr-0022-adopt-standalone-buildlimits.md) for where the package
now lives. Three parts implement it:

- The `buildlimits` package, developed in
  [leynos/buildlimits](https://github.com/leynos/buildlimits) and installed
  from there at a pinned commit: the compiler adapters, the per-owner admission
  supervisor and the status, recovery and metrics commands. Its own
  [developer's guide](https://github.com/leynos/buildlimits/blob/main/docs/developers-guide.md)
  owns its modules, tests and release practice. The vendored copy that used to
  live in `python/build_limits` was retired under ADR 0022.
- `ansible/ansible_collections/df12/buildlimits`, the reusable collection
  that installs guildmaster, installs the package, runs the supervisor and
  hands compiler wrappers over.
- The site-local `build_limits_host` and `build_limits_user` roles, which apply
  the collection to the owner behind `dev_env_build_limits_provision` and
  `dev_env_build_limits_enabled`, both `false` by default. The
  [users' guide](users-guide.md) covers how the package is installed and
  restarted.

Admission no longer stages source with `rsync` from the controller. When a
pinned install is needed, the managed host needs Git and network access to
`https://github.com/leynos/buildlimits` at `admission_package_rev`. `rsync`
still serves separate workflows: the `make test` Lody storage comparison tests
run it on the controller, while the managed-host `agent_tools` role installs it
for Lody storage migration and mount comparison and for CodeGraph engine
staging. The retired package does not add a controller-side `rsync`
prerequisite to `make test-podman`.

### Package internals

The execution path, admission core, supervisor shell, wire protocol, status,
recovery and metrics interfaces, cache composition and recovery transaction,
adapters, configuration and package tests are documented with the code, in the
[buildlimits developer's guide](https://github.com/leynos/buildlimits/blob/main/docs/developers-guide.md).
This repository records only how the package is provisioned, below.

The provisioned host must supply one runtime layout. The supervisor's sockets
live in `$XDG_RUNTIME_DIR/buildlimits`, which only the owner may enter. While
outcomes are recorded in sccache mode, the package also keeps compiler shims in
its `shims` subdirectory and per-request markers in its `markers` subdirectory.
sccache executes the shims, so the runtime directory must allow programs to run
from it. The
[per-request label migration note](migration-0.2.0-build-limits-request-labels.md)
gives the operator steps.

The admission role renders `admission_cache_outcomes` and the five retention
settings into `supervisor.toml`. The site-facing `build_limits_cache_outcomes*`
settings pass through `build_limits_user_cache_outcomes*`. The role defaults
keep the package's conservative legacy policy: 30 days, 12 MiB of logical
uncompressed bytes, the 10,000-row cap and no archive timer. A site can opt in
to `record`, 30 days, 15,000,000,000 logical bytes, no record cap and the
enabled archive timer. The package pin is
`0c5490aaccd5507548def0f8d5f2af1ca21f8435` from upstream `main`. It still
exposes the retention keys and `build-limits-outcome-archive`, and it also
classifies Cargo's target-information probe as a toolchain query when it
carries the estate's `RUSTFLAGS` (lint levels, `--cap-lints`, `-C link-arg`,
`-C linker`, `-Z threads`, `--cfg`, `--verbose` and `--diagnostic-width`). Such
probes no longer queue behind compiles; any other argument still needs
admission. It also carries priority admission (leynos/buildlimits#121), which
stays off unless a host opts in, and raises each admitted compile's
`oom_score_adj` to 800 (leynos/buildlimits#118), so that under memory pressure
the kernel prefers a compile to the supervisor and the cache server. The role
leaves that score at the package's default. While outcome recording is on, it
labels a cached request from its own evidence where it can get it, and falls
back to the counter window where it cannot (leynos/buildlimits#108). It asks a
rustup proxy for its concrete compiler before admission. It also keeps
rust-cleanup's build-tree lease descriptors out of everything the compiler
adapters start (leynos/buildlimits#131). A host that sets
`rust_cleanup_lease_cargo: true` requires that fix, so do not move the pin to a
revision without it. The
[per-request label migration note](migration-0.2.0-build-limits-request-labels.md)
carries the operator detail. Its only runtime dependency is
`opentelemetry-sdk`, which uv resolves when the role installs the tool. The
`filelock` 4.3.3 advisory bump in the package's lockfile reaches only its
development tooling, through `pip-audit`.

The admission `rocky10` scenario runs most of its cache checks against a
stand-in cache. `tasks/request_labels.yml` swaps in the pinned sccache release
and a rustup toolchain to prove the shim, proxy resolution, lease descriptors,
the version 6 upgrade, that each version 5 row survives it, and the migration
note's downgrade order. Its sccache version and checksum must move with the
package's supported version.

The byte budget counts logical uncompressed bytes across active, sealed and
archived history; an archive contributes its sidecar's logical size, and
physical XZ bytes are reported separately.
`cache_outcomes_archive_headroom_bytes` is temporary atomic-replacement space
outside the retained budget. The site role's defaults render these values to
decimal text, so the admission guards accept both integers and decimal strings
and the TOML template casts them back to integers; booleans, floats and
non-numeric text are refused. The role installs
`buildlimits-outcome-archive.service` and its daily timer disabled, and enables
them only when recording, sccache mode and a segmented byte budget are
configured. Activation verifies the running supervisor's `retention.limits`
against the rendered values before enabling the timer, so a stale process
cannot pass with the previous policy.

Recording does not alter tokens or queue order, and the cache key is unchanged.
With the sccache backend it does run sccache over a generated shell shim in
place of `rustc`, so that each request reports its own result. A deployment
must install the recording-capable package and compatible journal readers
before enabling the host override. For the first upgrade from a pre-recording
pin, and for every later pin bump, deploy with
`-e build_limits_cache_outcomes=off -e build_limits_cache_outcomes_archive_enabled=false`,
verify the new reader and supervisor, then deploy without those overrides at a
quiet point. The recording-off pass omits every retention key, so a package
that predates them still parses the TOML. The admission role refuses the opt-in
while the pinned package is not yet installed or a restart remains pending. In
check mode it reports the required stage without changing the host. The
recording store and metrics live in the owner's state and user journal,
respectively; no site collector copies that private history.

The site's `test_buildlimits_retention_policy.py` renders the full forwarding
chain and both archive units, including the resource bounds and the absence of
a supervisor restart. `tests/test_admission_outcome_validation.py` runs the
parsed production policy guards and rejects invalid types, invalid ranges and
an archive timer under the legacy 12 MiB bound. The site's
`test_buildlimits_cache_outcomes.py` retains the staged recording contract. The
Molecule `rocky10` scenario seeds a legacy store before the first converge,
proves the opt-in preserves its salt and rows, and runs the installed CLI
against scaled fixtures for oldest-first age and byte eviction and for
retention beyond 10,000 rows and 12 MiB.

`tests/test_admission_outcome_validation.py` runs the parsed production
validation task through a disposable role. Its private event reader is shared
only with `test_admission_outcome_rollout.py` to identify the exact failed task
and its remedy. Keep that reader within these admission tests; it is not a
general `RoleHarness` interface.

#### Priority admission settings

The admission role also renders `admission_priority` (`off` or `gating`) and
`admission_priority_max_bypass` (1 to 1000, default `4`) into
`supervisor.toml`, but only while the policy is `gating`. With `off` the file
is byte-identical to the one an earlier release wrote, so a package pin that
predates the keys still starts. Gating needs a pin that includes
leynos/buildlimits#121; an older supervisor stops at start-up with status 2 on
the unknown keys. The role's default pin includes it; a site that overrides
`admission_package_rev` must confirm that its commit does too. Enable it in
stages: provision the new pin with the switch `off`, then set `gating` on one
host at a quiet point. The
[0.2.0 migration note](migration-0.2.0-build-limits-priority-admission.md)
carries the operator steps.

The `admission` role's `rocky10` Molecule scenario covers the gating path with
the pinned package and a real supervisor in a systemd container, so it does not
rest on template tests alone. Its `verify.yml` includes `tasks/priority.yml`,
which first requires the default converge to have rendered no priority keys and
to have left a ready supervisor. It then runs the role twice more: with
`admission_priority: gating` and a bound of 7, and with `off` again. Each of
those runs must start a new supervisor process. After each, the rendered
`supervisor.toml` must hold `admission_priority = "gating"` and
`priority_max_bypass = 7` while gating and neither key once off, the unit must
be active, and `build-limits-status --json` must report healthy and ready. An
unknown key makes the supervisor exit 2, so a pin that predates the keys fails
here before it reaches a host. The package's status reports only the queued
counts by class (`queued_gating`, `queued_ordinary`) and not the active policy,
so the scenario asserts those two counts are zero and uses the rendered file as
the evidence of the setting.

`tests/test_admission_priority.py` pins the rendering and the guard. Its
template tests render `supervisor.toml.j2` with the policy off and on, and
compare the on-render with the off-render apart from an explicit list of the
four lines the block adds, so an unrelated added assignment fails. Its guard
tests run the parsed production task in a disposable role: named boundary cases
cover the accepted and refused values, and two Hypothesis tests check that the
bound is accepted exactly from 1 to 1000, as an integer and as decimal text
with surrounding whitespace or leading zeros. Decimal text is limited to 19
digits, leading zeros included: the production task explains why the limit
exists, and named cases pin both sides of it. The bound is checked while the
policy is `off` too, so a bad value is reported when it is set.

### Host systemd verifier safety

Ordinary repository pytest must never launch the real systemd unit verifier,
including its user-manager mode, against the development host. On affected
systemd 257 builds,
[upstream regression #36540](https://github.com/systemd/systemd/issues/36540)
allows the verifier to replace the running user manager's private socket. The
result is `Connection refused` from clients using
`/run/user/UID/systemd/private`, even while the manager and its services remain
alive. Rocky 10 uses systemd 257; do not assume the major version establishes
whether a downstream fix is present.

The former `test_quota_bound_matches_the_installed_systemd` fixture ran an
invalid control probe before deciding to skip. A temporary unit file did not
isolate its runtime directory. That host-side test has been removed. Pure quota
grammar, property, and rendered-unit contracts remain in ordinary pytest. The
invalid control, default, largest supported quota, first overflow, and huge
quota, together with nine memory size forms, are checked by
`rocky10-codegraph-daemon/quota_parser.yml`, inside the disposable Molecule
platform with its own `/run` tmpfs. They run last, after live-unit assertions,
and fail rather than silently skipping a missing parser or a different systemd
major. Use `make test-podman` to exercise them.

#### Systemd parser observation module

`rocky10-codegraph-daemon/library/codegraph_quota_parser_info.py` is the
scenario-owned fixture module that runs those cases. It is deliberately not
part of a collection, and no role installs it: the scenario's `molecule.yml`
adds its own `library/` directory to `ANSIBLE_LIBRARY` in front of the
`df12.packaging` and `df12.agent_configs` module directories, so the module
resolves for this scenario without discarding the sibling scenarios' module
paths. `ANSIBLE_COLLECTIONS_PATH` is unchanged, and the `lint` block exports
the same three directories for the syntax check.

One invocation carries the whole case vector. The module takes `cases`, an
ordered list of `{id, directives}` entries, and `required_parser_version`. A
directive is `{name, value}`, and a case's directives must all belong to one
family: `CPUQuota`, or `MemoryHigh` with `MemoryMax`. A value is one to 256
characters with no control characters, surrounding whitespace or trailing
backslash, since each would add or join a unit-file line; otherwise values pass
through unchanged so deliberately invalid grammar stays test data. It validates
every case before touching the filesystem, writes one mode-`0600` unit per case
into a private mode-`0700` temporary directory, then runs the unit verifier in
its `--system` scope once per case, without a shell, an installed unit or a
user manager. It returns `parser` (`path` and `version`), `probe_directory`,
and one observation per case in submitted order carrying `id`, `family`, `unit`,
`directives`, `argv`, `returncode`, `stdout` and `stderr`. A recorded zero
exit does not mean a directive was accepted: systemd 257 reports a dropped
directive on stderr, so an observation carries both.

The module returns evidence, never a verdict. The expected outcome lives in
`quota_parser.yml`'s own `agent_tools_quota_parser_expected` table, which also
compares each memory case with
`agent_tools_codegraph_engine_memory_size_forms`, so production validation
never becomes its own oracle. A parser version mismatch, an unusable parser, a
subprocess that cannot start, or a failed cleanup fails the task. The probe
directory is reclaimed in every outcome, and the play asserts afterwards that
it no longer exists. Check mode still observes, because the state is
disposable, and normal execution reports `changed: false` without a managed
configuration change.

`tests/test_codegraph_quota_parser_info.py` exercises the module in process at
its single process boundary. It substitutes `AnsibleModule.get_bin_path` and
`AnsibleModule.run_command` with the table-driven `ProbeRecorder` in
`tests/systemd_parser_probe.py`, which records each unit the module wrote
before answering. No test can reach the host parser that way, and one test
feeds the module's own captured `--system verify` argv to
`reject_host_verifier` to prove the host refuses it. The static scan already
covers the module's directory, but it cannot see a command resolved through
`get_bin_path`; the module's tests and the runtime audit guard cover that gap
instead.

`tests/test_codegraph_quota_parser_info_properties.py` states the same
validation bounds as Hypothesis properties over generated identities and
values, with explicit examples at the 64-character identity limit and the
256-character value limit. It also asserts that every requested case yields one
observation in request order and that the probe directory is reclaimed.

One invocation replaces fourteen `copy` iterations and fourteen `command`
iterations, so the fixture's remote module dispatch falls from 28 to 1 while
still running fourteen real parser subprocesses.

`tests/test_systemd_verifier_isolation.py` statically scans known process-call
forms and their literal arguments in the ordinary Python test roots. The
repository pytest session also installs
`systemd_verifier_guard.reject_host_verifier` as a Python audit hook before
fixtures run. It checks supported process-creation audit events and shell
command tokens, rejecting known direct and shell verifier attempts before
process creation, including aliased `subprocess.run` calls. This guard covers
known call forms; it is a repository-test boundary, not a sandbox for
adversarial child programs or arbitrary external commands. Container playbook
commands execute inside the container and do not inherit the host Python audit
hook.

The caller audit found one host verifier path: the removed quota fixture and
its four parameter cases. It found no other real unit-verifier callers. The
build-limits `systemd_user` scenarios that created uniquely named units and
slices under the developer's manager were real host acceptance, not pure unit
tests; they moved with the package to leynos/buildlimits and no longer run
here. This audit does not claim that an individual historical private-socket
failure was timed to a particular test invocation, or that every host
acceptance operation is inert.

If the private socket has already been replaced, upstream documents
`daemon-reexec` as recovery. An operator must assess active workloads and
authorize this host action; tests must never run it automatically. If the
public user bus is reachable, the following selects that transport while
avoiding the damaged private socket:

```bash
env -u XDG_RUNTIME_DIR \
  DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus" \
  systemctl --user daemon-reexec
```

After recovery, check manager connectivity and the existing admission groups
and held tokens. A restored socket alone does not prove cached compilations
have finished. Do not restart services, kill the user manager, or release
compiler tokens as a substitute for accounting for active work.

### Provisioning collection

`df12.buildlimits` provides three roles and three modules.

- `guildmaster` installs the pinned RPM after checking its SHA-256, sets
  `GUILDMASTER_OPTS`, adds clients to `guild`, and activates and verifies the
  daemon by the capacity in its command line. It restarts the daemon only
  through `tasks/restart.yml`, which stops the listed user services and waits
  until nothing holds the device. Check mode skips post-activation capacity
  verification because it has not applied the planned service changes.
  `tasks/clients.yml` is the client entry point (`tasks_from: clients`): it
  grants the group and then, when `guildmaster_activate` is true, runs
  `client_managers.yml`. That file asks `user_manager_info` for each client and
  includes `client_manager_refresh.yml` only for a manager whose process
  credentials lack the group, or for a stopped manager whose account lingers.
  The refresh drains the client's configured units, waits for an empty holder
  scan while the pool is active, re-reads the manager, replaces
  `user@UID.service` only when the drain did not already leave it current,
  proves the new process holds the group and answers through
  `systemctl --user`, and starts the units that were running again. A failed
  unit-state probe fails the run rather than treating an unknown state as
  inactive. It never derives the decision from the grant's `changed` result.
  Check mode lets the service module report the restart it would make and skips
  the drain, readiness and verification steps. The analysis roots
  (`guildmaster_analysis_roots`) default to the host's own `/proc`, linger and
  runtime directories, so a fixture can point them elsewhere.
  `tests/test_guildmaster_check_mode_behaviour.py` runs the production
  activation and verification tasks through the local role harness with
  read-only fixture commands. An empty current-invocation journal must pass in
  check mode and, when the command line names the configured capacity, during
  actual activation too; a command line that names another capacity, or a
  journal line that disagrees with it, must fail. The fixture refuses service
  mutations and never touches a real host's pool.
- `admission` installs the `buildlimits` package from
  [leynos/buildlimits](https://github.com/leynos/buildlimits) as a uv tool at
  the commit in `admission_package_rev`, writes `supervisor.toml` and the
  `buildlimits.slice`, `buildlimits-supervisor` and `buildlimits-sccache` user
  units, restarts the supervisor gracefully when anything it runs changed, and
  verifies that the running supervisor holds the device group, reports itself
  healthy, and has the configured soft and hard open-file limits in
  `/proc/PID/limits`. The install decision reads uv's receipt
  (`uv-receipt.toml` in the `buildlimits` tool environment): the requirement
  `git = "<repository>?rev=<commit>"`, `python = "3.14"` and the console
  scripts the selected mode uses mean the pinned package is installed. Six are
  required in every mode; the archive command is required only when recording
  is selected, so a deliberate downgrade to a package that predates it still
  converges. Otherwise the role runs
  `uv tool install --python 3.14 --reinstall --force` and notifies the restart.
  Each console script must be a link into the `buildlimits` environment that
  leads to an executable file. The role resolves a symlinked uv tool directory
  on the managed host before comparing those link targets. Otherwise the role
  reinstalls, and a host that must install needs `git` (checked first). After a
  verified start of a supervisor with no restart pending (a marker, written by
  any run that changes the package, configuration or a unit and removed by a
  successful restart, so that deferred or interrupted activation is completed
  before anything is retired), it removes the vendored package's `build-limits`
  tool environment and `~/.local/src/build-limits` as directories, never
  through uv's tool removal, which would delete the shared console-script
  links. The units satisfy the contract in the package's user's guide ("Units
  the restart relies on"), which `tests/test_buildlimits_unit_contract.py` pins
  by rendering the templates. The site setting `build_limits_nofile_limit`
  passes through `build_limits_user_nofile_limit` to `admission_nofile_limit`
  (default `524288`, minimum `4096`). The role preflights the user manager's
  hard limit and `fs.nr_open`, then renders `LimitNOFILE=soft:hard` for the
  supervisor only. Before installing anything, `tasks/credentials.yml` waits
  for the owner's manager bus within `admission_manager_ready_retries` and reads
  `admission_proc_root/<MainPID>/status` to refuse a manager whose credentials
  lack `admission_device_group`. The refusal names the guildmaster automatic
  recovery and the standalone manual restart. Verification reads the
  supervisor's credentials through `admission_supervisor_status_path` and the
  same predicate. The managed sccache service retains its inherited limits and
  must be inspected separately when diagnosing its process resource needs.
- `handover` applies the `compiler_wrappers` plan through
  `df12.agent_configs.toml_file` and `json_file`, and owns its environment
  files outright.
- `user_manager_info` reports whether a running user manager holds a group. The
  decision is in `module_utils/user_manager.py` with an injectable account
  database: `inspect` resolves the account, group, linger state, unit state and
  main process credentials, and reports `stale` only for an active manager
  whose live process lacks the group while the account holds it. A vanished
  process is reported as not running. The account and group lookups are a
  parameter so a fixture can script them; the module passes the host's name
  service. `module_utils/proc_credentials.py` parses the four `Gid:` fields and
  `Groups:` and accepts the filesystem GID or a supplementary group, which are
  the identifiers a Linux file access check uses. The `process_has_group`
  filter exposes the same predicate to templates.
- `guildmaster_info` reads the unit's state, the capacity its current
  invocation logged and the device's holders from `/proc`, and never opens the
  device. It queries the capacity with `journalctl --system`, because without
  `--system` a caller who can read only its own user journal gets an empty,
  successful answer instead of a permission failure. Its query helpers raise
  `QueryError` when `systemctl show` or `journalctl` fails, and only `main()`
  turns that into a module failure, so an unreadable journal is never reported
  as a missing capacity. The helpers live in
  `plugins/module_utils/guildmaster_pool.py` and take a command runner as
  `Callable[[list[str]], tuple[int, str, str]]`, so the module stays under the
  400-line ceiling and the query boundaries are directly testable.

  `read_pool` makes the sequence explicit. It reads `systemctl show` once,
  queries `journalctl --system` for that `InvocationID` when it is non-empty,
  reads the first read's `MainPID` from `/proc` (its `stat` and `cmdline`),
  then reads `systemctl show` again with the same properties. The `/proc` read
  counts as `argv_capacity` only when the unit was active at the first read and
  is still active on the same `MainPID` at the recheck; otherwise
  `argv_capacity` is null and `argv_error` states why. The second read supplies
  `active_state`, `sub_state`, `result`, `exec_main_status`, `main_pid` and the
  reported `invocation_id`, so a unit that stops during the observation is not
  reported as active. If the second `InvocationID` differs, including becoming
  empty, the capacity is discarded and `invocation_changed` is true. With no
  `InvocationID` the module makes one read, returns no capacity and reports
  `invocation_changed: false`. A failed recheck raises a `QueryError` labelled
  `failed after journal query`, distinct from the first read's failure, so a
  transport failure is never confused with missing evidence. The recheck
  reduces the window between evidence and report without making it atomic:
  systemd may still replace the invocation after the last read, and the module
  documentation states that limit.

  `logged_capacity` is therefore null for exactly three reasons: the unit has
  no invocation, the invocation's readable journal holds no capacity line, or
  the invocation changed during the observation. `invocation_id` and
  `invocation_changed` distinguish them. A null value is normal for a pool that
  has run long enough for the journal to rotate, so it is corroboration, not
  evidence. `restart.yml` keeps using the module unchanged; its drain wait reads
  `holders` and `holders_complete`, which are unaffected.

  Between the journal query and the recheck, the module reads the main process's
  `/proc/<MainPID>/cmdline` and start time (`guildmaster_process.py`) and
  derives the capacity with `guildmaster_argv.capacity_from_argv`. That
  function reproduces the daemon's own rule from the downstream `--tokens`
  patch: both `--tokens N` and `--tokens=N`, the last occurrence wins, only a
  positive decimal integer within 64 bits, and it fails closed on an absent
  option, `--`, `-o` (separate or attached, as in `-ofoo`), an attached
  `--tokens5` and a dangling `--tokens`; each refusal raises
  `guildmaster_argv.ArgvError`, which `attribute_argv` turns into the evidence
  error rather than a module failure. The reading is returned as
  `argv_capacity`, `argv_error` and `argv`, and is withheld (null, with a
  reason) unless the recheck shows the unit still active on the same
  `InvocationID` and `MainPID`. The start time is read before and after the
  command line so a recycled identifier is never attributed to the unit.

  `read_pool(run, unit, proc_root=None)` takes the proc file system as a
  parameter, defaulting to `/proc`; `gather(module, proc_root)` in
  `guildmaster_info.py` passes the same root to `read_pool` and
  `device_holders`, so unit tests can supply a fake tree. The process helpers in
  `module_utils/guildmaster_process.py` are:

  - `read_main_process(proc_root, pid)` returns a `MainProcess` (`pid`,
    `start_ticks`, `argv`). It raises `ProcessReadError` when the process
    cannot be read, or when its start time differs before and after the
    command-line read.
  - `read_unit_main_process(properties, proc_root)` returns a `ProcessRead`
    (`process`, `error`). It reads nothing for a unit that is not active,
    reports an active unit without a `MainPID` as an error, and turns
    `ProcessReadError` into that error text, so a process read never fails the
    module.
  - `attribute_argv(first, latest, read)` returns `ArgvEvidence` (`capacity`,
    `error`, `argv`). It accepts the read only when the recheck shows the unit
    still active on the first read's `MainPID`, and otherwise states why the
    capacity is withheld.

- `guildmaster` verifies capacity in `tasks/verify.yml` by waiting until the
  unit settles with a derivable capacity, then asserting
  `active_state == 'active'` and `argv_capacity == (guildmaster_tokens | int)`,
  then asserting that any retained journal line agrees. The wait never depends
  on the journal line. Its `until` stops on `guildmaster_state is failed` as
  well as on a settled unit, so a failed query surfaces at once instead of
  being retried until its diagnostic is replaced. A `block`/`rescue` around the
  wait classifies the terminal result, and every rescue branch ends in
  `ansible.builtin.fail`; classification never swallows the failure it
  describes. In order, a query failure re-fails with the module's `msg`, an
  empty `invocation_id` reports that there is no current invocation, a unit
  whose `active_state` is not `active` reports that it never settled, a true
  `invocation_changed` reports unstable evidence, and anything else reports
  that the argument vector establishes no capacity, quoting `argv_error`. The
  retry budget has a floor of one retry: at `guildmaster_start_timeout: 0` a
  zero budget would leave `until` unevaluated, so the task could never fail and
  the classification would be skipped in favour of the bare assertion. The
  assertions stay outside the block with their exact predicates, so a live
  mismatch and a stopped unit still decide there. Ansible's `until` evaluates
  `failed_when` before the condition and retries a failed result whenever the
  condition is false, which is why the predicate has to test for failure
  explicitly. Fixtures start a real idle process and report its PID as `MainPID`
  (`spawn_daemon` in `tests/guildmaster_command_doubles.py`), because the
  module reads the real `/proc`.
- `compiler_wrappers` keeps its record as versioned JSON, readable only by its
  owner. Each entry holds `path`, `format`, `key`, `prior` (`null` when the key
  was absent) and `managed`. Its planning functions in
  `module_utils/wrapper_handover.py` are pure; `wrapper_files.py` reads the
  settings and stores the record.

The `guildmaster` scenario runs in a rootless systemd container and checks
installation, idempotence, and the refusals without CUSE and on a checksum
mismatch. A separate labelled block runs the production `verify.yml` against
simulated, read-only `systemctl` and `journalctl` doubles, with idle processes
whose command lines stand in for the daemon's: a retained matching capacity
passes, a rotated journal line still passes, a journal that disagrees with the
command line fails, a command line with another capacity fails the assertion, a
command line without `--tokens` fails closed, and a failed journal query keeps
its own message. Each case captures `ansible_failed_task` and the message,
asserts both, and the doubles refuse any command that is not a read. The block
fixes `PATH` to the doubles plus `/usr/bin:/bin`. That prefix does not by
itself prevent fall-through to a real command in `/usr/bin`; the guarantee is
the install task, which creates both executable doubles and stops the block
before any verification if either write fails. The directory is removed in
`always`. Those cases are controlled simulations of the verifier's decisions,
not CUSE or device coverage. The module and role behaviour is otherwise proved
without a container: `tests/test_guildmaster_verify_role.py` runs the same
production file with stateful doubles, and
`tests/test_guildmaster_check_mode_behaviour.py` covers the dry run, including
a notified restart handler. Its missing-module case supplies a container-owned
failing `modinfo` probe to the included role through a scoped `PATH`, disables
kernel-package installation for that case, and always removes the probe.
Rootless containers share the host kernel: available module metadata does not
establish that a CUSE device can be exposed. The negative case must therefore
control metadata absence rather than depend on the host kernel or accept a
generic systemd dependency error. The existing actionable refusal assertions
remain mandatory. The `admission` scenario runs the role as a lingering owner,
with a FIFO held open by a system service standing in for `/dev/guild` and a
fake sccache. It seeds the vendored package's `build-limits` tool environment,
staged source and a stale console script that exits 99, then converges the role
with real uv and the pinned commit from GitHub. It requires the receipt to name
the pin and Python 3.14, `uv tool list` to show `buildlimits` and no
`build-limits`, the legacy paths to be gone and all seven console scripts to
resolve into the new environment. It checks a cached compile in the managed
server, an uncached compile in an admitted scope, the return of every token,
and refusal of a supervisor that lacks the device group. It then installs an
earlier buildlimits commit from before the graceful restart and upgrades in two
runs, as deferred or interrupted activation would. The first, with
`admission_activate: false`, installs the pin without restarting the supervisor
or retiring a seeded stand-in for the vendored environment. The second, with
inputs unchanged, finds the pending-restart marker, restarts the supervisor
onto the pin with a new process and the cache back, and only then retires the
stand-in. The scenario next starts from the first graceful upstream release
with one cached build holding its only slot and another queued. Its driver
releases the running build only after the role's production handler begins
stopping the supervisor; it requires both builds to finish and admission to
recover healthy. `tests/test_admission_handler_recovery.py` composes the
production install, unit, adoption, handler and retirement files in a disposable
`RoleHarness` fixture. Its systemctl stand-in belongs only to these role
tests; it is not a second role implementation or a reusable API. The local
fixture supplies the verification outcome after the real handler; Molecule runs
the production status verifier against systemd.

The `admission` role's `rocky10-manager-refresh` scenario exercises the real
user-manager lifecycle rather than a mocked account database. It starts a
lingering manager before the group grant, runs the production `clients` entry
point as root and the production admission role as the owner, and requires one
replacement whose manager and supervisor credentials hold the group. It records
the manager and bystander process identifiers so a second unchanged convergence
must leave both running and unchanged, then recreates stale credentials by
restarting the manager between removing and restoring the account's membership.
A transient unit in `buildlimits.slice` proves that a manager replacement
terminates work outside the configured drain list, and the enabled supervisor
and cache must return. Fault cases cover a bounded restart failure, check mode
and a stopped lingering manager. The bounded restart failure must end within 60
seconds, measured around a nested `ansible-playbook` run. That run enables
pipelining itself, because Molecule's generated `ansible.cfg` does not and the
limit should measure the role and not the container engine's call overhead.

The `admission` scenario runs the role as a lingering owner, with a FIFO held
open by a system service standing in for `/dev/guild` and a fake sccache. It
seeds the vendored package's `build-limits` tool environment, staged source and
a stale console script that exits 99, then converges the role with real uv and
the pinned commit from GitHub. It requires the receipt to name the pin and
Python 3.14, `uv tool list` to show `buildlimits` and no `build-limits`, the
legacy paths to be gone and all seven console scripts to resolve into the new
environment. It checks a cached compile in the managed server, an uncached
compile in an admitted scope, the return of every token, and refusal of a
supervisor that lacks the device group. It then installs an earlier buildlimits
commit from before the graceful restart and upgrades in two runs, as deferred
or interrupted activation would. The first, with `admission_activate: false`,
installs the pin without restarting the supervisor or retiring a seeded
stand-in for the vendored environment. The second, with inputs unchanged, finds
the pending-restart marker, restarts the supervisor onto the pin with a new
process and the cache back, and only then retires the stand-in. The scenario
next starts from the first graceful upstream release with one cached build
holding its only slot and another queued. Its driver releases the running build
only after the role's production handler begins stopping the supervisor; it
requires both builds to finish and admission to recover healthy.
`tests/test_admission_handler_recovery.py` composes the production install,
unit, adoption, handler and retirement files in a disposable `RoleHarness`
fixture. Its systemctl stand-in belongs only to these role tests; it is not a
second role implementation or a reusable API. The local fixture supplies the
verification outcome after the real handler; Molecule runs the production
status verifier against systemd.

A final nested play points the supervisor at a missing device, requires the
bounded readiness query to fail with service and journal diagnostics, and
reapplies the scenario settings to verify recovery. The role harness runs the
production verification tasks through real Ansible and captures retry, failure
and continuation events for persistent and transient command failures, invalid
status documents, stopped or vanished processes, and missing group membership.
Descriptor limit coverage checks the default, an override and invalid values;
the systemd scenario checks the rendered limit, the running process's effective
soft and hard values, and idempotence. A concurrent-request smoke test
exercises more than 1024 supervisor descriptors and checks that compiler
children retain the requested `(1024, 4096)` open-file limits, umask and
niceness. Its fixture drains client replies concurrently, as real adapters do,
so unread progress responses cannot create fixture backpressure.
`fake_sccache.py` and `nofile_smoke.py` are Molecule fixtures under the
scenario's `files/`; `nofile_smoke.py` follows the package's own fixture of the
same name and imports `buildlimits`, so refresh it when a pin bump changes the
protocol it drives. `_child_script(release, nice)` and
`_has_full_queue(queued)` stay local to `nofile_smoke.py`; they are not shared
fixture or production APIs.

Three fixtures exercise cached work that outlives its build, in the shapes the
supervisor treats differently since buildlimits ADR 012. Under the
operator-driven `manual` policy, `cached_wait.py` kills builds whose blocking
compilers the fake cache has already spawned; their visible compiler roots keep
every token retained, a later build queues, and only `build-limits-recover`
releases the pool. Under the default `starved` policy, `cached_starved.py`
holds visible roots past the package's visible-root grace and requires the
automatic stop path. `cached_attributed.py` then kills builds whose work still
waits on a jobserver FIFO before any compiler spawns; with nothing visible,
attribution must return the tokens with no recovery phase, no new recovery
attempt and the same cache `MainPID`, and the next build must be admitted at
once. All three share `cached_build.py` and read the supervisor through
`cached_wait_status.py`. `await_detached` accepts only a reading that already
shows visible roots and returns that reading, because both visible-root
exercises assert on it. `tests/test_buildlimits_starved_exercise.py` pins the
install list and the order and policy the automatic exercises run under.

The existing launcher preserves the caller's soft limit and caps its hard limit
at the supervisor's hard limit; a caller soft limit above that ceiling is
refused. Choose an override that accommodates the compilers' needs. These
checks validate the repository change; only a post-provisioning host inspection
establishes that a host has applied the new unit, and successful reruns of
previously affected gates establish their own results.

#### Sandboxing options in user units

Every unit the admission role installs runs in the owner's *user* manager.
systemd.exec(5) documents that file-system namespacing is not available to user
services on its own. In systemd 257, options such as `PrivateTmp=`,
`PrivateDevices=`, `ProtectHome=`, `ProtectSystem=`, `ReadOnlyPaths=`,
`ReadWritePaths=`, `InaccessiblePaths=`, `BindPaths=`, `BindReadOnlyPaths=`,
`BindLogSockets=`, `TemporaryFileSystem=`, `PrivateIPC=`, `PrivateMounts=`,
`ProtectHostname=`, `ProtectClock=` and `ProtectKernel*=` make the user manager
enable `PrivateUsers=` implicitly. That namespace maps only the owner's uid, so
root-owned `/` and `/home` appear as uid 65534 and any path-trust check that
requires the user or root as owner refuses them. `PrivateTmp=yes` broke the
outcome archive this way. Do not add any of them to a user unit; keep
`NoNewPrivileges=`, `UMask=` and the control group (cgroup) limits.
`RestrictNamespaces=` filters system calls and needs no namespace, so it is
allowed. Use a system unit when a service needs real sandboxing.
[ADR 0031](adrs/adr-0031-no-namespace-sandboxing-in-user-units.md) records the
decision. `tests/test_buildlimits_user_unit_sandboxing.py` pins the forbidden
set against every rendered template, and the admission Molecule scenario starts
the archive service through the user manager (`tasks/archive_service.yml`) so
its rendered properties are exercised, not only the command.

The role writes the archive units even when `admission_activate` is false, and
a timer that an earlier run enabled keeps firing.
`tasks/archive_unit_reload.yml` therefore asks the user manager, through
`NeedDaemonReload`, whether it holds an older definition of either archive
unit, and reloads it if so. It leaves unasked only a manager with neither a
private socket nor a process; otherwise a timeout, an error or an unreadable
answer fails the run. It runs before the supervisor's units are written, and a
reload restarts nothing. `tests/test_admission_archive_unit_reload.py` covers
it.

#### Bumping the buildlimits pin

`admission_package_rev` in
`ansible/ansible_collections/df12/buildlimits/roles/admission/defaults/main.yml`
is the only place the repository names the installed commit; a test fails if
it appears anywhere else under `ansible/`. To adopt a newer release:

1. Pick the commit on `main` in leynos/buildlimits. Read its user's guide
   ("Units the restart relies on" and "Restart the supervisor after an
   upgrade"), its migration notes and its pull requests since the current pin.
2. Replace the 40-digit value, and nothing else. The role refuses an
   abbreviation, a branch or an upper-case value.
3. If the unit-file contract changed, update the templates and
   `tests/test_buildlimits_unit_contract.py` together. If the supervisor's
   configuration keys changed, update `supervisor.toml.j2`: an unknown key
   stops the new supervisor's start-up with status 2. The priority keys are
   rendered only while `admission_priority` is `gating`; a pin bump that
   enables gating must include leynos/buildlimits#121.
4. If the status or recovery wording the managed agent prompt quotes changed,
   update the "Compile admission" section of
   `ansible/site_files/agent-instructions.md` and the phrase list in the site's
   `test_agent_tools_prompt_parity.py`.
5. Refresh the Molecule fixture `files/nofile_smoke.py` from the release's
   `tests/fixtures/nofile_smoke.py` if the protocol it drives changed.
6. Run the gates, including `make test-podman`, which installs the new commit
   with the real uv and upgrades in place from an earlier commit.

On a host the change reinstalls the package and restarts the supervisor through
`systemctl --user restart buildlimits-supervisor.service`. From a release with
the graceful restart that waits for running compiler groups. The first restart
off a host that still runs an older release is the older, disruptive one; the
[migration note](migration-standalone-buildlimits.md) describes how to prepare
for it.

The init image masks `systemd-logind`, so its `prepare.yml` unmasks it for
lingering. Its `prepare.yml` also makes `/etc/shadow` readable by its owner: on
Ubuntu runners an AppArmor profile denies `unix_chkpwd` every capability that
would let root read Rocky's mode-`0000` file, so PAM's account check fails and
the owner's user manager never starts. If the manager does fail, `prepare.yml`
reports its status, journal, PAM configuration and an `strace` of the account
check. `tests/test_buildlimits_handover_role.py` runs the `handover` role
through the role harness, and `tests/test_buildlimits_roles.py` pins the
argument specifications, the package pins and the drain-before-restart order.

### Site roles and ownership of keys

`build_limits_user` runs before `sccache_user` in the owner's play, so the
handover gives recorded wrapper settings back before `sccache_user` writes
`RUSTC_WRAPPER` again when admission is disabled. `sccache_user` skips
`RUSTC_WRAPPER` while `dev_env_build_limits_enabled` is set: the site maps that
flag onto the role's `sccache_user_manages_rustc_wrapper`, so every managed key
has one writer. `build_limits_user` takes over Cargo's `build.rustc-wrapper` and
`build.rustdoc`, and the `RUSTC_WRAPPER`, `RUSTDOC`, `BUILD_LIMITS_RUSTUP` and
`BUILD_LIMITS_HEARTBEAT_SECS` entries in the Codex and Claude environments. It
also owns `~/.config/environment.d/60-build-limits.conf` and
`~/.bashrc.d/60-build-limits`. To hand over another file, add its settings to
`build_limits_user_settings` in `vars/main.yml`. A wrapper key lists
`build_limits_user_replaceable_wrappers`; any other key replaces nothing.

For Codex, those four values live in `~/.codex/config.toml` under
`shell_environment_policy.set.RUSTC_WRAPPER`,
`shell_environment_policy.set.RUSTDOC`,
`shell_environment_policy.set.BUILD_LIMITS_RUSTUP` and
`shell_environment_policy.set.BUILD_LIMITS_HEARTBEAT_SECS`. Codex ignores a
top-level `[env]` table when creating tool shells, so these explicit values
reach those shells independently of the systemd user environment. See the
[Codex compile-admission migration note](migration-issue-332-codex-shell-environment-policy.md)
for the field trace and migration behaviour.

Two Codex settings that the roles write have opposite types, and Codex refuses
to start on either mistake. `project_doc_max_bytes` must be a number, so the
`agent_tools` task renders it with `| int` and relies on the collection's
native Jinja types (`ANSIBLE_JINJA2_NATIVE`). That task sets no file mode,
because the MCP server modules publish the file as 0600 and a second mode would
report a change on the next run. Every value under
`shell_environment_policy.set` must be text, so the `sccache_user` task renders
each with `| string`, which stops native types turning `"45"` into `45`.
`sccache_user` also removes the top-level `[env]` table that earlier releases
wrote; see its [migration note](migration-0.2.0-codex-sccache-environment.md)
and the 2026-12-17 addendum to
[ADR-005](adrs/adr-0005-structured-config-modules.md). The instruction limit
has its own [migration note](migration-0.2.0-codex-project-doc-budget.md).
`tests/test_codex_config_settings.py` reads the written file back as Codex
would. The `toml_file` tasks that write `~/.codex/config.toml` pass
`mode: '0600'`: the goals feature and the instruction limit in `agent_tools`,
and the environment settings in `sccache_user`. The MCP server and subagent
tasks pass no mode. Their modules, `codex_cli_mcp` and `codex_cli_subagent`,
replace the file with a new one that only its owner can read whenever they
change it. The `~/.codex` directory tasks use `0700`, and `agent_tools` ends
its Codex writers with `codex_config_private.yml`, which tightens a file that
no setting changed. A `toml_file` task with no mode would keep an existing
file's mode, which is how a `0644` file survived.
`tests/test_codex_config_private.py` runs these tasks against a home that holds
`0644` and `0640` files, and the `agent_tools` and `sccache_user` Molecule
scenarios plant one and assert `0600` after converge; see the
[migration note](migration-0.2.0-codex-config-private.md).

To move the guildmaster pin, take both checksums from the new release's
published `SHA256SUMS`, never from bytes just downloaded, and update
`guildmaster_release` and `guildmaster_packages` together.

### Tooling notes

Skylos names a module by stripping its path at the first of `src`, `lib` and
`python` it meets while iterating a set. Under some hash seeds a module under
such a directory would keep a `src` or `python` component in its dotted name
and match none of the declared entry points. The installed `df12-skylos`
command runs the native scan under one fixed seed (df12-python-lints#81), so
the verdict no longer depends on the caller's environment, and a
`PYTHONHASHSEED` set here has no effect.

## rust_crates Role

The `rust_crates` role installs user-scoped Rust command-line tools. Most tools
are installed with `cargo-binstall` in a single loop. Two exceptions,
`weave-cli` and `weave-driver`, are installed with `cargo install` from
`tasks/weave.yml`. That task file is imported from `tasks/main.yml` by the task
"Install and verify the pinned Weave tools", and the focused maintenance
playbook `ansible/weave.yml` reuses it with `tasks_from: weave` to reconcile an
existing host; the playbook removes the legacy global activation before
installing, and changes nothing else. Both crates come from the upstream
`Ataraxy-Labs/weave` GitHub repository at the `v0.7.1` tag, because they are
not published at that version on crates.io. The install passes `--locked` and
`--force`, and sets an explicit owner-scoped Cargo root,
`--root {{ ansible_env.HOME }}/.cargo`, so that Cargo's provenance is read from
the same root the install writes to.

The pin lives in exactly one place: `rust_crates_weave_version` in
`ansible/ansible_collections/df12/workstation/roles/rust_crates/defaults/main.yml`,
which holds the bare version (for example `0.7.1`). The role derives the
`v<version>` tag, the provenance regular expression and every executable
version probe from it, and `tests/weave_pin.py` hands the same value to the
contract tests. The repository-level fixtures in
`tests/test_rust_crates_role.py` and the site's `test_weave_deployment.py`
build their converged provenance lines and executable output from that value,
so they follow a bump without edits. A bump therefore edits the default and
`test_weave_pin_is_the_audited_release`, which keeps the audited release as an
independent literal. `tests/test_weave_alternate_pin.py` renders the provenance
pattern, expected versions, install tag and version checks with the real pin
and with a synthetic `9.9.9`, so a template that hard-codes the current release
fails before a bump. The Molecule fixtures under
`ansible/ansible_collections/df12/workstation/roles/*/molecule` play the part
of the upstream release and keep the version literal; move them, and the tests
that pin them (`tests/test_rust_crates_molecule.py` and
`tests/test_mcp_cli_weave_fixture.py`), in the same change.
`tests/test_mcp_cli_fake_cargo_installs.py` runs the MCP scenario's fake Cargo
and fake Weave against the pin and asserts the resulting sidecars, package
listing and probes, so a fixture left behind fails there rather than in
Molecule. Move the pin together with the `weave-git-merge` skill, never ahead
of it.

The cargo-binstall bootstrap and ordinary crate loop deliberately omit version
constraints. On first installation, Cargo or cargo-binstall resolves the
current release. On subsequent playbook applications, the module treats any
installed version as satisfying `state: present`. This prevents a user update
from being overwritten or rolled back merely because the provisioning playbook
was refreshed. The tagged Weave source remains the explicit exception because
its source repository is part of the installation contract.

The GitHub install is made idempotent by a source-aware guard rather than
`cargo`'s own "already installed" check, which ignores the source. The role
queries `cargo install --list` at the canonical root, then inspects the
installed executables. Installation is skipped only when the recorded source
matches the tagged GitHub repository and the corresponding canonical executable
reports the expected `v0.7.1` version; Cargo metadata alone is not trusted,
because a replaced or missing binary can leave matching metadata behind. The
guard accounts for the package-to-executable mapping: `weave-cli` installs the
`weave` executable, so `weave --version` is the relevant probe for that
package. When either check fails, the install runs with `--force`, so a tool
installed from a different repository, a different tag, crates.io, or a
`rev=`-pinned source is replaced with the intended tagged build rather than
being left in place by cargo's own version check. A verbosity-gated
`Report Weave crate install decision` task reports that per-crate outcome
before the install runs, and deliberately does not print the complete
`cargo install --list` result.

After installation, the role verifies both absolute executable versions under
`~/.cargo/bin`, probes the `weave check --help` capability, and verifies the
versions resolved on the managed PATH, where a user-local shim precedes Cargo.
A stale shadow fails verification; operator-owned files are never deleted. The
other cargo-binstall crates and the separately guarded mcp CLI are unchanged by
this provisioning path. See the Weave deployment and recovery guide (held in
the site repository) for the global merge-driver registration, the user-wide
enrolment and repository bypass behaviour and the reconciliation procedure.

The `weave` role keeps driver registration in `tasks/main.yml`, which needs
`community.general.git_config`, legacy removal in `tasks/legacy.yml`, and
user-wide enrolment in `tasks/attributes.yml`. Legacy removal beyond the marked
block is one call to `df12.agent_configs.weave_attributes_cleanup`; enrolment
uses `ansible.builtin.blockinfile`. `ansible/weave.yml` imports
`tasks/legacy.yml` on its own before installing Weave, so a reconciliation run
needs `ANSIBLE_COLLECTIONS_PATH` to include `ansible/ansible_collections`. That
split lets `tests/test_weave_enrolment_behaviour.py` converge the enrolment
tasks on localhost through `tests/test_weave_enrolment_utils.py`, with a scratch
`HOME`, `GIT_CONFIG_NOSYSTEM=1`, the repository's collections and real Git,
without installing `community.general`. Add new enrolment behaviour to
`tests/features/weave_user_wide_enrolment.feature` rather than asserting on
rendered Jinja alone. The data, Markdown and lock-file refusal list lives in
`roles/weave/vars/main.yml`, not defaults, so inventory cannot override it; see
[ADR 0020](adrs/adr-0020-weave-user-wide-enrolment.md)
and the ownership addendum in [ADR 002](adrs/adr-0002-collection-boundary.md).

The cleanup module is a thin I/O entrypoint over the pure `weave_attributes`
module utility. Its contract is:

- **Inputs.** `path` is the resolved attributes file. The module resolves it
  with filesystem-aware symbolic-link resolution, so a `..` after a link
  component addresses the link target's parent. `historical_extensions`,
  `enrolled_extensions` and `refused_extensions` are typed lists of strings
  supplied by the role. The module validates only the historical vector,
  because each entry is interpolated into a line pattern; the enrolled and
  refused vectors are role policy and are validated later, in
  `tasks/attributes.yml`. Because the module enforces its typed inputs, the
  role reduces the inventory value to a cleanup-safe enrolled vector in
  `tasks/legacy.yml`: a mapping enrols its keys, a bare string enrols itself,
  an iterable enrols its string elements, and any other value enrols nothing.
  That preserves the membership the previous Jinja loop applied, so an invalid
  inventory value still lets cleanup remove the refused line before validation
  fails the converge.
- **Predicate.** A historical extension is removable when it is not in the
  enrolled vector, or when it is in the refused vector. Removal therefore runs
  before validation and still cleans a refused extension that an invalid
  inventory requests.
- **Matching and preservation.** Only an exact `*.<extension> merge=weave`
  line is removed, with an LF or CRLF terminator, and every duplicate is
  removed. All other bytes are preserved, including comments, near matches,
  other drivers, mixed newline styles and a missing final newline. A missing
  file and an empty removable set are no-ops that do not rewrite. A symbolic
  link is resolved once for the read and the rewrite and checked again after
  it, so a link retargeted before or during the rewrite fails the module
  instead of writing the wrong file or reporting a success that leaves the
  named file uncleaned.
- **Result schema.** The module returns `path`, `changed`, `file_existed`,
  `removed_count`, `removed_extensions`, `removable_extensions` and
  `removed_lines`, plus a content `diff` when `--diff` is requested and the
  file was read. A missing file and an empty removable set skip the read, so
  neither reports a diff that would describe an unread file as empty. Check
  mode computes the same result without writing.
- **Reuse policy.** It reuses `log_operation` but deliberately not
  `expand_path`, which collapses `..` lexically and would address a different
  file when a symbolic link precedes the `..`. It does not use
  `atomic_write_text`, which is UTF-8 text-oriented: the cleanup needs byte
  preservation and an atomic replacement of a symlink's target with its
  ownership and mode retained, so it stages bytes beside the resolved target
  and calls `AnsibleModule.atomic_move`.

The pure utility is tested in
`ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/module_utils/test_weave_attributes.py`
and the module harness in
`ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules/test_weave_attributes_cleanup.py`.
The root role tests keep an independent oracle: they evaluate the predicate
through `weave_attributes.removable_extensions` rather than restating the old
Jinja loop.

The module also resolves an ansible-core version divergence the old loop
inherited. `ansible.builtin.lineinfile` under ansible-core 2.18.6 reads bytes,
so a CRLF activation line does not match; 2.20.5 reads text with universal
newlines, matches it, and rewrites the whole file with LF. The cleanup module
matches both terminators and removes only the activation line, leaving every
other CRLF byte intact. The shared characterization matrix covers both
controller versions for the marked block, duplicate markerless lines, modes
`0600` and `0400`, symbolic links, check mode, a second idempotent run and a
missing file.

The Rocky 10 Molecule scenario at
`ansible/ansible_collections/df12/workstation/roles/rust_crates/molecule/rocky10/`
exercises this guard without a network-bound source build. Its stateful
`files/fake-cargo.py` fixture implements `cargo install --list`, records the
role's pinned Weave v0.7.1 `--git`, `--tag`, `--locked`, `--force`, and
`--root` arguments on both the provenance query and the install, and updates
the simulated installed-package listing. Only an install takes the exclusive
sidecar lock and creates it; `cargo install --list` is a query that creates
nothing and reads the state directly, taking a shared lock only once an install
has already created the sidecar, and because state is replaced atomically a
reader never sees a torn document. The fixture validates its JSON state and
atomically replaces the state file in its own directory. The state and command
log are separate test artefacts, so the protocol does not promise
crash-transaction semantics across both files. I/O and schema failures become
concise `SystemExit` diagnostics at the fixture's command-line boundary.

The role also verifies the installed executables after installing, probing
`weave --version` and `weave-driver --version` (weave-cli's executable is
installed as `weave`) and checking `weave check --help`. The scenario therefore
ships `files/fake-weave.py`, which reports a version from a `.version` sidecar
beside the executable; the fake Cargo installs that executable and rewrites the
sidecar when it installs a crate, so the role's post-install verification
passes. Hosts that already have Weave receive the executables in `prepare.yml`;
the absent host does not, so the role must install them. Separate hosts cover
an absent installation, the correct tagged source, and a wrong source.
Verification proves that both Weave crates are installed when absent, skipped
when already correct, and forcibly replaced when their source is wrong;
Molecule's idempotence step proves that a second convergence makes no changes.

The scenario's `prepare.yml` includes the shared
`df12.agent_configs.molecule_support` `rocky10_repo_bootstrap` tasks before any
DNF operation, so the repository rewrite lives in one place rather than being
restated per scenario.

Run the scenario as part of the aggregate Podman gate with `make test-podman`,
or focus on it by running `molecule test -s rocky10` in
`ansible/ansible_collections/df12/workstation/roles/rust_crates`. Export a
unique `MOLECULE_INSTANCE_SUFFIX` for direct runs so concurrent scenarios do
not collide on container names.

## packages Role: GitHub CLI

`ansible/ansible_collections/df12/workstation/roles/packages/tasks/github_cli.yml`
installs `gh` from GitHub's `gh-cli` RPM repository, and `tasks/main.yml`
imports it after the general package list, which no longer names `gh`. The
variables are role-prefixed (`packages_*`), declared in `defaults/main.yml`,
and described by `meta/argument_specs.yml` for both the `main` and `github_cli`
entry points. The role reads no `owner_user` or `dev_env_*` variable and names
no host, so it can move between repositories unchanged. Operators migrating
existing hosts follow the
[migration guide](migration-issue-502-github-cli-upstream.md).

Design decisions:

- **Key verification.** The key file holds two key blocks, but `rpm_key` parses
  only the first. The role therefore downloads the file with `get_url`, pinning
  its published SHA-256 (which covers both blocks), imports it with `rpm_key`
  checking the first fingerprint, imports with `rpm --import` any published key
  still missing from the RPM keyring (so a partial keyring converges), and
  asserts that both documented fingerprints appear in the RPM keyring. The
  repository's `gpgkey` is the verified local file, so a later change at the
  vendor URL cannot alter what dnf trusts. A regular expression in a `that`
  expression needs different backslash escaping from one in a template, so the
  key ids and key versions are derived once in a `set_fact`.
- **Source selection.** The `gh >= minimum` transaction runs with
  `disablerepo: epel*` and `enablerepo: gh-cli`. This avoids a persistent
  `excludepkgs=gh` in `epel.repo`, which belongs to `epel-release` and would
  silently change later `dnf` runs on the host. `enablerepo` enables `gh-cli`
  without disabling other repositories, so BaseOS stays available for
  dependencies.
- **Provenance.** `present` with a version comparison upgrades an older
  installed `gh` but leaves one that already meets the minimum, wherever it
  came from. The role therefore reads the installed package's RSA header
  signature, which names the signing key. A package not signed by a pinned
  GitHub key is replaced by one `dnf distro-sync gh` with `epel*` disabled and
  `gh-cli` enabled, which also downgrades when the other source is newer. The
  signature alone cannot see a GitHub-signed build installed from a local RPM
  or another repository, so the role also reads the recorded origin with
  `dnf repoquery --installed --queryformat '%{from_repo}' gh` (as root, from
  the dnf history database). A GitHub-signed `gh` whose origin is not `gh-cli`
  (a local file records `@commandline`) is reinstalled with `dnf reinstall gh`,
  because distro-sync does nothing for an identical build; the run fails if
  `gh-cli` lacks that exact build. The final assertion requires one package,
  the minimum version, a pinned signing key and the `gh-cli` origin.
- **Opt-out.** `packages_gh_manage_upstream: false` skips the key, repository,
  provenance and version tasks and installs `gh` from the enabled repositories.
  As for the general list, the dry run waits when `packages_crb_repository` or
  `packages_epel_release` only predicts a change.
- **Check mode.** When a dry run would still create the key or repository, the
  later install and observation tasks are skipped
  (`packages_gh_is_observable`), because they cannot see the state the real run
  will create. The post-install assertions (version, provenance and keyring)
  also wait when a dry run predicts a key import, a missing key, a package
  change or a replacement, because the read-only `rpm` queries still see the
  unchanged host; a dry run on a converged host and every real run still
  validate. The migration scenario's final `side_effect` then `check` steps
  stage such a host (key and repository in place, gh back at EPEL's build) and
  dry-run it.

Six scenarios exercise only these tasks with `tasks_from: github_cli`, so they
stay fast: `rocky10-gh-clean` (EPEL enabled, no `gh`), `rocky10-gh-migration`
(EPEL's 2.104.0 `gh` installed first, below the minimum) and
`rocky10-gh-epel-current` (the same host with the role's minimum lowered to
2.100.0, so EPEL's `gh` already satisfies the version constraint and only the
provenance check can replace it). `prepare` also plants a sentinel
`~/.config/gh/hosts.yml` that must survive and saves a checksum baseline of
EPEL's repository files. Each runs a dry run before and after convergence, an
idempotence pass, and one shared verify play asserting one package, `from_repo`
of `gh-cli`, packager `GitHub`, signature by the second documented key,
`gh --version` and `gh event listen --help` without credentials, EPEL's files
matching the baseline, and the sentinel file. After verify, `rocky10-gh-clean`
also runs a `side_effect` play that requests
`packages_gh_minimum_version: "99.0.0"`, asserts the role fails with the "EPEL
is deliberately not used as a fallback" message, and checks the installed `gh`
is byte-for-byte the package it was before. Three more cover single behaviours:
`rocky10-gh-local-origin` stages the same GitHub-signed build from a local RPM
(origin `@commandline`) and requires the shared verify to see `gh-cli`;
`rocky10-gh-partial-keyring` imports only the first published key, and its
`side_effect` removes the second key from a converged host before a repeat
converge that no dnf transaction can help; `rocky10-gh-opt-out` converges with
`packages_gh_manage_upstream: false` and checks that `gh` comes from EPEL with
no `gh-cli` repository file, key file or imported key. Run them with
`make molecule-scenario-packages-rocky10-gh-local-origin`,
`make molecule-scenario-packages-rocky10-gh-partial-keyring`,
`make molecule-scenario-packages-rocky10-gh-opt-out`,
`make molecule-scenario-packages-rocky10-gh-clean`,
`make molecule-scenario-packages-rocky10-gh-migration` and
`make molecule-scenario-packages-rocky10-gh-epel-current`. The default instance
suffix can exceed the container hostname limit for these platform names; set a
short `MOLECULE_INSTANCE_SUFFIX` if `crun` reports
`sethostname: Invalid argument`.

## go_packages Role

The `go_packages` role installs each command with a floating `@latest` target
only when its expected binary is absent from the user GOPATH. The presence
guard is intentional: after initial provisioning, a user can update a Go
command without a later playbook application resolving `@latest` again and
overwriting that installed version.

## rustup Role

The `rustup` role installs the Rust toolchain by running the official
`rustup-init` bootstrapper, gated on whether cargo is already present.

Cargo detection uses `ansible.builtin.stat` on
`{{ rustup_cargo_home }}/.cargo/bin/cargo` rather than a `command -v cargo`
lookup. Ansible runs tasks in a non-login, non-interactive shell that does not
source `~/.cargo/env`, so `cargo` is absent from `PATH` even when the toolchain
is installed; a PATH probe therefore reports cargo as missing and the role
re-installs it on every run (issue #79). A filesystem `stat` is independent of
`PATH`, so it detects an existing toolchain reliably and keeps the role
idempotent.

The installer is pinned in
`ansible/ansible_collections/df12/workstation/roles/rustup/defaults/main.yml`:

- `rustup_init_version` pins a concrete `X.Y.Z` rustup-init release.
- `rustup_init_target_map` maps `ansible_architecture` (`x86_64`, `aarch64`)
  onto the Rust target triple used to name the upstream artefact; unmapped
  architectures resolve to an empty `rustup_init_target` and fail the block's
  opening assertion.
- `rustup_init_checksums` maps each target triple to its `sha256:` digest and
  must be updated together with `rustup_init_version`. When bumping the
  version, take both the artefact and its digest from the matching
  `rustup-init.sha256` file published by the rustup project. The checksum pin
  verifies artefact integrity; proving origin or authenticity would require an
  additional mechanism such as signature verification from the rustup project.
- `rustup_cargo_home` is the base directory under which rustup places cargo. It
  defaults to `{{ ansible_env.HOME }}`; override it when the managed user's
  cargo home differs from the connection environment's `HOME`, for example under
  `become`.

The bootstrap runs only when the cargo stat result is missing, not a regular
file, or not executable. It asserts a pinned build exists for the architecture,
creates a temporary directory, downloads the binary into it as `rustup-init`
with `get_url` checksum verification, and runs `<dir>/rustup-init -y`; an
`always` section removes the directory. The download carries the
external-artefact policy's explicit request timeout (`rustup_download_timeout`)
and retries `rustup_download_retries` times, `rustup_download_delay` seconds
apart, until the registered result succeeds. The exact `rustup-init` basename
matters: `rustup-init` is a multi-call binary that selects its mode from the
file stem of `argv[0]`, and `ansible.builtin.tempfile` prefixes names with
`ansible.`, so a `state: file` tempfile would be read as the `ansible`
toolchain proxy and fail. Two verbosity-gated `debug` tasks report the
detection result and whether the install ran or was skipped, for `-v`
diagnostics.

Tests live in two places. `tests/test_rustup_role.py` performs structural YAML
assertions (stat-based detection rather than a PATH probe, the stat-gated
install block, pinned-and-checksummed download, the cleanup task, the pinned
defaults, and the verbosity-gated debug tasks). The Rocky 10 Molecule scenario
at `ansible/ansible_collections/df12/workstation/roles/rustup/molecule/rocky10/`
provides behavioural coverage: its `idempotence` step proves a re-converge
makes no changes, and `verify.yml` asserts the cargo binary exists and is
executable, that `cargo --version` reports a build, and — crucially — that
`command -v cargo` fails in a non-login shell while the `stat` path resolves,
demonstrating why detection must `stat` the binary.

Run the scenario through Podman with `make test-podman`, which runs every
role's Molecule scenario, or focus on rustup by running
`molecule test -s rocky10` in
`ansible/ansible_collections/df12/workstation/roles/rustup`. Export a unique
`MOLECULE_INSTANCE_SUFFIX` (the `make` targets generate one automatically) so
parallel runs do not collide on container names.

## Dafny Role

Check mode runs the read-only installed-version probe to report the
installation or update decision. Post-installation assertions run only during
deployment, after the .NET tool commands have applied that decision. The
installation-state report counts as a pending change in check mode when
installation or version repair is required; the converged report is unchanged.

The `dafny` role installs Dafny as a user-scoped .NET global tool, pinned to
`4.11.0` in
`ansible/ansible_collections/df12/workstation/roles/dafny/defaults/main.yml`.
The install command is `dotnet tool install --global dafny --version 4.11.0`,
invoked via `ansible.builtin.command` because no suitable `dotnet_tool` Ansible
module was available at the time of writing.

The role requires the .NET 8 SDK. The `packages` role installs the system RPM
`dotnet-sdk-8.0` via DNF in the server-scoped play, so `/usr/bin/dotnet` (the
value of `dafny_dotnet_path`) exists before the `dafny` role runs in the
owner-user play. The SDK is therefore system-scoped under `packages`; the tool
itself is user-scoped under `dafny`. In `ansible/site.yml` the `dafny` role
runs after `paths` in the owner-user play so that `~/.local/bin` is already on
the managed `PATH` when the symlink task executes.

**Idempotent detection.** The role `stat`s the shim at
`{{ dafny_executable_path }}` (`~/.dotnet/tools/dafny`). When the shim is a
regular executable, the role runs `dafny --version` and extracts the leading
dotted-version token with a `regex_search` against the pattern
`[0-9]+[.][0-9]+[.][0-9]+(?:[.][0-9]+)?`. This tolerates a `Dafny <version>`
prefix and a four-part assembly version such as `4.11.0.60312`. The update
decision compares the extracted token against the pin with an exact-or-boundary
match (`== dafny_version` or `startswith(dafny_version ~ '.')`), which avoids
the substring trap where, for example, `4.1.0` would appear inside `14.1.0`.

**Install and update flow.** Install is gated on `dafny_should_install` (the
shim being absent or not executable) and is wrapped in a `block` whose `rescue`
recovers from a `dotnet tool install` failure that reports the tool is "already
installed" by falling back to `dotnet tool update`. This handles a missing shim
over an already-registered tool without aborting the play. A separate
standalone update task repairs a wrong installed version
(`dafny_should_update`), and a following `assert` surfaces an update failure
with the captured stderr.

**PATH integration.** The role symlinks the tool shim into
`{{ dafny_managed_link_path }}` (`~/.local/bin/dafny`), which the `paths` role
has already placed on the managed user `PATH`.

**Observability.** An unconditional `ansible.builtin.debug` status task dumps
the executable path, installed and expected versions, the version-check `rc` and
`stderr`, and the `will_install` / `will_update` decisions.

**Testing.** Structural YAML tests live in `tests/test_dafny_role.py`; .NET SDK
prerequisite coverage lives in `tests/test_packages_role.py`. There are two
Rocky 10 Molecule scenarios under
`ansible/ansible_collections/df12/workstation/roles/dafny/molecule/`: `rocky10`
covers a fresh install and `rocky10-update` covers version repair — its
`prepare.yml` seeds a stale shim so converge takes the update path. Both
scenarios use a fake `dotnet` command (`files/fake-dotnet.py`) that logs each
invocation to a JSONL file via `DAFNY_FAKE_DOTNET_LOG`, so `verify.yml` can
assert the exact `dotnet tool install` or `dotnet tool update` argv without
live NuGet access. The `idempotence` step proves a re-converge makes no changes.

Run the scenarios through Podman with `make test-podman`, which runs every
role's Molecule scenarios, or focus on Dafny by running
`molecule test -s rocky10` and `molecule test -s rocky10-update` in
`ansible/ansible_collections/df12/workstation/roles/dafny`. A unique
`MOLECULE_INSTANCE_SUFFIX` (the `make` targets generate one) keeps parallel
runs from colliding on container names.

## User Role

The `user` role grants the owner user supplementary groups through
`user_supplementary_groups` in
`ansible/ansible_collections/df12/workstation/roles/user/defaults/main.yml`,
which defaults to `[mock]`. `mock` refuses to build for users outside its own
group, so without this the RPM builder is unusable for the owner user.

The `mock` group is created by the `mock` package, which the `packages` role
installs. `packages` must therefore run before `user` in `ansible/site.yml`;
both roles run in the same server-scoped play. On the `ansible.builtin.user`
task, `append: true` preserves any supplementary group the host already had,
rather than replacing the set.

## Test Utilities

### The Hypothesis profile

No property test has a per-example deadline, and none fails
`HealthCheck.too_slow`. Both read the wall clock: Hypothesis otherwise fails an
example that takes more than 200 ms, or a property whose inputs are slow to
draw, and on a loaded host that measures the load and not the code. The other
health checks, which depend only on the data drawn (`filter_too_much`,
`data_too_large` and `large_base_example`), stay on. Each pytest root registers
the `df12-ansible` profile in its `conftest.py` and loads it:

- `tests`;
- `scripts/tests`;
- the `tests/unit` directory of the `agent_configs`, `buildlimits` and
  `packaging` collections; and
- the fake-uv tests of the `uv_tools` role.

The registration is repeated rather than shared, so that a collection's tests
behave the same for somebody who has only the collection. A shared
`conftest.py` at the repository root is not usable: tests import
`tests/conftest.py` as `conftest`, and a second module of that name would take
its place. The profile names no parent, so the other settings in force, such as
those Hypothesis chooses on a CI host, are kept. It adds `too_slow` to the
health checks already suppressed, so those stay suppressed too.

Contributors do not set `deadline=None` on individual tests. A new pytest root
registers the profile in its `conftest.py`; `tests/test_hypothesis_profile.py`
runs each root of `make test` by itself and fails for one that does not. A test
that needs to bound elapsed time states that bound as its own assertion.

A test that passes its own `suppress_health_check` list replaces the profile's,
so the list names `HealthCheck.too_slow` as well as the check that the test is
there to suppress. The same test module fails for a list that leaves it out.

Shared helper modules reduce duplication across role regression tests.

### `tests/agent_tools_subagent_scripts_harness.py`

Runs the `agent_tools` role's subagent-script tasks against a temporary home:

- `make_host(root)` — builds a `ScriptsHost`, a home directory and the helper
  checkout the role reads. Its `run()` runs the tasks through ansible-runner
  and returns a `ScriptsRun` with the changes, failures and reports.
- `run_captured(script)` — runs an installed script and returns its output.
- `select_tasks(tasks, names)` — takes the named tasks in file order and raises
  `ValueError` for a name that is missing or repeated. The tests run only these
  tasks, so add a new script task's name to `TASK_NAMES`, and rename it there
  when the role's task is renamed.

### `tests/ansible_test_utils.py`

Provides two helpers used by all Ansible role test modules:

- `flatten_tasks(tasks)` — recursively flattens a list of Ansible task dicts
  by descending into `block`, `rescue`, and `always` keys. Tolerates `None`
  values for any of those keys.
- `extract_task(content, name)` — searches a raw tasks YAML string for a
  `- name: <name>` header and returns the captured task body up to the next
  task header. Raises `AssertionError` when the named task is absent.

### `tests/guildmaster_command_doubles.py`

Renders the read-only `systemctl` and `journalctl` doubles the guildmaster
tests share:

- `Answers` — the scripted answers: ordered unit states, journals keyed by
  invocation ID, per-call return codes, and an optional `is-enabled` state.
- `install(bin_dir, answers, command_log)` — writes both executables. They
  accept only `show`, `is-enabled` (when configured) and an invocation-filtered
  `--system` journal query, refuse anything else, and log every call as JSON
  lines.
- `commands(command_log)` — reads those recorded calls in order.
- `MAIN_PID` — the `@MAIN_PID@` placeholder that scripted `systemctl show`
  answers use for the unit's `MainPID` until a case knows which process it
  started or reaped.
- `stand_in_daemons()` — a context manager that owns the stand-in processes
  started inside it, and kills and reaps them on exit, including after a failed
  assertion. Tests use it through the function-scoped `guildmaster_stand_ins`
  fixture in `tests/conftest.py`.
- `spawn_daemon(argv)` — starts an idle process whose `/proc/<pid>/cmdline`
  ends with `argv` and returns its PID for use as `MainPID`. It raises
  `RuntimeError` when no `stand_in_daemons()` scope is open, so a stand-in is
  never started without an owner to reap it.
- `vacant_pid()` — returns the PID of a process that has already exited, for
  cases where `MainPID` names no live process.

### `tests/guildmaster_runner_events.py`

Reads the ordered Ansible runner events a guildmaster role run emits:

- `RunnerEvent` — the event mapping type.
- `recording_runner(events)` — a `runner_run` for `RoleHarnessConfig` that
  appends each event of the real run to `events`.
- `failure_report(events)` — one entry for each failed task, rescued ones
  included, with its message and any module crash output. An entry starts at
  the margin and indents its further lines, so a traceback stays with its task.
- `run_report(result, events)` — the role result followed by that report. Put
  it in a role test's assertion message: the result alone names no task, and a
  run can fail with no failed task, when only the result gives a reason.
- `task_events(events, kind, task)` — the events of one kind naming one task.
- `terminal_failure(events)` — the name and message of the last failed task.
- `task_messages(events, task)` — every failure message a task recorded.
- `event_result(event)` — an event's recorded task result, or an empty mapping.

### `tests/guildmaster_verify_role_fixtures.py`

Builds the real-Ansible fixture that runs the production `verify.yml`:

- `show(...)` — one `systemctl show` answer for the guildmaster unit; its
  `main_pid` defaults to the `MAIN_PID` placeholder.
- `Evidence` — the scripted command answers for one verification run.
  `daemon_argv` gives the arguments of the stand-in reported as `MainPID`
  (default `("--tokens=3",)`); `None` reports a `vacant_pid()` instead.
- `Verification` — the harness plus its observation files, with `variables`,
  `run` and `commands` to build the role variables, converge the role and read
  the recorded calls; `verification_case` assembles it.

### `tests/makefile_report.py`

Reads the Makefile for the repository's contract tests. Among them:

- `recipe_pytest_paths(makefile, target)` — returns the path arguments of each
  `pytest` command in the target's recipe, in recipe order, each resolved
  beside the Makefile. Options are skipped. A variable is expanded by `make`
  from that Makefile, and its value is taken as one argument. An argument that
  expands to nothing, such as an empty `$(PYTEST_XDIST)`, is ignored, since it
  would name the Makefile's whole directory. A target that the Makefile does
  not define raises `AssertionError`.

`tests/test_make_test_contract.py` and `tests/test_hypothesis_profile.py` use
it.

### `tests/coderabbit_cli_test_utils.py`

Provides path constants shared across `coderabbit_cli` role tests:

- `REPO_ROOT`, role-defaults and task-file paths, `MAKEFILE`, and
  `SITE_PLAYBOOK` — resolved `Path` objects for the role's key files.
- `extract_make_target(content, name)` — extracts the recipe body for a
  named Makefile target from raw text.

Task-shape inspection is not duplicated here. Role-contract and scenario tests
import `find_yaml_task`, `iter_yaml_tasks`, `load_yaml_mapping`,
`load_yaml_tasks`, `task_module`, and `task_module_str` from
`tests/test_yaml_task_utils.py` directly, and `iter_task_modules` and
`task_module_key` from `tests/yaml_task_modules.py`. Installer execution tests
use `tests/coderabbit_installer_test_utils.py`. Raw-text task inspection
(`flatten_tasks`, `extract_task`) lives in `tests/ansible_test_utils.py`.

### `tests/coderabbit_cli_role_test_utils.py`

The shared role-run harness for the `coderabbit_cli` suites. `RoleRunConfig`
carries the run's `tmp_path`, `home_dir`, `release_root`, `api_key`,
`install_dir`, and `include_idempotence_assertion`. `prepare_role_run` writes
the local release fixture and generates the playbook, `write_role_playbook`
renders it, `write_role_release_fixture` builds the fake CLI, and
`build_ansible_env` and `ansible_playbook_argv` describe its environment and
invocation. `run_ansible_playbook` executes one playbook and `run_role`
prepares and runs it in one step.

The behaviour and concurrency suites import these helpers rather than repeat
them. The harness always runs Ansible under a permissive `022` umask so the
role's own `umask` is what the tests exercise, and it fails a playbook that
runs longer than 180 seconds.

### `tests/test_coderabbit_cli_role_concurrency.py`

Covers the credential's privacy when more than one process can touch the
managed home. One test runs two role executions against separate homes and
checks each final mode. A second authenticates two simultaneous runs against
one shared home, with the fake CLI waiting for its peer before publishing and
recording the credential's mode at creation time. A permission monitor polls
the credential for the duration of the run and records any group or other
access it observes.

### `tests/coderabbit_installer_test_utils.py`

Provides the dynamic import and subprocess helpers shared by CodeRabbit
installer unit, portability, logging, property, and snapshot tests:

- `load_installer_module()` imports the checked-in installer utility from
  `ansible/ansible_collections/df12/agent_configs/plugins/module_utils/coderabbit_install.py`.
  The helper registers the module only while it executes so dataclasses
  initialize correctly, and then removes the transient module entry to keep
  tests isolated.
- `loaded_installer_sibling(module_name)` returns a helper module imported by
  the entry point, such as `coderabbit_install_http` or
  `coderabbit_install_publish`.
- `run_installer(tmp_path, release_root, env_overrides=None)` runs the
  checked-in installer as a subprocess against a local release fixture with the
  same environment contract the role uses.

### `tests/coderabbit_installer_log_redaction.py`

`redact_structured_logs(stderr, replacements=None)` normalizes timestamps and
other volatile fields before snapshot comparisons. Caller-supplied
`replacements` map literal test-specific text, such as a pytest install
directory, to stable placeholders; both the literal and its structured-log
escaped spelling are replaced, longest key first, so a nested path is not
partly replaced by its parent. The escaping helper is shared with the
installer's structured-log formatter.

### `tests/test_yaml_task_utils.py`

Loads Ansible task files as structured YAML for tests that need to inspect
`when:`, `loop:`, module arguments, or task names without relying on raw string
matches. `load_yaml_tasks(path)` converts file and YAML parser failures into
`AssertionError` with test-oriented context. `find_yaml_task(tasks, name)`
returns the named mapping entry and fails loudly when the expected task is
absent; it searches recursively into `block:`, `rescue:`, and `always:`
sub-lists so tasks nested inside conditional branches are reachable.
`task_module(task, module)` returns the named module's argument mapping from a
task and asserts the module is present, keeping argument access type-checked
and consistently diagnosed across the role-contract tests.

The public `iter_yaml_tasks(tasks)` generator traverses task mappings in
depth-first, pre-order sequence, yielding each top-level task and then nested
tasks from `block`, `rescue`, and `always` lists in that order. Entries in
those recognized nested lists must be mappings; a malformed entry raises
`AssertionError`, while values under non-list nested keys are ignored.
`_iter_task_sub_lists` and `_search_yaml_tasks` are private implementation
details.

`task_fires(task, variables)` evaluates every clause of a task's `when:` for a
supplied variable mapping, treating a single string as one clause and a YAML
boolean as a constant. It compiles each clause with `StrictUndefined` and
Ansible's own `bool` and `regex_replace` filters, so a variable the caller
forgets to supply raises instead of silently evaluating false. Use it to assert
which branch of a conditional role actually runs.

`leaf_strings(value)` flattens any parsed YAML value to the strings it contains
at any depth, in document order. It is the structural replacement for grepping
a file body: a test can assert that no defaults value contains a dynamic
`lookup(` call without a commented-out line satisfying the search. It is shared
with `tests/coderabbit_cli_molecule_contract.py`, which wraps it as
`playbook_strings(path)`.

Import the public `find_yaml_task`, `iter_yaml_tasks`, `leaf_strings`,
`load_yaml_mapping`, `load_yaml_tasks`, `play_tasks`, `task_fires`,
`task_module`, and `task_module_str` helpers from
`tests/test_yaml_task_utils.py`.

### `tests/yaml_task_modules.py`

Answers one question about a task: which module does it invoke? Ansible reads a
task mapping as a set of task keywords plus exactly one module key, so
`task_module_key(task)` recovers the module name by subtracting Ansible's task
keywords (`TASK_KEYWORDS`) from the task's keys, also accepting the `action:`
spellings. It raises `AssertionError` when a task invokes no module or more
than one. `iter_task_modules(tasks)` builds on it to yield
`(module name, task)` pairs for every module-invoking task, skipping pure
`block`/`rescue`/`always` containers.

Together they replace raw substring searches such as
`"ansible.builtin.copy" not in tasks_text`: a test can sweep every module a
role calls and assert none is forbidden, and a task that keeps its prose while
changing its wiring fails the sweep. The module is separate from
`tests/test_yaml_task_utils.py` because that module is the generic entry point
for loading and searching task files, while this one owns a single question
about a task's shape; keeping them apart holds each under the Pylint
`max-module-lines` ceiling.

### `tests/coderabbit_cli_molecule_contract.py`

Holds the coderabbit_cli Molecule scenario facts and the task sweeps shared by
the scenario suites: the scenario directory and container name, the loader for
the scenario's `converge.yml`, `prepare.yml`, and `verify.yml`, and the helpers
that reach a named task or block within them. `playbook_strings(path)` flattens
a playbook to its string leaves through `leaf_strings`, which lets a contract
assert what the scenario does *not* contain without matching raw file text.
`test_coderabbit_cli_role_molecule.py` keeps the scenario wiring and happy path
and `test_coderabbit_cli_role_molecule_edges.py` keeps the partial-state and
expected-failure contracts; both import their shared facts from here so a
scenario change is described in one place.

### `tests/molecule_rocky10_bootstrap_contract.py`

Owns the rule that a Rocky 10 scenario bootstraps its repositories before DNF.
`discover_dnf_using_scenarios(root)` returns the directories of the scenarios
that the rule covers, and `bootstrap_contract_violations(scenario)` one message
for each part of the rule that a scenario breaks. Each part has its own
function, which returns its messages; add a part as another. `prepare_file`
returns `None` for a scenario without a `prepare.yml`. The module decides what
counts as the bootstrap, and leaves recognizing DNF, reading playbooks and
judging what can be skipped to the four modules below. A scenario that names
the bootstrap in any form is examined; only the exact form passes. Contract
tests call it on this repository and on synthetic scenarios.

### `tests/molecule_dnf_tasks.py`

Recognizes the tasks that run DNF. `runs_dnf(task)` is true for a module that
resolves to DNF, and for a shell line or a command that names the program
anywhere, since many commands run what their arguments name. Only a few, such as
`rpm` and `pgrep`, are listed as taking the name as data.

### `tests/molecule_playbook_tasks.py`

Reads the tasks of a playbook or role. `play_tasks_with_guards(path)` returns
every task in the order Ansible runs them, each with the position of the
top-level task that encloses it. `plays(path)` yields each play with the
imports that lead to it. `role_tasks(role)` returns every task and handler of a
role, and `play_tasks(path)` the tasks as the file lists them. Blocks are
flattened, and imported playbooks and included task files are followed, except
where a name is a template. A file whose structure Ansible would refuse raises
`TypeError`, so that no task in it goes unseen.

### `tests/molecule_unconditional_tasks.py`

Holds the policy on what can be skipped. `unconditional_tasks(path)` returns
only the tasks that every host is sure to run, without those whose tags Ansible
or Molecule skips by default. Nothing is evaluated, so any condition counts as
one that could be false.

### `tests/molecule_playbook_order.py`

Reads from `molecule.yml` which playbooks a scenario has and when they run.
`scenario_playbooks(scenario)` returns them all, leaving out files that hold
settings, such as `collections.yml`. `playbooks_before_prepare` returns those
that come before the prepare step, and `prepare_playbook` the one used for that
step. Each follows `test_sequence` and `provisioner.playbooks` where they are
set, and Molecule's defaults otherwise.

### `tests/molecule_rocky10_bootstrap_tasks.py`

Reads the bootstrap's own task file. `load_shared_tasks()` returns its tasks,
`rewrite_task()` the one that rewrites the repository files, and
`bootstrap_replacements()` the substitutions it makes. The contract module does
not use them: it judges who includes that file, not what is in it.

### `tests/molecule_scenario_builder.py`

Writes a role named `sample`, with the playbooks a test gives it, below a
temporary directory. The bootstrap contract's own tests use it so that no case
depends on a real scenario.

### `tests/weave_driver_command.py`

Renders the merge-driver command the Weave role records through
`community.general.git_config`. That value is a Jinja template rather than a
literal, so `render_weave_driver_command(task, *, home)` renders it with the
environment the role uses: `StrictUndefined` so an unsupplied variable fails
loudly instead of rendering empty, the `quote` filter Ansible supplies, and an
explicit autoescape override because the result is a shell command rather than
HTML. Both Weave test modules import it from here so they cannot pin two
different readings of the same role variable.

### `tests/test_agent_tools_when_utils.py`

Contains `has_when_flag(task, flag)`, the shared helper for structural
agent_tools feature-flag assertions. It handles both string and list-shaped
`when:` clauses, so tests do not duplicate YAML representation checks.

### `tests/test_agent_tools_service_utils.py`

Provides the shared harness for the `agent_tools` service behaviour suites. It
applies the role to an isolated localhost `HOME` with a fake `systemctl`
earlier on `PATH` and records every invocation as JSONL. The fake rejects
user-systemd calls that omit the managed user's runtime directory or bus
address, so the suites reproduce non-interactive SSH sessions without a live
systemd user manager or a provisioned host. `AgentToolsRoleRunConfig` describes
one role run and `run_agent_tools_role` executes it; the CodeGraph retirement,
engine validation and Lody behaviour suites use both to drive the
operator-visible paths.

For the CodeGraph engine entry point, `engine_fixture` on
`AgentToolsRoleRunConfig` replaces the role's host observations with a
fixture-owned boundary:

- `agent_tools_codegraph_engine_fixture` owns the temporary paths, copies the
  role into a roles directory that is the only entry on `ANSIBLE_ROLES_PATH`,
  and seeds the unit, sudoers, `/proc/meminfo`, root cgroup and `getconf`
  fixtures. It exposes the fake manager's persisted state.
- `agent_tools_codegraph_engine_overlay` rewrites the reachable task files. It
  pins every reviewed host observation — the unit-file stats, the systemd
  hand-offs, the sudoers removal, the memory-total and root-cgroup reads, and
  the page-size probe — by action, arguments, `when`, `register` and reviewed
  extra keys. Only those observations and the sudoers path are redirected. It
  then denies by default: any action outside a small no-host-effect allowlist,
  including host-writing commands such as the `pgrep` probe, becomes a
  fail-closed guard that keeps the original task name and conditions. It
  refuses an unreviewed include target, whether prefixed or bare, any include
  target supplied through task-level `args` or the alternative `_raw_params`
  key, copied handler files, and any host-path literal left in an unguarded
  task.
- `agent_tools_codegraph_engine_pins` records that reviewed task contract. A
  change there is a boundary review, not a mechanical edit.
- `FakeSystemctlOptions.engine_model` makes the fake manager strict. Presence
  comes from the fixture unit file; configured `initial_states` (or the
  presence-derived defaults) answer reads without writing the state file, and
  only accepted lifecycle transitions persist. Lifecycle commands for an absent
  unit, commands outside the modelled set, mixed modelled/unmodelled target
  lists, unknown options and user-scope calls for the engine are recorded as
  violations and refused before any state change. Legacy user-scope Lody and
  retired-unit queries keep their fixed responses. `preserve_systemctl_state`
  lets a second converge observe the first one's transitions.

The fake manager is split so each module has one job:

- `agent_tools_fake_systemctl` is the executable dispatcher. It records the
  invocation, validates the user-manager bus for legacy user-scope calls and
  routes engine-model calls to the strict module.
- `agent_tools_fake_systemctl_engine` owns the strict engine model: argument
  parsing, side-effect-free observations, persisted transitions and violation
  recording.
- `agent_tools_fake_systemctl_common` holds the shared unit names, environment
  variable names and the `FakeEngineModel` and `FakeSystemctlState` definitions.
- `agent_tools_fake_systemctl_legacy` keeps the fixed Lody and
  retired-user-unit responses used when no engine model applies.
- `agent_tools_fake_systemctl_factory` installs the executable under the
  pytest interpreter and exposes the writer, call-log reader and state reader,
  retaining the legacy positional `state` argument alongside `options=`.
- `agent_tools_fake_lody` installs the fake Lody CLI used by authenticated
  role runs.

Without an `engine_model` the dispatcher uses the legacy fixed responses, so
launcher and retirement suites keep their existing behaviour. With one, engine
units use the strict model while Lody and retired-unit user queries still
resolve through the legacy responses; only engine user-scope calls are refused.

Engine behaviour tests must use the overlay and must not read or write the real
system-unit or sudoers paths. The overlay is a test-isolation device, not an
operating-system sandbox: it constrains what the tests ask Ansible to do, not
what the Ansible process could do. The Molecule scenario remains the proof of
the real root-owned paths and the real service manager.

### `tests/test_fake_bun_utils.py`

Provides the fake Bun fixture shared by agent_tools and Node package regression
tests. The fixture extracts the fake Bun script from the Molecule converge
playbook, writes it into a per-test temporary directory, and returns an invoker
plus the JSONL command log path. Fixture setup wraps filesystem operations and
raises `AssertionError` with fixture context on I/O failures.

The module keeps command/query boundaries explicit. `find_bun_jsonl_entry()`
only reads the JSONL log. Helpers whose names start with `run_`, such as
`run_fake_bun_and_get_jsonl_entry()`, execute the fake command before querying
the log.

### `tests/subagent_manifest.py`

Shared access to the `agent_tools` subagent manifest for snapshot tests.
Sourcing long `description` and `instructions` bodies from the manifest keeps
rendered fixtures in lockstep with the single source of truth, so a future
prompt edit surfaces as a snapshot diff rather than silently diverging from a
hard-coded copy.

- `load_subagent_entry(name)` — parses the manifest YAML, validates the
  top-level structure with `isinstance` guards, and returns the mapping whose
  `name` field matches the supplied value. Raises `TypeError` on schema
  mismatches and `LookupError` when no matching entry exists.
- `load_provider(name, provider)` — calls `load_subagent_entry`, validates
  that the entry carries a `providers` mapping with `isinstance`, and returns
  the named provider sub-mapping. Raises `TypeError` if `providers` is not a
  dict and `LookupError` if the provider key is absent.

Import both helpers from `subagent_manifest` in test modules that need
manifest-driven fixture data; do not reduplicate the lookup logic locally.

### `tests/test_agent_tools_feature_flags.py`

Exercises representative agent_tools task gates across every permutation of the
five role feature flags. It parses task YAML with `test_yaml_task_utils`,
evaluates only feature-flag clauses, and treats unrelated runtime prerequisites
as satisfied. This complements structural `when:` tests and the Molecule
scenario, which exercises one fixture-backed runtime state.

Import from these modules rather than copying task-extraction, `when:`, fake
Bun, or feature-flag evaluation logic into new test files.

### `tests/codegraph_fixture_catalogue_recorder.py`

Replaces the catalogue-transition fixture's managed clients, owner commands,
watch wait, permission checks and namespace probe with recorders. Its public
helpers are `load`, `install`, `prepare`, `expected_order`, `events_file`,
`json_line` and `fake_clock`, plus the `Storage` and `Recorder` classes. Only
`tests/test_codegraph_fixture_catalogue.py` may use it. The per-file Ruff
ignores in `pyproject.toml` cover `DOC501`, `DOC502`, `PT018` and `S101`
because the recorder reports malformed collaborator calls with assertions and
raises scripted failures that Pydoclint cannot tie back to the test. The
transition tests it supports live in
`tests/test_codegraph_fixture_catalogue.py`; the sibling loader tests live in
`tests/test_codegraph_fixture_engine_loading.py`.

### Collection module test harnesses

The collection unit-test harnesses live under their owning collections' test
trees. They are test-only contracts, not runtime APIs. Import them with their
collection-qualified test paths, and import result exceptions from the same
collection as the autouse `conftest.py` patch that raises them.

For example, the module harness imports live under
`ansible_collections.df12.agent_configs.tests.unit.plugins.modules` and
`ansible_collections.df12.packaging.tests.unit.plugins.modules`.

For `agent_configs` module tests,
`tests/unit/plugins/modules/module_test_utils.py` provides
`AnsibleExitJsonError` and `AnsibleFailJsonError`; each carries the module
result mapping in `exception.args[0]`. These renamed exception classes replace
the former `AnsibleExitJson` and `AnsibleFailJson` names. `set_module_args()`
and `run_module()` set Ansible's test input and execute `main()` in process.
`run_module_to_its_output()` does the same through Ansible's real `exit_json`
and `fail_json` and returns the JSON they print. Use it when a test is about
what Ansible does with a result: it redacts `no_log` values and rebuilds every
container. `assert_equal()` checks `==`, while `assert_is()` checks object
identity; both include the supplied context in assertion failures.
`assert_module_fails()` checks a failure message, and
`assert_idempotent_then_absent()` checks a present-state rerun followed by
removal. Its `FakeModule` is for direct helper tests that do not need a real
`AnsibleModule`.

`tests/unit/plugins/modules/bun_test_support.py` owns the frozen, slotted
`BunPathResolverCase` record used to group Bun path-resolver inputs and
expected suffixes. Keep that Bun-specific case type out of the generic
module-test harness.

The skill layout suites split by obligation. `test_skill_layout_info.py` pins
request/result correspondence on the shared mixed tree,
`test_skill_layout_info_safety.py` covers no-follow classification, anchored
marker probing and the unchanged filesystem,
`test_skill_layout_info_validation.py` covers the indexed malformed-request
messages, `test_skill_layout_info_read_guard.py` holds the negative controls
for the content-read guard, and `test_skill_layout_info_properties.py` holds
the Hypothesis properties over generated request vectors and layout trees.
`skill_layout_test_support.py` builds the shared tree, request vectors and
immutability snapshot, and `skill_layout_read_guard.py` installs the guard that
makes a marker read fail loudly. Both support modules are test-only contracts;
do not import them from production code.

For `agent_configs` module-utility tests,
`tests/unit/plugins/module_utils/test_support.py` provides `ModuleFailureError`,
`FakeModule`, `RecordingModule`, `assert_equal()`, and `assert_is()`.
`RecordingModule` captures log calls and failure payloads; the `fake_module` and
`settings_path` fixtures come from that directory's `conftest.py`.

For `df12.packaging` module tests,
`tests/unit/plugins/modules/module_test_utils.py` provides the same named
result exceptions, `AnsibleExitJsonError` and `AnsibleFailJsonError`,
`set_module_args()`, `run_module()`, and the contextual equality and identity
assertions. `MissingBinaryModule` models an unavailable executable for helper
tests. Keep these exception imports in the packaging collection because its own
`conftest.py` patches `AnsibleModule` with them.

`tests/unit/plugins/modules/cargo_test_support.py` shares frozen check-mode
command expectations and `assert_check_mode_command()` between Cargo module
entry-point suites. Import these helpers from their owning collection's test
tree; do not expose any of these test fixtures or helpers through production
modules.

## CodeRabbit CLI module utilities

The CodeRabbit installer is split across small Python helper modules under
`ansible/ansible_collections/df12/agent_configs/plugins/module_utils/`. The
Ansible module supplies the typed boundary and these helpers remain
dependency-light because they run on the managed host before the CLI is
available.

### Entrypoint orchestration

`coderabbit_install.py` resolves the install directory, detects the host
platform, downloads the selected release archive, extracts it, and publishes
the binary and `cr` alias. Public helpers such as `expand_home_dir()`,
`detect_platform()`, and `install_cli()` stay importable so unit tests can
exercise the orchestration without launching Ansible.

### Archive extraction

`coderabbit_install_archive.py` owns ZIP extraction. Its public
`extract_archive()` helper rejects archive members that would escape the
temporary extraction directory, restores executable mode bits, and returns the
extracted `coderabbit` binary path.

### Download adapter

`coderabbit_install_http.py` owns release metadata and artefact downloads. It
accepts the module's typed retry and timeout values, supports local `file://`
fixtures for tests, fetches metadata with `download_text()`, and fetches
artefacts with `download_file()`. An explicit module `version` skips the
`latest/VERSION` lookup path. Transient `OSError` and `httpx.HTTPError`
failures use capped retry backoff; typed `InstallerError` failures are treated
as non-retriable.

### Platform checks

`coderabbit_install_platform.py` owns host compatibility checks. It maps Python
platform names to CodeRabbit release artefact names in `detect_platform()`,
verifies required post-install tools in `check_required_tools()`, and defines
`InstallerError` for operator-facing failures.

### Publishing and verification

`coderabbit_install_publish.py` owns only binary publication.
`publish_binary()` stages PID-scoped paths, removes stale files or directories
for this process, rejects target-directory collisions, and publishes the binary
and alias with replacement operations.

`coderabbit_install_exec.py` is the installer's only process boundary.
`CommandResult`, `run_command()` and `COMMAND_TIMEOUT_SECONDS` live there;
`run_command()` is the sole caller of `subprocess.run()`, and it converts a
timeout or launch failure into a typed result rather than an exception.

`coderabbit_install_staging.py` owns the executable staging copy and its
cleanup. `stage_verified_binary()` copies the extracted binary to a unique path
inside the install directory; `cleanup_staging()` removes it and returns a
warning string instead of printing.

`coderabbit_install_verify.py` owns the verification flow. `VerificationError`
and `DIAGNOSTIC_LIMIT` describe bounded failures, and `verify_installation()`
accepts injectable runner and staging seams, runs `coderabbit -V`, and either
returns a cleanup warning or raises the typed error. It performs no logging or
console output. `install_failure_fields()` in `coderabbit_install_failure.py`
maps installer errors to structured module results and reports `rc` only for a
real process status. The installer orchestration boundary
(`_download_extract_verify_publish()` and `_verify_and_report()`) emits the
`verify` lifecycle events, prints the operator messages, and reports cleanup
warnings.

Verification runs before publication:

1. Stage an executable copy inside the install directory, so archive mode bits
   and a `noexec` temporary filesystem cannot cause a false failure.
2. Run `coderabbit -V` through the command adapter and record the outcome at
   the orchestration boundary.
3. Remove the staging copy; a cleanup failure is a warning, not a replacement
   for the verification error.
4. Publish the binary and alias only when verification succeeds.

A staging copy or chmod failure keeps its cleanup warning in the raised error,
and `install_cli()` preserves that detail, so the standalone installer and the
Ansible failure payload both show the staging cause and any cleanup warning.

`CommandResult` records `124` with `timed_out=True` for a timeout and `1` with
`started=False` for a launch failure; a signal-terminated command has a
negative status. `verify_installation()` reports `rc=None` for those shapes, so
the role renders `rc=unavailable` rather than inventing an exit code.

### Structured logging

Three modules share this concern, split by audience and by who owns the
contract. `coderabbit_install_events.py` declares the bounded event types and
their vocabularies, `coderabbit_install_console.py` writes the operator-facing
status lines, and `coderabbit_install_logging.py` is the emission boundary
between them: it measures durations, resolves default metrics, and writes the
structured event stream. `start_lifecycle(span_name)` records the monotonic
start time and emits the `start` boundary, so callers do not repeat that pair;
its optional `now` parameter is the clock seam used by deterministic tests. The
event types are re-exported from `coderabbit_install_logging.py` so existing
importers keep working. `LogEvent` is a frozen dataclass with `timestamp`,
`stage`, `level`, `duration_ms`, `retry_count`, and `message` fields. Optional
timing context is accepted by `log_event()` as a separate `LogMetrics` value,
which groups `duration_ms` and `retry_count` so the public logging helper keeps
the repository's four-parameter function boundary while still writing the
public stderr format:

```text
2026-05-26T12:00:00Z stage=install level=info duration_ms=17 retry_count=0 message="completed"
```

Messages escape backslashes, double quotes, and line breaks through
`escape_log_message()` before rendering so a single event always stays on one
stderr line; the same helper lets snapshot redaction match the escaped spelling
of a temporary path. Snapshot tests in
`tests/test_coderabbit_cli_installer_logging.py` and
`tests/test_coderabbit_cli_installer.py` use
`tests/coderabbit_installer_log_redaction.py` to redact timestamps, durations,
retry counts, and test-specific paths while keeping stage, level, and message
text reviewable.

Telemetry is a separate explicit stderr boundary. `TelemetryEvent` records only
`stage`, `outcome`, `duration_ms`, and `retry_count`, and `emit_telemetry()`
validates `stage` and `outcome` against bounded vocabularies before printing a
line such as:

```text
telemetry=installer stage=download outcome=success duration_ms=17 retry_count=1
```

Emit telemetry at operation boundaries for download, publish, verify, and the
overall install flow. Use `outcome=start` when an operation begins, then
`success`, `failure`, `warning`, or `retry` as appropriate. Do not add paths,
URLs, usernames, hostnames, tokens, install directories, command output, or
free-form exception text to telemetry fields.

Tracing follows the same bounded vocabulary and stays dependency-free for the
installer. `SpanEvent` records only `span`, `lifecycle`, `outcome`,
`duration_ms`, and `retry_count`, where `span` uses the same values as telemetry
`stage` and `lifecycle` is `start` or `finish`:

```text
trace=installer span=download lifecycle=finish outcome=success duration_ms=17 retry_count=1
```

Emit spans for download, extract, publish, verify, and the overall install
flow. A span start uses `lifecycle=start` and `outcome=start`; a span finish
uses `lifecycle=finish` and the bounded operation outcome. The download finish
span carries the retry count consumed by the retry loop. Other spans keep
`retry_count=0` unless they grow their own bounded retry loop later. Span
attributes must remain low-cardinality and redacted: no paths, raw URLs,
usernames, hostnames, install directories, command output, tokens, or free-form
exception text belong in trace fields.

GitHub issue `#23` tracks any future exporter or backend integration. Do not
add another runtime dependency for installer spans unless that issue records
the chosen backend and preserves this bounded stderr contract.

Keep future tracing or metrics backends derived from these bounded telemetry
and span vocabularies. Do not introduce a second naming scheme for installer
operations or outcomes.

### Timing and retries

`timestamp_utc()` uses Python's UTC clock for the public timestamp format, and
`elapsed_ms()` uses monotonic timestamps captured around each operation. The
module validates retry and timeout arguments before building `InstallConfig`.
`download_file()` owns the retry loop and uses `httpx.Client` with redirects
enabled, a 15 second connect timeout, and the configured total timeout.

### Paths and publication

`expand_home_dir()` resolves `~`, `~/...`, `~user`, and `~user/...` with
`pathlib` and `pwd`. The module raises `ValueError` when a named user cannot be
resolved rather than falling back to a literal `~user` path.

`publish_binary()` copies the extracted binary into `.coderabbit.<pid>`, sets
mode `0755`, publishes it with `os.replace`, stages the `cr` alias at
`.cr.<pid>`, and then publishes that alias with another `os.replace`. Failure
paths remove only this process's PID-scoped staging paths so concurrent
installer runs cannot delete each other's work.

### Commands

`CommandResult` is the typed command boundary for any external process the
installer must invoke. The current installer uses it to verify `coderabbit -V`;
archive extraction uses Python's `zipfile` instead of an external `unzip`
process.

## codex_cli_mcp Module

`df12.agent_configs.codex_cli_mcp` manages `mcp_servers` entries in
`~/.codex/config.toml` (user scope) or `.codex/config.toml` (project scope).
`path` overrides both `scope` and `project_dir` when callers need to manage a
specific `config.toml` file.

Key parameters:

- `name` (required): MCP server name used as the table key.
- `state`: `present` or `absent`.
- `scope`: `user` (default) or `project`.
- `project_dir`: required when `scope=project` and `path` is not set.
- `path`: exact file path to manage.
- `transport`: `stdio` or `http`.
- `command`/`args`/`env`/`env_vars`/`cwd`: stdio server settings.
- `url`/`bearer_token_env_var`/`http_headers`/`env_http_headers`: HTTP server
  settings.
- `startup_timeout_sec`/`tool_timeout_sec`/`enabled`/`required`/
  `enabled_tools`/`disabled_tools`: optional Codex-specific server controls.

The module returns the effective `server` definition and only writes when the
named entry changes, so reruns are idempotent. `bearer_token_env_var` is marked
`no_log`, but the returned `server` still reflects the effective values, so use
task-level `no_log: true` when `env` or headers carry secrets.

## claude_code_mcp Module

`df12.agent_configs.claude_code_mcp` manages `mcpServers` entries in
`~/.claude.json` for user scope or `.mcp.json` for project scope. Claude Code
user scope stores the top-level `mcpServers` object in `~/.claude.json`. `path`
overrides both `scope` and `project_dir` when callers need to manage a specific
file.

Key parameters:

- `name` (required): MCP server name used as the key under `mcpServers`.
- `state`: `present` or `absent`.
- `scope`: `user` (default) or `project`.
- `project_dir`: required when `scope=project` and `path` is not set.
- `path`: exact file path to manage.
- `transport`: `stdio`, `http`, or `sse`.
- `command`/`args`/`env`: stdio server settings.
- `url`/`headers`/`headers_helper`: HTTP or SSE server settings.
- `extra`: additional raw keys.

The module returns the effective `server` definition and only changes the file
when the named entry differs, so reruns are idempotent. It does not redact
arbitrary `server` content, so use task-level `no_log: true` when `env` or
`headers` contain secrets.

## cursor_cli_mcp Module

`df12.agent_configs.cursor_cli_mcp` manages `mcpServers` entries in
`~/.cursor/mcp.json` (user scope) or `.cursor/mcp.json` (project scope). Cursor
CLI discovers the same MCP configuration as the editor, so the same file serves
both surfaces.

Key parameters:

- `name` (required): MCP server name used as the dict key.
- `state`: `present` or `absent`.
- `scope`: `user` (default) or `project`.
- `transport`: `stdio`, `http`, or `sse`.
- `command`/`url`: executable path for stdio servers or URL for http/sse.

The `env` and `headers` keys are redacted in the returned `server` result to
prevent secrets from appearing in Ansible task output. The values written to
`mcp.json` are unaffected.

## cursor_cli_skill Module

`df12.agent_configs.cursor_cli_skill` manages skill directories under
`~/.cursor/skills/<slug>` (user scope) or `.cursor/skills/<slug>` (project
scope). Each directory contains a `SKILL.md` file with YAML front matter and
optional extra files.

Key parameters:

- `name` (required): Skill display name.
- `slug`: Directory name, derived from `name` when omitted.
- `description`: Skill description written to front matter.
- `body`: Markdown body for `SKILL.md`.
- `scope`: `user` (default) or `project`.

## Advisory locking for collection configuration

Lock-aware collection JSON and TOML read-modify-write paths use
`module_file_lock()` at the Ansible module boundary. It derives check mode from
the module and reports `FileLockError` through `fail_with_io_error`. The shared
`config_lock.py` implementation holds an exclusive `fcntl.flock()` advisory
lock on a sibling `.lock` file across the transaction. `config_io.py` and the
`agent_config_common.py` facade retain the `file_lock()` API. Lock acquisition
waits indefinitely for a cooperative lock holder on the same host, including
across atomic replacement writes. In check mode, `file_lock()` opens an
existing sibling lock read-only and otherwise proceeds without creating a
directory or lock file. Advisory locking does not protect NFS or
non-cooperative writers, and the lock is keyed on the requested path, so a
symlink and its target do not share a lock (issue #385).

Each transaction is one `configuration-lock` span with a correlation id shared
by all of its events. A bounded `file_lock` start event opens the span; a
`wait-started` event marks the moment a contended acquisition begins blocking,
so a wait is visible before it ends; a `span` event records the outcome with
`duration_ms`, plus `wait_ms` and `total_ms` when a `LockReport` exists; and a
finish event closes the span with the same `outcome` and a one-unit increment
of the matching `lock_<outcome>` counter. An open or acquire failure that
happens before the report is created has no durations and reports `duration_ms`
as zero. Outcomes are `acquired`, `contended`, `unlocked`, `open-failed`,
`acquire-failed`, `release-failed`, or `aborted`, so the counter label set is
closed; the path and error text stay in the structured `file_lock_failed` log
so the event fields remain bounded. The module log is the telemetry sink: a
module is a short-lived process with no metrics endpoint, so a log-based
aggregator derives the counters and latency from these events rather than the
collection owning an exporter. An `exit_json` or `fail_json` call ends the
transaction normally and records the lock outcome, so `aborted` is reserved for
an exception escaping the transaction. `file_lock()` yields a `LockReport` with
the same values for callers outside the module boundary, and accepts an
`on_wait` observer that fires once when an acquisition starts blocking; the
module boundary uses it to emit the `wait-started` event.

`module_file_lock()` keeps entering the lock and translating its failures, and
`LockTelemetry` owns the event schema above. The wrapper's clock,
correlation-id source and observer arrive together in a `LockRuntime` whose
defaults are the production implementations, so the wrapper stays a three
parameter function and a test can replace any injection point by passing one
`LockRuntime`. A recording observer substituted this way receives the
transaction's `started()`, `wait_started()` and `closed()` callbacks without a
test having to patch the module's log.

`json_file` and `toml_file` run one shared sequence through
`structured_transaction.publish_locked()`. That helper asks
`absent_state_skips_transaction()` whether the run has anything to change and
ends the module unchanged when it does not; otherwise it holds
`module_file_lock()` while a caller-supplied plan reads the document, decides
the change and publishes it. Each module supplies only its plan, so the
absent-state decision, the lock and the order of publication cannot drift
between the two formats.

Outside check mode, a present-state operation creates the parent directory and
a persistent sibling `.lock` file before it knows whether the configuration
will change. An absent-state operation whose parent directory is missing cannot
have a file to change, so it reports no change before reading or writing.
`parent_missing_for_absent()` makes that decision at each entry point through
`absent_state_skips_transaction()`, which reports an undecidable parent through
the module boundary. The predicate reads the filesystem because it has to, so
it is named for the read rather than for a test over known data, and it
propagates `OSError` rather than answering "no parent" when the check itself
fails. The decision stats the parent rather than asking `Path.exists()`, which
reports a symbolic-link loop as a missing path; only `FileNotFoundError` and
`NotADirectoryError` prove absence. A directory that denies access, a
symbolic-link loop in the parent path, or a path component too long for the
kernel therefore fails the module with the path and the underlying error
instead of being reported as an absent configuration: the operator sees the
real fault rather than a silent `changed=false`. Deciding before the lock is
taken closes the window in which a cooperative writer could create the parent
between the check and the read, leaving the absent-state transaction to write
without the lock. Transactions that can still publish paired files or explicit
global hook options create the parent and lock because they may write despite
the absent state. When the parent exists, absent-state operations still take
the lock because the configuration may contain data to remove. A lock file can
appear as an untracked file in a project worktree. Normal operation needs write
access to an existing lock file, or permission to create it in its parent
directory; otherwise the module reports `FileLockError`, even for a no-op
configuration. The module's changed result describes the configuration, not
lock-file creation.

A structured-file publication builds its result while it holds the lock but
reports it only after the lock context exits. `exit_json()` raises
`SystemExit`, which the lock treats as a transaction ending normally, so a
release or close failure inside the lock would otherwise be suppressed and a
run could report success under a lock it never released. A contended
acquisition whose wait observer raises closes the lock descriptor before
propagating, and the reported lock outcome then names the failing stage.

For a named JSON entry whose result reports a state transition, use
`manage_named_json_entry_with_prior()`: its prior-existence fact comes from the
document read under the lock. A read taken before the lock can be overtaken by
a cooperative writer, which would make the reported transition disagree with
the change actually published. `deepseek_tui_mcp` uses this form.

Module authors should use `module_file_lock(module, path)` inside Ansible
modules; use `file_lock()` directly only outside an `AnsibleModule` boundary. A
transaction that spans more than one file takes the lock once and writes its
TOML half through `manage_named_toml_entry_locked`, as the Codex subagent
registry does when it pairs a per-subagent document with its `[agents.<slug>]`
entry. The separate public entry point names the caller-held case in the API
rather than in a convention. Calling the locking wrapper again instead would
block, because each acquisition opens a new descriptor and `flock` locks belong
to the open file description, so a second exclusive lock on the same file
cannot succeed within the process. `config_lock.py` is scoped to this shared
sibling-lock contract; it is not a replacement for registry-specific locking
policies such as bounded retries. Lock-aware paths include the `cursor_cli_mcp`,
`factory_droid_mcp`, `deepseek_tui_mcp`, `claude_code_mcp`, `codex_cli_mcp`,
and `codex_cli_subagent` registries; `factory_droid_model`, `json_file`,
`codex_cli_hook`, `goose_custom_provider`, `toml_file`, and `deepseek_tui_hook`
also use the shared lock for their configuration updates. Other hook modules
can use the shared helpers as well.

`df12.agent_configs.mcp_cli_registry` is the intentional exception. It owns a
caller-supplied private lock path and uses bounded retry acquisition so its
registry transaction can report a `lock-timeout` diagnostic.

## DeepSeek-TUI Modules

DeepSeek-TUI support is based on upstream release `v0.8.24` of
`Hmbown/DeepSeek-TUI`, pinned at commit `cd27e6c`. The reference release
documents `~/.deepseek/config.toml`, `~/.deepseek/mcp.json`,
`~/.deepseek/skills`, workspace `.deepseek/config.toml`, workspace
`.deepseek/mcp.json`, and preferred workspace `.agents/skills` discovery.

The collection mirrors only the DeepSeek-TUI capabilities that have a real
declarative file surface in that release:

- `df12.agent_configs.deepseek_tui_mcp` manages named MCP servers in the
  native `servers` object inside `~/.deepseek/mcp.json` or
  `.deepseek/mcp.json`. It supports stdio commands, HTTP URLs, per-server
  timeouts, required servers, enablement flags, and tool allow/deny lists.
- `df12.agent_configs.deepseek_tui_hook` manages lifecycle hooks in
  `~/.deepseek/config.toml` or `.deepseek/config.toml` under `[[hooks.hooks]]`.
  It also preserves optional global hook settings such as `[hooks].enabled` and
  `[hooks].default_timeout_secs`.
- `df12.agent_configs.deepseek_tui_skill` manages skill directories under
  `~/.deepseek/skills/<slug>` for user scope and `.agents/skills/<slug>` for
  project scope. The project path matches the release's preferred workspace
  discovery order.

DeepSeek-TUI has built-in slash commands such as `/mcp`, `/hooks` and
`/config`, but release `v0.8.24` does not expose a static command-file
directory equivalent to Claude Code commands. It also has first-class runtime
sub-agent orchestration through tools such as `agent_spawn`, but does not
expose a Codex-style declarative subagent registry file. Do not add command or
subagent modules unless a future pinned release adds a stable file format for
those surfaces.

The reusable `df12.agent_configs.deepseek_tui` role composes those modules with
the existing `bun_global` installer. It installs `deepseek-tui` without a
version constraint, trusts the package post-install script, links the
`deepseek` and `deepseek-tui` command shims into `~/.local/bin`, writes TOML
defaults, and loops over MCP servers, hooks, and skills supplied by role
variables. The role manages target-side Python dependencies by installing
`python3-pip` and `python3-packaging` through the package manager, then
installing `tomlkit` through `pip`; disable that with
`deepseek_tui_manage_python_dependencies: false` only when the managed host
already provides `tomlkit` to Ansible's Python interpreter. The role does not
pass `pip` extra arguments by default; set `deepseek_tui_python_pip_extra_args`
only on platforms that require an explicit compatibility flag such as
`--break-system-packages`.

Role validation lives in
`ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/molecule/rocky10`.
The scenario uses Podman and a fake Bun executable so it can prove install,
trust, command linking, config rendering, MCP rendering, skill files and
idempotence without downloading the real package.

The DeepSeek-TUI modules keep domain construction separate from Ansible command
boundaries. Builders such as `build_server_definition()` and
`build_hook_definition()` accept plain domain parameters and raise no Ansible
failures. The `main()` entrypoints translate validation exceptions into
`fail_json()` calls, add contextual fields such as path, scope, name and state,
and emit `log_operation()` records for the state transition. Ansible ordering,
such as `serial: 1`, can sequence hosts within a play. NFS-backed files,
independent playbook runs, and non-cooperative writers need separate
coordination where the advisory lock does not apply.

## goose Modules

goose is Block's open-source on-machine AI agent. It stores configuration in a
distinct set of native files: Model Context Protocol servers as entries under
the `extensions` mapping in `~/.config/goose/config.yaml`; a plain-text system
prompt in `~/.config/goose/.goosehints`; Open-Plugins hook bundles under
`~/.agents/plugins/<slug>/`; sub-agent recipes under
`~/.config/goose/recipes/<slug>.yaml`; and skill bundles under
`~/.agents/skills/<slug>/`. The collection ships one module per surface:

- `df12.agent_configs.goose_extension` manages a named extension under the
  `extensions` mapping in `config.yaml`. It writes the native shape for `stdio`
  extensions (`type`, `cmd`, `args`, `envs`, `env_keys`), `streamable_http`
  extensions (`type`, `uri`, `envs`, `env_keys`, and string-to-string
  `headers`) and `builtin` extensions. A non-empty `uri` is required when a
  `streamable_http` extension is present, but not when it is removed. Returned
  extension data redacts HTTP header values. The module also supports `enabled`,
  `bundled`, `description`, `timeout`, `available_tools`, and an `extra`
  escape hatch. Because it performs a read-modify-write on the shared
  `config.yaml`, serialize concurrent writes with `throttle: 1` or `serial: 1`.
- `df12.agent_configs.goose_hints` manages an Ansible-managed block in
  `.goosehints`, delimited by `<!-- BEGIN ANSIBLE MANAGED BLOCK: <marker> -->`
  and the matching `END` marker. It upserts the block on `state: present` and
  removes it on `state: absent`, preserving surrounding content.
- `df12.agent_configs.goose_plugin` manages an Open-Plugins plugin directory
  under `~/.agents/plugins/<slug>/`, rendering `plugin.json` and
  `hooks/hooks.json`. Each hook maps a lifecycle `event` (such as `SessionEnd`)
  to a `command`, with optional `matcher`, `timeout`, and `type`.
- `df12.agent_configs.goose_recipe` manages a recipe document at
  `~/.config/goose/recipes/<slug>.yaml`. The document always carries `id`
  (defaulting to the slug), `version`, `title` (defaulting to `name`),
  `description`, and `instructions`, plus optional `activities`, `extensions`,
  `parameters`, `prompt`, `settings`, and `extra`.
- `df12.agent_configs.goose_skill` manages a skill bundle under
  `~/.agents/skills/<slug>/`, writing `SKILL.md` from frontmatter plus a
  Markdown body and any `extra_files`.
- `df12.agent_configs.goose_custom_provider` manages a single language-model
  provider document at `~/.config/goose/custom_providers/<name>.json`. It owns
  the whole file (one provider per file) and carries `name`, `engine`
  (`anthropic` | `openai` | `ollama`), optional `display_name`, `description`,
  `api_key_env`, `base_url`, a `models` list of `{name, context_limit}` entries,
  `headers`, `supports_streaming`, `requires_auth`, and `extra`. It holds no
  secret material; the provider references `api_key_env`, which goose resolves
  from the keyring or `secrets.yaml`. It reuses the shared `load_json_file`,
  `write_json_if_changed`, `remove_path`, and `resolve_scoped_config_path`
  helpers and supports check mode.
- `df12.agent_configs.goose_secret` upserts a flat `key -> value` entry into
  `~/.config/goose/secrets.yaml`, the store goose reads on headless hosts that
  lack a keyring. The secret value is redacted in the result, and tasks that
  manage it run with the Ansible task flag `no_log: true`. Because it performs
  a read-modify-write on the shared file, looped callers run with `throttle: 1`
  and `no_log: true`.

The `goose_extension` module reuses the shared `manage_named_yaml_entry` helper
in `agent_config_common` for its named-entry read-modify-write semantics,
rather than carrying a goose-local implementation. See ADR-006 for the
rationale behind that consolidation and the broader goose integration approach.

The reusable `df12.agent_configs.goose` role composes those modules. It
installs the goose CLI into `~/.local/bin`, ensures the configuration and
plugin directories exist, and loops over `goose_extensions`, `goose_plugins`,
`goose_recipes`, `goose_skills`, `goose_custom_providers`, and `goose_secrets`
supplied by role variables. The hints block is written from
`goose_hints_content` when `goose_manage_hints` is true. The `goose_secrets`
loop runs with `throttle: 1` because each entry rewrites the shared
`secrets.yaml`.

The `agent_tools` role wires goose into the broader policy. It registers the
shared `context_pack`, CodeGraph, DeepWiki, and Firecrawl MCP servers as goose
extensions (the Firecrawl task runs with `no_log: true` to keep the vaulted key
out of the log), installs the post-turn quality gate as a `goose_plugin` on
`SessionEnd`, and renders one recipe per sub-agent whose neutral manifest entry
enables the `goose` provider. goose also joins the `agent_tools_agents`
catalogue so the shared skill packs are copied into its native
`~/.agents/skills` directory. That directory is distinct from Claude Code's
`~/.claude/skills`: the two are managed independently and do not double-load,
so a skill present in both is installed once per agent without precedence
conflicts.

The `agent_tools` role also deploys goose language-model providers from the
`agent_tools_goose_model_providers` catalogue, gated by
`agent_tools_goose_models_enabled`. The per-provider secret and
provider-document tasks live in
`ansible/ansible_collections/df12/workstation/roles/agent_tools/tasks/goose_model_providers.yml`,
which `main.yml` includes; the guard regression tests load that file through
`RoleHarness` with `tasks_from` so they exercise the real tasks without
replaying the rest of the role. For each catalogue entry it upserts the
provider's API key into `secrets.yaml` through `goose_secret` (with
`no_log: true` and `throttle: 1`), then writes the provider JSON through
`goose_custom_provider`. Both loops are gated on
`agent_tools_run_runtime_config` and on the provider's own
`agent_tools_goose_provider_keys[item.provider]` entry. A provider is deployed
only when its token is defined, so a host can supply one provider's token
without the others: entries without a token are skipped, and their secret and
provider-document writes do not run. Skipping a provider leaves any existing
secret or provider document untouched. The role never names a vault variable:
`ansible/group_vars/all/agent_tools.yml` maps the site's per-provider token
mapping under a `goose` key, keyed by harness (`goose`) + host (the encrypted
host_vars file) + provider, onto the `no_log` argument
`agent_tools_goose_provider_keys`; the site keeps the encrypted per-host files
that hold the values. Custom-provider JSON cannot carry per-model display
names, so models appear under their slug only. See ADR-007 for the rationale,
the vault keying, and that display-name limitation.

Role validation lives in
`ansible/ansible_collections/df12/agent_configs/roles/goose/molecule/rocky10`.
The scenario uses Podman and installs a trivial fake `goose` binary at
`~/.local/bin/goose` so the installation task's `creates` guard short-circuits
the real network installer. `verify.yml` proves the rendered artefacts —
`config.yaml` extensions, the `.goosehints` managed block, the plugin
`hooks.json` mapping, the wyvern and scribe recipe YAML files, the
`~/.agents/skills` skill directory, the DeepSeek and OpenRouter
`custom_providers/*.json` documents (including the 1M-window
`deepseek-v4-pro[1m]` entry), and the `secrets.yaml` provider keys — plus
idempotence.

The goose modules keep domain construction separate from Ansible command
boundaries. Builders such as `build_recipe_document()`,
`build_plugin_manifest()`, and `build_hooks_document()` accept plain domain
parameters and raise no Ansible failures; the `main()` entrypoints translate
validation exceptions into `fail_json()` calls and emit `log_operation()`
records for the state transition.

## CheckModeToml Adapter

`CheckModeToml` is a class in `toml_file.py` that provides a `tomlkit`
-compatible API backed by the standard-library `tomllib`. It is returned by
`import_tomlkit()` when `tomlkit` is not installed and `check_mode=True`.

This allows `toml_file` to report would-change outcomes during dry runs on
hosts where `python3-tomlkit` has not yet been installed. Because `tomllib` is
read-only, `CheckModeToml.parse()` works for reads but writes are not performed
in check mode anyway.

## strip_legacy_sccache_env_block() Helper

`strip_legacy_sccache_env_block(content)` is a helper in
`agent_config_common.py` that removes the obsolete
`# BEGIN ANSIBLE MANAGED BLOCK - sccache env` TOML block written by earlier
versions of this repository. That block duplicated the top-level `[env]` table
and caused TOML parse errors.

Signature: `strip_legacy_sccache_env_block(content: str) -> tuple[str, bool]`

Returns `(cleaned_content, was_changed)`. It is called automatically by
`load_toml_file()` and by `toml_file`'s `load_document()` before parsing, so
callers do not need to invoke it directly.

## Tool Package Modules

The `df12.packaging` collection provides thin wrappers around three package
manager CLIs. Each module follows the same narrow contract:
`state: present|absent`, an optional exact `version`, check mode, and modest
return data (`name`, `state`, `previous_version`, `installed_version`, `cmd`).

### uv_tool

`df12.packaging.uv_tool` installs and removes Python tools managed by `uv`.

Key parameters:

- `name` (required): Tool name as reported by `uv tool list`.
- `version`: Exact version to install.
- `spec`: Full install specifier; overrides the `name==version` default.
- `with_packages`: Additional packages to include via `--with`.
- `with_executables_from`: list of package specs whose executables are linked
  into the tool environment via `--with-executables-from`. Use this when a
  dependency (e.g. `ansible-core`) must expose its own commands alongside the
  primary tool.
- `python`: Python version or path passed to `--python`.
- `force`: Pass `--force` to reinstall even if already present.
- `reinstall`: Run `uv tool install --force --reinstall` even when the tool is
  installed, replacing it in place. Use it when the caller has evidence the
  installed tool is stale that the module cannot see, such as a source revision
  in `uv-receipt.toml`. Check mode reports the command without running it.
- `uv_path`: Path to the `uv` executable; defaults to `uv`.

State detection reads `uv tool list`. That output is human-oriented and has no
documented stable machine-readable contract, so the regex parser may need
adjustment if `uv` changes its output layout. The `name` parameter must match
what `uv tool list` reports, which is the package name — not the executable
name.

### cargo_binstall

`df12.packaging.cargo_binstall` installs and removes Rust binaries via
`cargo-binstall`.

Key parameters:

- `name`: Crate name. Required unless `names` or `crates` is given.
- `names` / `crates`: A vector of crates to converge in one run; see
  "Batched module interfaces".
- `version`: Exact registry version; install target becomes `name@version`.
- `git`: Git repository URL for a Git-source install; it is mutually exclusive
  with `version` and requires `tag`.
- `tag`: Required Git tag when `git` is set.
- `locked`: Passes `--locked` only for Git-source installs.
- `root`: Sets `CARGO_INSTALL_ROOT`; must be passed to both install and
  uninstall operations.
- `no_confirm`: Pass `--no-confirm`; defaults to `true` for unattended runs.
- `force`: Pass `--force` to reinstall.
- `cargo_path`: Path to the `cargo` executable; defaults to `cargo`.

Registry installation uses
`cargo binstall [--no-confirm] [--force] <name-or-name@version>`. Git-source
installation uses
`cargo install --git <git> --tag <tag> [--locked] [--force] <name>`. State
detection uses `cargo install --list`, which is documented and stable.
Idempotence compares registry versions exactly. For Git-source requests, it
compares both the requested Git URL and Git tag exactly; a leading `v` is not
removed or otherwise normalized. A different Git repository URL does not
satisfy a Git-source request, even with the same tag, and causes
reinstallation. Removal uses `cargo uninstall`. The assumption that
`cargo-binstall` writes entries readable by `cargo install --list` is
reasonable given binstall's stated goal of being a drop-in for `cargo install`,
but is an inference rather than an explicit compatibility guarantee.

For example, install the MCP CLI from its upstream tag:

```yaml
- name: Install mcp from its locked upstream Git tag
  df12.packaging.cargo_binstall:
    name: mcp
    git: https://github.com/avelino/mcp.git
    tag: v0.6.2
    locked: true
```

### bun_global

`df12.packaging.bun_global` installs and removes global Node packages via Bun.

The `node_packages` role keeps trusted lifecycle-script execution explicit. Any
package with `trust_postinstall: true` must include a
`trust_postinstall_reason` entry. Package versions are unconstrained by
default; on first installation Bun resolves the current release, while
subsequent playbook applications accept any installed version. This lets users
update an installed package without a later playbook refresh overwriting that
update. An explicit `spec` is the exception: it names an installation source,
so the module compares it with the target recorded in the global manifest and
reapplies the request when those differ. Three packages are explicit exceptions:
`agent-browser` is pinned to the version paired with its installed skill tag,
`css-view` uses a fixed Git commit because its postinstall workflow downloads
the required browser assets, and `@astudioplus/codegraph-mcp` is pinned to
`0.21.0` because the managed launcher implements that release's `cg_attach`
relay contract. A manual CodeGraph upgrade is reverted by the next convergence
until the launcher supports and verifies the new contract. Bun itself remains
pinned separately as the role's checksummed package-manager runtime. Optional
packages that trust postinstall scripts, such as `puppeteer` and
`@zed-industries/codex-acp-linux-x64`, are disabled by role defaults and
enabled by host profile variables only where needed. The ACP extension is
additionally restricted to Linux x86_64 hosts.

Key parameters:

- `name` (required): Package name, including scoped names such as
  `@scope/pkg`.
- `version`: Exact version; install target becomes `name@version`.
- `spec`: Explicit install target, such as a Git reference or tarball URL;
  overrides the `name@version` default, and is mutually exclusive with
  `version`.
- `global_dir`: Override for the global modules directory; defaults to
  `$BUN_INSTALL_GLOBAL_DIR` or `~/.bun/install/global`.
- `global_bin_dir`: Override for the global bin directory; defaults to
  `$BUN_INSTALL_BIN` or `~/.bun/bin`.
- `ignore_scripts`: Pass `--ignore-scripts` to suppress lifecycle scripts.
- `trust_postinstall`: Trust the package's lifecycle scripts by recording it in
  the global directory's `trustedDependencies`.
- `bun_path`: Path to the `bun` executable; defaults to `bun`.

State detection reads `package.json` from the global `node_modules` tree. If
`install.globalDir` is set in `bunfig.toml` without exporting the matching
environment variable, pass `global_dir` explicitly, so the module reads the
correct location.

#### Bun planning abstractions

The packaging-owned `bun_global_state.py` holds the present and absent state
transitions used by both module entry points, and `bun_global_report.py` holds
the plan of a present run and the result payloads built from it.

In `bun_global_state.py`:

- `BunModuleParams` types the module parameter mapping, including package
  selectors, executable path, directory overrides, and lifecycle options.
- `_install_target` and `_install_command` construct the requested target and
  install argv. `_needs_install` compares installed version and recorded target
  with the request.
- `_plan_present(params)` reads the installed package version and, for a
  `spec` or a requested trust, the global manifest, once. It resolves the Bun
  executable only when installation or trust work is needed.
- `_run_install` runs the planned install. `_trust_after_install` makes the
  trust decision that a plan left until the package was written, with the
  decision function passed to it.
- `_run_trust` gives `bun_trust.run` a command runner and words the module
  failure from the fields of `TrustFailedError`. `_warn_of_manifests` issues
  the warning for the decision's faults.
- `ensure_present` and `ensure_absent` own the module-facing transition and
  exit.

In `bun_global_report.py`:

- `PresentPlan` carries resolved directories and environment, package metadata,
  the install command, whether to install, any pending trust, and the trust
  decision.
- `unchanged_result`, `check_mode_result` and `applied_result` build the result
  payloads from the plan and command outcomes, with `trust_fields` adding
  `trust_decision`. `_changed_result` and `_planned_commands` are the parts
  they share, private to the module.
- `manifest_warning` words the one warning for the manifests at fault.

`bun_trust.run` accepts Bun's already-trusted result through
`trust_result_is_idempotent`.

A supplied `spec` requires installation while it differs from the recorded
target. Bun records a Git or URL target in the form it was given, so an
unchanged pin plans no install, a pin that moved to a new revision installs
again, and a target Bun normalizes is recorded normalized. Such a `spec` never
matches and installs on every run, which errs towards honouring the operator's
target.

A requested trust step runs only for an untrusted package that may have a
script to run. Bun records trust only when a script ran, so trusting a package
without one would recur on every run. The decision is in three layers, and each
name is imported from the module that defines it:

- `bun_trust_policy` opens no file, runs no process and reads no target.
  `has_something_to_run` takes a `GitOrigin` (yes, no or untold), the `scripts`
  map and whether a `binding.gyp` exists, and follows the selection in Bun 1.4.3
  (`src/install/lockfile/Package/Scripts.rs`): an empty script is none, and the
  `prepare` scripts count unless the origin is no. `decide_trust` takes what
  the adapter returned and gives a `TrustDecision`. It is the one place that
  says what a failed read leads to: an installed manifest that gave no scripts,
  or a global manifest that is malformed or unreadable, is `could_not_tell`,
  leaving `bun pm trust` to run or to report the failure.
- `bun_manifest_reads` reads the installed manifest and the global one. Each
  reader returns what it found or an `Unread` value, and raises nothing.
  `Unread` and `ManifestState` (not installed, unclear, or of the wrong shape)
  live in `bun_manifest_state`; an `Unread` carries the path at fault, what to
  warn of, and the error text for a caller that cannot go on. `git_origin`
  turns the recorded target into the policy's `GitOrigin`, with
  `bun_resolution.may_be_git`, which infers it from the target, not from
  `spec`, by Bun's own rules, including which paths each git host takes as a
  repository and which as an archive. No target, or an absent or wrongly shaped
  manifest, leaves it untold.
- `bun_trust` joins them. `decide` returns a `TrustVerdict`, the decision with
  the manifests at fault. `plan` takes the global manifest the run has already
  read and returns the `TrustVerdict` a plan starts from. `run` carries out a
  trust that has been decided, reading no files. The module reports the
  decision as `trust_decision` and warns once for each package whose manifests
  were at fault.

A manifest is classified from the read itself, not from an earlier look, so a
file that appears or goes in between is not misjudged: a path that leads
nowhere is absent, and any other failure is unclear. `bun_common.look_up`, a
`stat`, is used only for `binding.gyp`, which is never read, and to word a
refused lookup. `Path.exists` is not used, as it answers `False` for a refusal
from Python 3.14.

The global manifest has one reader, `bun_common.read_global_manifest`, which
never raises. The failure rule is `bun_common.require_global_manifest`: a
manifest that cannot be opened or decoded is a `ValueError` with the path and
cause, and an absent or wrongly shaped one holds nothing. A plan applies it to
one reading, and takes both the recorded target (`installed_target`) and the
trusted names from that. `decide`, after an install, reads the file again,
since it has changed; it keeps the report and asks for trust.

A package about to be installed is decided again from what the install writes,
in a step of `bun_global_state` between the install and the trust, so check
mode may still plan a trust that the real run then skips. A manifest that does
not decode, or cannot be read, also fails the module where it reads the
installed version.

### Playbook example

```yaml
- hosts: all
  tasks:
    - name: Install ruff with uv
      df12.packaging.uv_tool:
        name: ruff
        version: "0.5.0"

    - name: Install cargo-nextest with cargo-binstall
      df12.packaging.cargo_binstall:
        name: cargo-nextest
        version: "0.9.86"

    - name: Install eslint globally with Bun
      df12.packaging.bun_global:
        name: eslint
        version: "9.23.0"
```

## Dependencies

Managed hosts are expected to run Rocky Linux 10 or newer with system Python
3.12 or newer. Additional dependencies introduced by the agent configuration
work are:

- `python3-tomlkit`, installed by the package role for TOML round-trip writes;
- `ansible`, `molecule`, and `ansible-lint`, installed by the `uv_tools` role
  for Ansible command execution, role scenario testing, and linting;
- `firecrawl-mcp`, installed globally through Bun for Codex MCP access;
- `ninja-build`, installed by the `packages` role to provide the `ninja`
  binary for projects that use Ninja as their build backend;
- `htop`, installed by the `packages` role to provide an interactive process
  viewer for inspecting CPU, memory, and process state;
- `openssl`, which the `vk_watch` role requires on the host but does not
  install;
- `bubblewrap`, installed by the `packages` role to provide the `bwrap`
  unprivileged namespace sandbox;
- `ffmpeg-free`, installed by the `packages` role to provide the `ffmpeg` and
  `ffprobe` commands for media inspection and transcode work.

The `packages` role also provisions a C++ build and test toolchain — `cmake`,
`clang-tools-extra`, `gtest-devel`, and `gmock-devel` — alongside RPM packaging
and test tooling: `rpm-build`, `mock`, `rpminspect`, `rpminspect-data-generic`,
`tmt`, and `tmt+provision-container`. The users' guide lists what each one is
for; the notes below cover only what constrains changes to the package list.

The role enables CRB and installs `epel-release` before the task that installs
these packages, so anything sourced from those repositories resolves. Keep that
ordering when editing the role. Of the tools above, `gtest-devel`,
`gmock-devel`, `mock`, `rpminspect`, `rpminspect-data-generic`, `tmt`,
`tmt+provision-container`, and `ffmpeg-free` come from EPEL; `cmake`,
`clang-tools-extra`, and `rpm-build` come from AppStream; `bubblewrap` comes
from BaseOS.

`ffmpeg-free` is the EPEL build under Fedora's free-codec policy rather than
RPM Fusion's full build, so its codec set is a build-time policy decision
rather than a stable interface. The packages scenario therefore pins the names
the BeatCue real-media tier uses — the `mpeg4` encoder and decoder plus the
`ppm` and `rawvideo` encoders — by parsing `ffmpeg -encoders` and
`ffmpeg -decoders`, and checks that `ffprobe` exits. It does not assert the
full listing, because a later FFmpeg build may add or remove codecs the
fixtures do not touch. Do not substitute RPM Fusion's `ffmpeg` without
revisiting that trade-off: it adds a third-party repository for the fuller
codec set this repository does not need.

No installed package depends on `bubblewrap`, so the role declares it
explicitly. Without that entry nothing pulls `bwrap` in on a fresh host, and
neither DNF nor any dependent role notices if the package is removed. The Rocky
10 `packages` Molecule scenario therefore checks both the RPM and
`/usr/bin/bwrap --version`, so the executable an agent runs is proven to start
rather than merely registered.

Two package names are easy to get wrong:

- `rpm-build` provides the `rpmbuild` executable. No DNF package is named
  `rpmbuild`, and requesting one fails the entire transaction rather than the
  single entry.
- `rpminspect` ships no configuration of its own and refuses to run until a
  data package supplies one. `rpminspect-data-generic` tracks the tool version
  and is requested for that reason. The vendor-specific
  `rpminspect-data-centos` is deliberately not used on Rocky 10: it lags the
  tool by a major version and requires `libabigail`, which neither Rocky 10 nor
  EPEL 10 provides, so asking for it breaks the install task on every managed
  host.

`mock` also creates the group the owner user joins; see the User Role section
above for the resulting `packages`-before-`user` ordering constraint.

Repository-level Python tests install transient test dependencies through the
Makefile rather than committing a lockfile for these small harnesses. The root
test command forces Python 3.12 via the `PYTHON_VERSION` Makefile variable,
matching the Rocky 10 system interpreter used by Ansible modules on managed
hosts. It includes `pytest-bdd` for behaviour scenarios and `syrupy` for
snapshot assertions, alongside `ansible-core`, `ansible-runner>=2.4,<3`, and
`tomlkit`. `ansible-runner` powers the pytest role harness used for
collection-role tests.

Those invocations pin pytest and pytest-bdd exactly through `PYTEST_VERSION` and
`PYTEST_BDD_VERSION`; [Validation](#validation) records the reviewed pair, why
pytest 9.2 is excluded, and how to update it. Pass the same pins to a direct
`uv run` invocation, for example
`--with 'pytest==9.1.1' --with 'pytest-bdd==9.0.0'`; a bare `--with pytest`
resolves to the newest release and fails during collection. The `scripts` suite
is the one deliberate exception: it sets `--with pytest==9.0.2` because those
tests do not import `pytest-bdd`.

### Updating snapshots

When an intentional module result-schema change updates a Syrupy contract, run
`pytest --snapshot-update` for the affected tests. Review the resulting `.ambr`
diff to confirm it contains only the expected contract changes, then commit the
updated snapshot files with the code change.

A snapshot failure in CI indicates either a result-schema regression or that
the intentional change is missing its `--snapshot-update` snapshot commit. See
the [Test Utilities](#test-utilities) section for the repository's module-test
helpers.

`pytest.ini` configures `pythonpath = ansible` for repository-level pytest
runs. Keep that setting in place so focused commands such as
`pytest tests/test_codex_cli_subagent_snapshots.py` can import the local
`ansible_collections.df12` package without a caller-provided
`PYTHONPATH=ansible` workaround. The Makefile still passes `PYTHONPATH=ansible`
explicitly for compatibility with the existing `uv run` and `ty` invocations,
but direct pytest runs should rely on `pytest.ini`.

The site playbook uses `community.general.git_config` for Git configuration
tasks because current `ansible-lint` resolves the canonical fully-qualified
collection name to that collection rather than `ansible.builtin.git_config`.

### Verifying the provisioned RPM tools

The packages scenario proves that the tools the role installs are present, and
it must report which ones are absent. Its `verify.yml` makes one
`ansible.builtin.package_facts` observation with `manager: [rpm]` and
`strategy: first`, registers the result as `packages_requested_dnf_tool_facts`,
and declares `changed_when: false`. One batched observation replaces the
`rpm -q` command per expected name that the scenario used to loop over,
replacing 23 remote module invocations with one on every verify run. The
measured before-and-after figures are in
[Measured example: batched RPM package verification](#measured-example-batched-rpm-package-verification).

`ignore_errors: true` on the observation is deliberate: a failed query stays
observable, so the imported assertions can report why no observation was
available instead of the module's bare failure ending the play.

The expected names live in `packages_requested_dnf_tools` as an ordered,
duplicate-free literal in the verify play, not in the role's install list. An
accidental omission from the role must not erase its own test, so
`tests/test_packages_role.py` pins the literal vector and separately requires
every name in it to appear in the production DNF task.

`requested_rpm_assertions.yml` holds the checks. The verify play imports it
between the observation and the rpminspect assertion, so the requested tools
are checked before the tool-specific one. It stages four assertions, each
failing with its own diagnostic:

1. a fresh observation exists: the result is defined, is a mapping, is neither
   skipped nor failed, and carries package facts;
2. the package facts are shaped as the manager reports them: a mapping of names
   to records;
3. every requested name that is present maps to a non-empty record list whose
   entries are mappings;
4. every requested name is present.

Only the registered result is read. The host may already hold a package fact
from an earlier gather or query, so `ansible_facts.packages` is off limits:
reading it would let a skipped or failed query pass on stale data. The
behaviour tests prove that in both directions by running the real module. One
case seeds `ansible_facts.packages` through a fixture module, then skips a real
`package_facts` task, and the assertions must still report
`query outcome: skipped`. Another case seeds the same cache and fails a real
query with an unknown manager name, which fails inside the module before it
touches any interpreter's RPM binding.

Absence and a broken observation are reported differently. A well-formed
observation that simply lacks a name fails the membership assertion, which
lists the missing names in vector order, so `rpm-build` and
`tmt+provision-container` appear exactly as they were requested. An observation
that could not answer at all fails the first assertion and names the outcome
(`undefined`, `skipped`, `failed`, `not a mapping` or
`result without package facts`), keeping the module's `msg` and `warnings`. A
wrongly shaped result fails the stage responsible for its level and names the
level that was wrong, so it is never mistaken for absence. A record list whose
entries are not mappings, such as `ncdu: [null]`, is malformed in the same way:
`ansible.builtin.package_facts` documents each value as a list of dictionaries,
so anything else describes no installed version and cannot count as a presence.
The `type_debug` names in those messages differ between ansible-core releases
(`str` against `AnsibleUnicode`), so the behaviour tests assert message
fragments rather than snapshots.

`ansible.builtin.package_facts` imports the `rpm` Python binding from the
interpreter Ansible runs with, so `prepare.yml` declares `python3-rpm` once,
alongside `sudo`, and then probes `import rpm`. A successful DNF transaction
does not prove the selected interpreter can import the binding, so the probe is
the prerequisite the scenario actually needs.

The probe names its interpreter through the play's
`packages_verification_interpreter` variable rather than
`ansible_python_interpreter`. That option is a connection-plugin setting, not a
play variable, so a play that gathers no facts cannot read it; the variable
therefore carries the same `/usr/bin/python3` path that `molecule.yml` pins as
`interpreter_python`, and a contract test requires the two to agree. The probe
checks the interpreter modules actually run with, and a change to the pin
cannot leave the probe behind.

Verification itself stays read-only: `verify.yml` uses `package_facts`,
`import_tasks`, `stat`, `assert` and a fixed set of `ansible.builtin.command`
probes: `/usr/bin/bwrap --version`, `ffmpeg -encoders`, `ffmpeg -decoders` and
`ffprobe -version`. Each probe answers what the RPM observation cannot: whether
the packaged executable starts, and which FFmpeg codecs are compiled in. None
stands in for the fresh `package_facts` observation that decides RPM presence,
and the contract test pins the complete probe list, so a new command task has
to be added deliberately. The rpminspect configuration assertion is unchanged.

The contracts are split across six test modules. `tests/test_packages_role.py`
owns the production install list and the expected-name vector.
`tests/test_packages_scenario_contract.py` owns the structure of the verify
play, including the absence of loops, per-name commands and install modules,
`tests/test_packages_prepare_contract.py` owns the prepare play's interpreter
binding, and `tests/test_packages_ffmpeg_codec_behaviour.py` evaluates the
FFmpeg codec predicates against complete and incomplete listings.
`tests/test_packages_requested_rpm_verification_behaviour.py` runs the shipped
assertion file through ansible-runner with injected, undefined, skipped and
failed observations, checks the same verdicts under `--check`, and holds a
Hypothesis property that every installed subset reports exactly its complement
in vector order. `tests/test_packages_requested_rpm_malformed_behaviour.py`
proves the other direction: an observation that is wrong at any level is
diagnosed and never read as a presence or an absence. The fixtures live in
`tests/packages_verify_helpers.py` and `tests/packages_verify_fixtures.py`.

The behaviour fixtures use three names to keep the real-Ansible cases focused.
The successful Rocky 10 scenario exercises the production vector on the
all-present path; the fixture tests cover missing and malformed observations
with three names.

This work delivers the package-verifier diagnostics slice of issue #77. That
issue's DNF and cargo work remains open.

## Python formatting

Formatting is split by language so a narrow Python edit cannot reflow unrelated
Markdown. Run `make fmt-python` after Python edits; it applies the pinned Ruff
formatter and import sort to `PYTHON_PATHS`, including both collection test
roots, and never touches Markdown. Run `make fmt-markdown` after Markdown
edits; it runs `mdtablefix --in-place` over the Markdown files Git tracks plus
untracked files Git does not ignore (`--git --include-untracked`), then
`markdownlint-cli2 --fix`, and never runs Ruff. `make fmt` runs both scoped
formatters.

`make check-fmt` is the non-mutating verification gate: it runs
`ruff format --check` and `ruff check --select I --diff` over `PYTHON_PATHS` and
`mdtablefix --check` over the same Markdown selection, so it reports
formatting and import-order drift without rewriting any file, and it is the
target the `lint-test` workflow invokes. Because `make fmt-python` and
`make check-fmt` share the same `PYTHON_PATHS` and pinned `RUFF_VERSION`, a
local `make fmt-python` run reproduces the CI result exactly.

## YAML and workflow linting

`make lint` runs `make yamllint`, which lints every tracked YAML file strictly,
and `make actionlint`. `.yamllint.yml` extends the estate base in
`.yamllint-estate.yml`. The `lint-test` job installs both tools with the shared
`install-yaml-lint` action.

## Python linting

Python linting is configured at the repository root so the top-level `Makefile`
can lint the repository-level Python tests and scripts.

`pyproject.toml` defines the Ruff formatting and lint policy. It imports the
Hecate rule families and localizes existing exceptions with path-scoped ignores
rather than suppressing the rules globally. The target version is `py312`. One
concrete example shows the policy applied: the `**/test_*.py` ignore list
carries `S701`: rendered-contract tests such as
`tests/test_rust_cleanup_role.py` render a role template with autoescaping
disabled to match `ansible.builtin.template` and compare it with the text a
converged host writes, so escaping there would make the assertion disagree with
Ansible's own non-autoescaping `template` module; the exception is deliberately
confined to test modules so production code remains subject to `S701`.

`pylintrc.toml` defines the Pylint policy under `tool.pylint` sections. The
configuration enables a curated set of checks while keeping every other Pylint
message disabled by default. `make lint` passes this file explicitly with
`--rcfile=pylintrc.toml`, so the lint result does not depend on implicit Pylint
configuration discovery.

Before its lint recipe, `make lint` runs the `uv`, `lint-uv`, `skylos`, and
`duplication` prerequisites in that order. The recipe then runs:

1. `ruff check` over `PYTHON_PATHS`;
2. Pylint on PyPy with `-j 0` over `PYLINT_TARGETS`;
3. `$(DF12_PYLINT) -j 0 --rcfile=pylintrc-df12.toml` over `PYLINT_TARGETS`;
4. `$(AMBRLEAKS) .` to scan tracked snapshots for unredacted identifiers;
5. `$(MAKE) interrogate` to enforce docstring coverage over `INTERROGATE_PATHS`;
6. `$(MAKE) spelling` to enforce en-GB-oxendict spelling in tracked Markdown.

The prerequisites run `df12-skylos check` (the strict dead-code scan over the
production modules in `[tool.df12_skylos]`) and `df12-duplication check` (the
blocking nose gate).

Pylint runs under PyPy because the PyPy-backed run is faster for this
repository's lint pass. The pinned `PYLINT_VERSION` is executed with
`uv tool run --managed-python --python pypy@3.12`, so `uv` must be available.
The interpreter is pinned to its minor version so a new PyPy release cannot
change the parsed grammar silently, and `pylintrc.toml` leaves `syntax-error`
enabled, so a module PyPy cannot parse fails the lint rather than being
skipped. The Makefile resolves `UV` to either a `uv` executable on `PATH` or
`$$HOME/.local/bin/uv`, then validates that resolved executable before invoking
Pylint. `interrogate` runs through `uv tool run` at the release pinned by
`INTERROGATE_VERSION`, and CI exports the same value from
`.github/workflows/lint-test.yml`. The Makefile passes
`--config $(INTERROGATE_CONFIG_FILE)`, the root `pyproject.toml` resolved from
the Makefile's own directory, so the gate's policy lives in
`[tool.interrogate]` rather than on the command line. That policy requires 100%
docstring coverage (`fail-under = 100`), keeps `ignore-regex` empty, excludes
only uv's own cache and tool store, and declares every class-wide ignore
toggle, such as `ignore-private` and `ignore-nested-functions`, as `false`.

`make interrogate` does not rely on that percentage alone. Interrogate rounds
coverage to as many decimal places as `fail-under` carries before comparing, so
with `fail-under = 100` a single undocumented definition among a few hundred
still reads `100.0%` and passes. The policy therefore also sets `verbose = 2`,
which lists every undocumented definition as a `MISSED` row, and
`omit-covered-files = true`, which keeps fully documented files out of that
list. The target prints the report and fails when Interrogate fails or when any
`MISSED` row remains. `tests/test_interrogate_gate.py` exercises both failure
paths through the real recipe.

Interrogate reads no `.gitignore`, so its `exclude` list is the only way to
keep uv's nested storage out of the count. `exclude` holds exactly
`*/.uv-cache/*` and `*/.uv-tools/*`. Interrogate matches each candidate file
with `fnmatch(path, pattern + "*")` after `os.walk`, so `*` also crosses
separators: an exclusion filters files without pruning the traversal, and the
scan still descends into every cache. The leading `*/` and trailing `/*` keep
each match separator-bounded, so a first-party module under `.uv-cache-other/`
stays in scope. The one form left unmatched is a relative path whose first
component is `.uv-cache`, which no `INTERROGATE_PATHS` root can produce.
`tests/test_interrogate_config_contract.py` pins the reviewed pattern set,
checks the separators, and proves that no tracked Python file matches, while
`tests/test_interrogate_gate.py` runs the pinned release over a temporary tree
to show that the exclusion holds and that a `.uv-cache-other/` module is still
counted.

Interrogate scans `INTERROGATE_PATHS`, which is wider than `PYTHON_PATHS`. It
names directory roots rather than files: `tests`, `scripts` (the scripts GitHub
Actions runs, such as the CI resource sampler and image-store helpers), and
`ansible`, which holds both collections' modules, module utilities, and unit
tests as well as the Molecule fixtures under `roles`. A new module is therefore
covered on arrival, even where Ruff and Pylint do not yet lint it. Test modules
stay in scope; a test function, fixture, or nested test double without a
docstring fails the gate. Keep the roots disjoint, because Interrogate counts a
file once per path that reaches it. The contract test
`tests/test_interrogate_config_contract.py` pins the roots and fails when a
tracked Python file lies outside them, so a Python tree added elsewhere needs a
new root. Fix a coverage failure by adding the docstring. An `ignore-regex`
entry is reserved for a name that cannot carry one, and must be added to the
reviewed set in that contract test, which also pins the configuration, the
Makefile tokens, and the CI version pin.

Make's uv runner uses absolute repository-root `.uv-cache` and `.uv-tools`
paths. Molecule recipes change into each role directory, but share that root
storage rather than creating dependency caches under the scanned Ansible tree.
`tests/test_uv_cache_scope.py` runs every scenario and cleanup recipe with a
recording uv command and asserts that each one receives those absolute paths;
no container starts. It deliberately does not inspect the live tree, so a
checkout that still holds a cache from an earlier role test does not fail it.
`.gitignore` ignores `.uv-cache/` and `.uv-tools/` at any depth, because uv's
own nested `.gitignore` hides a stray cache from Git while whole-tree scanners
that read only the top-level file still see it.
`tests/test_uv_storage_gitignore.py` asks Git itself, with
`git check-ignore --no-index`, whether storage under a site role and a
collection role is ignored, and that `.uv-cache-other` and `.uv-tools-other`
directories stay visible.

A checkout that ran a role test before `UV_ENV` became absolute may still hold
those caches; they are uv's own state, so a one-off cleanup removes only the
directories uv marked with a `CACHEDIR.TAG`. Run it from the repository root:

```sh
find ansible -type d \( -name .uv-cache -o -name .uv-tools \) -prune -exec sh -c '
  for dir do
    if [ -f "$dir/CACHEDIR.TAG" ]; then
      printf "removing %s\n" "$dir"
      rm -rf -- "$dir"
    fi
  done' sh {} +
```

There is deliberately no Make target for this cleanup, because it destroys
state; the guard test covers the ongoing contract instead.

Skylos runs as the installed `df12-skylos` command from df12-python-lints
(pinned by `DF12_GATES_SHA`; CI runs it through `make lint`). It scans the
production roots in `[tool.df12_skylos]` while excluding the `tests` directory
(`[tool.skylos] exclude`). It is a blocking gate in strict mode. The
configuration keeps exact typed entrypoint rules for verified runtime paths
that Skylos cannot follow through injected collaborators. These lint
reachability declarations do not change production Python behaviour.

Most rules name their symbols with a module-qualified `full_name`, some with a
leading `*` for modules that a role loads by file name. A `path` is optional
and narrows a rule to particular files. The rule for Ansible's documentation
variables, for example, matches `DOCUMENTATION`, `EXAMPLES` and `RETURN` by
name and limits them with path globs. `df12-skylos check` validates each rule's
shape before it scans: it needs a non-blank `reason` and at least one supported
selector. Nothing in this repository pins the set of rules, so review each
addition on its merits.

Add such rules only for verified runtime paths, not as a general dead-code
exemption. For new findings, first verify the runtime boundary, then prefer a
typed `[[tool.skylos.dead_code.entrypoints]]` rule. If the boundary cannot be
modelled, record only a verified false positive with:

```bash
make skylos-allow SYMBOL='<symbol>' REASON='<verified reason>'
```

`SYMBOL` and `REASON` must each contain a non-whitespace character. Do not use
`NAME`: WSL injects it with the hostname. `df12-skylos allow` serializes
updates through the ignored `.pyproject.toml.df12.lock` beside
`pyproject.toml`; the Makefile passes the repository root explicitly, so runs
started from different working directories contend for the one file.

Injected dependencies are a boundary worth naming: the scenario scheduler calls
`runtime.clock.monotonic()`, `runtime.processes.start()`, and their peers
through protocol-typed attributes, so no static call site resolves them. Such
members carry typed rules under `[[tool.skylos.dead_code.entrypoints]]`.
Undocumented helpers reached only through those boundaries are listed in
`[tool.skylos.whitelist.documented]` with a justification apiece.
`df12-skylos validate-config` checks the rules' shape.

The full pytest suite parses the Makefile structurally, so it needs `makeutil`
on `PATH`. CI installs it with the shared `install-makeutil` action, which
downloads a prebuilt release and checks it against a pinned digest and the
release's own `.sha256` file. On a new machine, download
`makeutil-x86_64-unknown-linux-musl` (or the `aarch64` build) from the release
the `install-makeutil` action defaults to, listed at
<https://github.com/leynos/makeutil/releases>, verify it against the matching
`.sha256` file, and put it on `PATH` as `makeutil` before running `make test`.

`CODERABBIT_INSTALLER_PY` contributes the installer files to `PYTHON_PATHS` and
to the `ty` typecheck targets as `$(sort $(wildcard ...))` rather than a bare
`$(wildcard ...)`. The `$(sort ...)` pins byte order so the lint argument list
is identical on every host: without it the wildcard would follow the locale's
collation and list `coderabbit_install_archive.py` before
`coderabbit_install.py` under `en_US.UTF-8`.

The default `PYTHON_PATHS` includes both collections' production modules and
utilities, their complete test roots, and the two `agent_configs` Molecule
fake-command Python fixtures. It also includes three of the admission role's
fixtures: `graceful_upgrade.py` for live work, `outcome_retention_fixtures.py`
for scaled retention and `adapter_checks.py` for the compiler adapter. They
participate in formatting, lint and typecheck because their test logic must
meet the same Python policy as the collection. Typecheck retains its explicit
path list, which includes all three fixtures through
`BUILD_LIMITS_COLLECTION_PY`. To run a focused lint pass over those collection
paths, use:

```bash
COLLECTION_PYTHON_PATHS="\
ansible/ansible_collections/df12/agent_configs/plugins/modules \
ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
ansible/ansible_collections/df12/agent_configs/plugins/doc_fragments \
ansible/ansible_collections/df12/agent_configs/tests \
ansible/ansible_collections/df12/agent_configs/roles/deepseek_tui/molecule/rocky10/files/fake-bun.py \
ansible/ansible_collections/df12/agent_configs/roles/goose/molecule/rocky10/files/fake-goose.py \
ansible/ansible_collections/df12/packaging/plugins/modules \
ansible/ansible_collections/df12/packaging/plugins/module_utils \
ansible/ansible_collections/df12/packaging/tests"
make lint \
  PYTHON_PATHS="${COLLECTION_PYTHON_PATHS}" \
  PYLINT_TARGETS="${COLLECTION_PYTHON_PATHS}"
```

The 400-line Pylint `max-module-lines` ceiling applies to every Python file in
the lint scope, including collection modules, module utilities and tests. It
counts documentation, comments and blank lines; Ansible `DOCUMENTATION`,
`EXAMPLES` and `RETURN` blocks have no higher limit. Both Pylint tiers enable
`too-many-lines` (`C0302`) and must not disable it. The
[Python linting architecture ADR](adrs/adr-0018-python-linting-architecture.md)
records the extraction and test-splitting policy. The
[contract tests](../tests/test_pylint_tier_contract.py) verify both tiers and
the 400/401-line boundaries. Any temporary suppression must link to a tracked
issue with a removal plan.

## Continuous integration

Continuous integration runs the same Makefile gates a contributor runs locally,
on runners this repository chooses deliberately. Three mechanisms can stop a
run: the runner label decides where a lane executes and what it costs, the job
ceiling decides when a hung lane is cut off, and each cache decides how much
work a warm run repeats. Each is pinned by a contract under `tests/`, and each
contract has been proven by mutation: the mutation is applied to the real
workflow, the suite is run through the repository's own pytest invocation, and
the named assertion must fail.

### Runner placement

Every lane the exported tree carries runs on a GitHub-hosted runner, because a
public repository has no paid-runner account and its workflows must need no
secret (ADR 0025 decision D4). The private repository keeps its Ubicloud lanes
for the site's own gates. Ubicloud bills per minute of runner lifetime at a
rate proportional to the vCPU count, so the smallest shape that carries the
work is also the cheapest, and a partly serial job costs more on a larger shape
rather than less.

| Workflow                 | Job                 | Label                                   | Exported |
| ------------------------ | ------------------- | --------------------------------------- | -------- |
| `lint-test.yml`          | `lint-test`         | `CI_RUNNER_LABEL`, else `ubuntu-latest` | yes      |
| `molecule.yml`           | `rocky10-podman`    | `CI_RUNNER_LABEL`, else `ubuntu-latest` | yes      |
| `delayed-pr-comment.yml` | `delayed-comment`   | callee-owned, `ubuntu-latest`           | yes      |
| `site-lint.yml`          | `ansible-lint-site` | `ubicloud-standard-2`, forks fall back  | no       |
| `site-lint.yml`          | `export-rehearsal`  | `ubuntu-latest`                         | no       |
| `site-lint.yml`          | `site-tests`        | `ubicloud-standard-2`, forks fall back  | no       |

*Table 2: Runner placement by workflow and job.*

The public lanes name their runner through one repository configuration
variable, `CI_RUNNER_LABEL`, with `ubuntu-latest` as the default:

```yaml
runs-on: >-
  ${{ (!github.event.pull_request.head.repo.fork && vars.CI_RUNNER_LABEL)
  || 'ubuntu-latest' }}
```

The rules that follow from the expression are these.

- An unset or empty variable places the job on `ubuntu-latest`, so a
  repository that never sets it runs the public lanes on GitHub-hosted runners.
- A pull request from a fork always takes `ubuntu-latest`, whatever the
  variable says, because a fork cannot obtain a repository's own runner.
- Every other event (a push, or a manual dispatch) takes the variable when it
  is set. Those events have no pull-request head repository, so the fork field
  is empty and the guard passes.

A repository that runs its public lanes on a runner of its own sets
`CI_RUNNER_LABEL` in its Actions variables, to that runner's label. The value
is deliberately not written in this guide or in any other public-bound file: an
exported tree has no such variable and so runs on the default. The molecule
lane's "Verify rootless Podman" step records the runner class it took in
`CI_RUNNER_CLASS`, using the same guard, so a hosted placement is recorded as
`github-hosted` and the variable's value is recorded only when that runner was
taken. `scripts/podman_mount_detection.py` keeps the mount-detection decision
for the measured runner alone, so the record must name that runner for the
decision to apply; a run that names no runner class is recorded as `unstated`
and keeps the plugin's default.

Workflows named `site-*.yml` are private (`site/private-paths.txt`), and
`tests/ci_workflow_reader.py` reads them through `site_documents()` while
`repository_documents()` returns only the public ones. The public contracts
therefore pass unchanged in an exported tree, where the private files do not
exist. `tests/test_public_workflows_contract.py` holds the public workflows to
`REQ-NO-SECRETS-CI`: no `secrets.` reference other than the built-in token, no
`secrets:` key on a job, a read-only `contents` scope at the top of every
workflow, no write permission outside the one named exception, and every
`runs-on` equal to the reviewed expression above. The reviewed expression is
checked as text and as parsed fields, so a literal label, a missing fork guard,
a different default, or a secret selecting the runner each fails.
`tests/test_ci_runner_placement_contract.py` pins the placement and the ceiling
per job, refuses any `ubicloud`, `self-hosted`, Windows or macOS text anywhere
in a public workflow (comments included), and pins the recorded runner class to
the same guard.

The private paid lanes are the playbook lint and the site tests. A pull request
from a fork cannot obtain a Ubicloud runner, so each names the runner
conditionally and falls back to a GitHub-hosted one for forks alone:

```yaml
runs-on: >-
  ${{ github.event.pull_request.head.repo.fork
      && 'ubuntu-latest' || 'ubicloud-standard-2' }}
```

Every other event reads the fork field as empty and takes the Ubicloud arm.
`tests/site/test_site_workflows.py` parses the expression rather than the text:
it pins the guard, which names that field and no sibling of it, and both arms
in expression order, because a pair read unordered would accept the labels
swapped.

The private workflow runs only the gates that need the private half. The public
repository runs the public lanes (lint, typecheck, unit tests and Molecule) on
its own runners, so the private workflow does not repeat them. Its jobs are
these.

- `ansible-lint-site` lints the site playbook and the site roles. Both need the
  inventory, which the export does not carry.
- `export-rehearsal` exports the public paths, commits them, and scans the
  export with the private deny-list. It runs no public gate, because
  `EXPORT_REHEARSAL_GATES` is empty there.
- `site-tests` runs `make public-boundary` over the tracked tree and
  `make test-site`, which runs the private `tests/site` tree alone.

The trade-off is that Python lint and type checks of the site's own tools and
of the private Molecule scenario no longer run in CI. Run them locally with
`make lint`, `make typecheck` and `make test-podman` before a change lands.

The public lanes moved from Ubicloud to the hosted runner when the split
landed, and no timing exists yet for either on it. The ceilings carry over from
the Ubicloud runs and must be re-sized from the first hosted runs. CI cannot be
run from a developer checkout, so the workflow edits were verified by
actionlint and by the contract tests alone.

The measurements below were taken on `ubicloud-standard-2` and are kept as the
record of why the lane is shaped as it is. Their conclusions about worker
counts and CPU boundness describe a 2 vCPU runner. Re-measure on the hosted
runner before relying on them.

`lint-test` stays on `ubicloud-standard-2`. Its `make test` step is CPU bound
(one `ansible-playbook` per role test used about 1.6 of 2 vCPU serially and
took 1,835 s), so xdist cannot help on two vCPUs: `-n 2` took 1,910 s. A
standard-4 run measured 18 to 24 minutes at twice the rate, about 30% more paid
minutes than the serial standard-2 run, so the move was reverted.
`PYTEST_XDIST` is empty by default (serial); a runner with more cores can set
it, for example `PYTEST_XDIST="-n auto"`, and the `lint-test` workflow does
that for its `make test` step, after logging the runner's processor count. On a
runner with only two cores `-n auto` is `-n 2`, which the figures above show is
no faster than serial, so the 60-minute ceiling is sized for that case too. The
sequential-gate rule in `AGENTS.md` concerns concurrent local runs, not the
workers inside one run: locally, pass an explicit count that the machine's
cores and memory can carry, such as `PYTEST_XDIST="-n 4"`, and keep `-n auto`
for a dedicated runner. A `lint-test` runner named by `CI_RUNNER_LABEL` that is
not dedicated to the job needs an explicit count too. The paragraph below is
the rule for runner sizing.

Two further settings keep that step fast and observable. `pytest.ini` sets
`--durations=30`, so every CI log carries the slowest-test profile; the recipe
text itself carries no such flag. The role harness lowers the soft
`RLIMIT_NOFILE` to 4096 around each ansible-runner call
(`bounded_descriptor_limit` in `tests/role_harness/runner_support.py`, applied
in `RoleHarness.converge`): ptyprocess closes every descriptor up to the limit
in each forked child, which is about a million `close` calls per spawn at a
soft limit of 1,048,576. The helper leaves a limit at or below 4096 alone, and
restores the old soft limit after a normal return or an exception;
`tests/test_role_harness_descriptor_limit.py` covers the below, equal, above
and unlimited partitions, the exception path, and the `converge` wiring through
an injected runner. `pytest-xdist` is a dependency of `tools/molecule-bdd`, and
`make test` adds it to the scripts session with `--with pytest-xdist`.

`ubicloud-standard-2` is 2 vCPU with 8 GB of memory on a 72 GB root volume that
is already substantially full while a job runs. Escalation to
`ubicloud-standard-4` needs evidence from at least three warm runs: a memory
peak above roughly 6 GB, a halving of wall time that pays for the doubled rate,
or removal of the lane from the critical path. Disk, not memory, is the usual
constraint on this shape, so the Molecule lane records free disk and memory on
both sides of the scenario run.

The delayed-comment lane stays on a GitHub-hosted runner deliberately. It is
operator-dispatched rather than developer-blocking, and it spends nearly all of
its life asleep, so a per-minute runner would bill for waiting. Its job is now
a caller of the shared reusable workflow in `leynos/shared-actions`, which
selects `ubuntu-latest` itself, so the placement contract leaves that caller
out rather than judging a `runs-on` it no longer has. There is no Windows or
macOS lane in this repository.

Ubicloud labels are not known to actionlint by default.
`.github/actionlint.yaml` is private, because only the private workflows use
the label; it registers exactly the labels the workflows use. A registered
label nothing references would hide a typo in a real one, so
`tests/site/test_site_workflows.py` compares the two sets in both directions.
The public workflows use only `ubuntu-latest`, which actionlint knows.

### What a run costs

Ubicloud bills per minute of runner lifetime and GitHub bills per minute of job
runtime, both rounded up to the minute, so the two are directly comparable per
run. Both lanes take about as long on the smaller shape as they did on the
GitHub-hosted one, so the saving is the rate rather than the runtime.

| Lane        | Runner                       | Billed minutes | USD   | GBP   |
| ----------- | ---------------------------- | -------------- | ----- | ----- |
| `lint-test` | GitHub-hosted `ubuntu-24.04` | 10             | 0.060 | 0.044 |
| `lint-test` | `ubicloud-standard-2`        | 10             | 0.010 | 0.007 |
| Molecule    | GitHub-hosted `ubuntu-24.04` | 31             | 0.186 | 0.138 |
| Molecule    | `ubicloud-standard-2`        | 30             | 0.030 | 0.022 |

The GitHub-hosted figures take the medians of the runs sampled on
14 September 2026, 584 s and 1,816 s, at $0.006 per minute, the rate the
estate's adoption recipe records for a GitHub-hosted private two vCPU Linux
runner; on the four vCPU standard image the rate doubles and so does the
before-figure. The Ubicloud figures take the warm pull-request runs at the
migrated head, 587 s and 1,794 s, at $0.0010 per minute: no standard-2 line has
been invoiced on this account yet, so the rate is taken as half the invoiced
standard-4 rate. At the pricing page's list rate of $0.00125 a Molecule run
costs $0.0375 rather than $0.030. GBP figures use 1 USD = 0.7416 GBP.

This repository's GitHub-hosted Actions spend for the month measured was
$43.59, $32.02 of it the Molecule lane and $11.57 `lint-test`. The same volume
of runner time on `ubicloud-standard-2` costs about $7.

### Job ceilings

Every Ubicloud job sets `timeout-minutes`. Ubicloud runners register as
self-hosted just-in-time runners, so GitHub's five-day self-hosted limit
applies rather than its six-hour hosted one, and an unbounded job could bill
for days. A ceiling is sized from run history and then carries a further
fifteen minutes: a ceiling equal to the work it contains cancels the job at
exactly the moment the overrun becomes interesting, and the cancelled log is
the only thing that would have explained it.

| Job              | Worst observed | Requirement | Ceiling |
| ---------------- | -------------- | ----------- | ------- |
| `lint-test`      | 678 s          | 23 min      | 60 min  |
| `rocky10-podman` | 2,397 s        | 96 min      | 120 min |

The observed figures are the slowest successful GitHub-hosted runs in the
sample taken on 14 September 2026: 25 runs of `lint-test` and 15 of
`rocky10-podman`, all on four vCPUs. The requirement allows the two vCPU shape
up to twice the measured worst case, and each ceiling then adds the
fifteen-minute margin. The first Ubicloud runs came in at 714 s and 2,880 s,
comfortably inside both. Re-size a ceiling from the Ubicloud runs once a
representative sample exists, and read runs of every conclusion when doing so:
a run a ceiling killed is the strongest evidence that it was too small.

The `lint-test` ceiling was raised to 60 minutes on 4 December 2026 after two
runs were cancelled at 40 minutes. The unit and role-contract step alone took
29.9 minutes on the two vCPU shape, and the final ansible-lint step reported
zero findings about two minutes later. Those cancelled runs are the evidence
this section asks for; the other observed figures remain from the September
sample.

The `rocky10-podman` ceiling was raised to 120 minutes on 7 December 2026. The
admission scenario's automatic-recovery exercise now holds a visible compiler
root through the package's 600-second visible-root grace, a deterministic
sixteen-minute addition to the scenario. That addition lifts the
doubled-worst-case requirement from 80 to 96 minutes, and the fifteen-minute
margin then needs 111; 120 keeps the margin and leaves a little headroom. This
requirement is derived from the exercise's timing rather than from a longer
observed run, because the scenario was extended deliberately rather than
drifting.

### Scenario workers and runner saturation

The Molecule scheduler's own default is `max(2, min(10, nproc // 3))`, which
yields two workers on a two vCPU runner and two on a four vCPU one alike. That
formula is a sensible local default and a poor CI decision: the scenarios are
wait-heavy, spending much of their time pulling images, running DNF and
resolving uv environments, so the bound that empties the lane fastest follows
from the processor share while they run rather than from the processor count.

The lane therefore measures rather than assumes.
`scripts/ci_resource_sampler.py` starts a detached sampler before
`make test-podman` and stops it afterwards, recording every ten seconds the
cumulative processor counters from `/proc/stat`, the one-minute load average,
`MemAvailable`, and free space on the root volume. Idle and iowait both count
as idle, because waiting is the state the measurement is hunting. The samples
land inside the uploaded log directory, so the measurement travels with the
logs it explains, and the stop step prints the run's mean and peak busy share,
peak load, minimum available memory and minimum free disk to the job summary.

The CI workflow explicitly sets its worker count and a contract pins it. The
four-worker CI default was set by operator request on 29 October 2026; it is a
policy choice, not a conclusion from the measurements below. A sizing dispatch
can still override it:

```bash
gh workflow run molecule.yml --ref <branch> -f molecule_jobs=4
```

The local formula is documented in
[ADR 0019](adrs/adr-0019-bounded-molecule-scenario-scheduling.md); it remains
CPU-scaled and independent of the fixed CI default.

#### What the measurement found

Four instrumented runs on `ubicloud-standard-2` carried the same twenty
scenarios, two at each bound. Two workers do leave the shape idle: about thirty
per cent of the two processors, which is the wait the sampler exists to find.
Four workers fill it, raising the mean busy share from about 0.70 to 0.92, but
what that buys is small — a nine per cent improvement on the means that two
runs per configuration do not separate from the spread inside each pair.

The per-scenario times say why, and they also settle how this shape compares
with the runner the lane came from. At two workers this shape runs the
scenarios in the time the GitHub-hosted one did: 3,407 s of scenario work
against 3,442 s, with no scenario materially adrift. At four, the total rises
to 6,163 s, because every scenario takes 1.24 to 2.47 times as long. The extra
workers convert the idle share into contention rather than throughput: the lane
finishes fractionally sooner having done nearly twice the work, and the disk
floor tightens from 5.5 GiB to 5.3 GiB.

The run table, the per-scenario table, the sampling figures and the readings
behind these numbers are recorded in
[ADR 0019](adrs/adr-0019-bounded-molecule-scenario-scheduling.md), *Saturation
and scenario order on the Ubicloud shape*, rather than repeated here.

For the two-vCPU shape measured here, this sample supports two workers: four
workers increased CPU use but did not show a wall-time improvement beyond the
spread between runs. The current CI default of four is an operator-directed
policy change, not evidence that four workers are faster. Re-measure before
drawing a new performance conclusion.

Free disk is the binding constraint on this shape rather than memory, so read
the minimum free disk after every configuration: each additional worker is
another Rocky container with its own DNF cache. Every reading stayed between
5.26 GiB and 5.52 GiB free, and available memory never fell below 5,950 MiB
(5.8 GiB) of 7.9 GiB, so neither reading supports a larger shape.

#### Why the scenario order stays as it is

The lane's scheduler follows the Makefile list, and the longest scenario,
`admission`, sits last. A longest-first order looks better on paper: simulated
on the median scenario times with two workers, it cuts the scheduler wall from
2,678 s to 2,371 s. It did not on the runner. Heavy scenarios slow each other
down when they run side by side, and longest-first is the order that pairs them.

The baseline is the five most recent successful `main` runs when the order was
measured, whose median job wall is 2,738 s over the twenty-three scenarios in
that sample at two workers. The longest-first branch ran at two workers three
times; the third ran alone, and its job wall is 94 s under that median and
inside the baseline spread, so longest-first showed no saving. `admission` took
583 s to 697 s in Makefile order, where it runs at the tail beside lighter
scenarios, and 1,190 s to 1,331 s when longest-first paired it with `mcp-cli` or
`agent-tools`. The scenario sum rose from 4,691 s to between 5,158 s and 6,445
s, so the idle time the order removed was paid back as contention. The five run
identifiers, the median per-scenario table and the three run rows are in
[ADR 0019](adrs/adr-0019-bounded-molecule-scenario-scheduling.md) alongside the
saturation evidence.

At two workers on this shape the Makefile order is already close to the best
measured, and heavy scenarios (`admission`, `mcp-cli`, `agent-tools`,
`uv-tools`) must not be paired. Do not retry longest-first without a way to
keep them apart. The three-worker bound was not tried, for the same reason.

### Cache ownership

Every cached path has exactly one owner and one explainable key. Keys carry a
schema generation, the operating system, the architecture, `runner.environment`
and the pins that decide the contents, so a bump starts a new generation rather
than silently reusing the old one. `runner.environment` reads `self-hosted` on
Ubicloud and `github-hosted` on GitHub, which keeps the two estates' archives
apart.

| Owner           | Paths                                                            | Key inputs                         |
| --------------- | ---------------------------------------------------------------- | ---------------------------------- |
| Ansible tooling | CI uv store, tool and shim directories, `~/.ansible/collections` | ansible-core, ansible-lint, pins   |
| Gate uv store   | `.uv-cache`                                                      | `Makefile` and the pyproject files |

Two rules govern when a cache is written. Pull requests restore but never save,
so a branch cannot publish a competing generation, and each save is guarded on
`github.event_name == 'push'` as well as the ref. Guarding on the ref alone
would not be enough: `github.ref` reads `refs/heads/main` for a
`workflow_dispatch` against main exactly as it does for a push, so a
measurement dispatch would churn the trusted generation.

The workflows give their own uv invocations a store, tool directory and shim
directory under `uv-ci` names so that one cache step owns all three. Restoring
the tool environments without the shim directory would leave `uv tool install`
reporting success with the command absent, which looks like a warm run and
fails much later. The Makefile's own gates override `UV_CACHE_DIR` and
`UV_TOOL_DIR` to in-tree paths, which the separate `.uv-cache` owner covers, so
the two never contend.

The `install-makeutil` action owns the makeutil cache, not this workflow: its
key folds in the pinned digest, which only the action knows, and it carries no
`restore-keys` prefix, because a binary for any other digest is the wrong
binary rather than a useful head start. A restored binary is re-verified
against the pinned digest before it is trusted. The other two caches do carry a
prefix so that a reader always starts from the newest generation.

### Reading a restore's outcome

The Molecule lane's `Record cache observations` step renders one line per cache
owner into the job summary, naming the generation each restore landed on. The
label is a claim about what happened, so it is read from the two outputs
together rather than from either alone. The pinned action produces three
shapes, and its own source fixes them: an exact primary-key match sets
`cache-hit` to the literal `true`; a match on a `restore-keys` prefix sets it to
`false` and sets `cache-matched-key` to the key it landed on; and a full miss
returns before setting either, a behaviour the action's code comments as
deliberate (`actions/cache` issue 1466). Emptiness therefore means a miss, not
an absence.

That last point is the trap. The step declares both outputs in its `env:`
block, so a value the action never wrote arrives as an empty string rather than
as an unset variable, and `${VAR-default}` never substitutes — a reading that
told the shapes apart by set-ness alone would report every cold-store run as
though the restore step had been skipped, which is precisely the run the
summary exists to explain. Two labels therefore come from `steps.<id>.outcome`,
which is a fact about the step rather than about its outputs: `failure` for a
restore step that ran and failed, whose outputs are as empty as a miss's, and
`unset` for one that did not run. Reporting a failed restore as `unset` would
tell a reader the step was skipped and hide the failure.
`tests/test_ci_cache_outcome_contract.py` executes the step's own `run` body
under Bash against all five shapes, rather than asserting on its text, so the
rendered label is what is checked.

### The image-pull measurement

The Podman image store is not among the cache owners above, and the Molecule
lane therefore pays a registry pull on every run. Every scenario sets
`pre_build_image: true`, so Molecule builds nothing and the pull is the only
image work a run does; it is paid once per run rather than once per scenario,
because all twenty-six scenarios share the runner's store.

Whether that store is worth caching is a measured question, so the lane pulls
the images itself, before the scenarios start:

```bash
uv run --no-project --python "${PYTHON_VERSION}" \
  --with "pyyaml==${PYYAML_VERSION}" python scripts/ci_image_store.py pull \
  --identity-output "${MOLECULE_LOG_DIRECTORY}/scenario-image-identities.json"
```

The parser comes from uv rather than from whatever the runner image happens to
ship, and it is pinned in the job's environment like every other tool this lane
installs: an unpinned requirement resolves to the newest release, so one made
between two runs would change a developer-blocking step with no commit behind
it. The contract asserts the whole command and the pin's value.

Every invocation carries a bound far above the measured work, so a pull that
stops making progress is abandoned rather than spending the job's ceiling. The
step reports each image's pull time and size, the total, and the store's size
afterwards, both in the step log and in the run's job summary under "Molecule
image pull". Molecule then finds both images present and its own pull is a
no-op, so the figure is no longer hidden inside the first scenario that needs
each image. The step sits between the rootless-Podman probe and the scenario
gate: before the probe it would report a figure from a store the scenarios
cannot use, and after the gate it would measure a store the scenarios had
already filled.

The same post-pull Podman listing records each image's content-addressed ID and
registry digest when available in `scenario-image-identities.json` beside the
retained logs. `ImageStore.image_records()` in `scripts/ci_podman_store.py`
supplies that listing as one `ImageRecord` per named reference, carrying
`size_bytes`, `image_id` and `digest`; a missing identity field is `None`
rather than an empty string. The ID identifies the image content behind a
mutable tag; matching tags alone do not establish that two runs used the same
image. If the ID is missing or the identity file does not match the current
image inventory, the fingerprint reports the identities as unavailable and the
runs cannot be compared. An unavailable registry digest is shown explicitly;
matching image IDs still establish the content identity, while differing
digests need investigation before comparison.

The images are discovered from the scenarios rather than listed beside them.
`scripts/ci_scenario_images.py` reads every `molecule.yml` under a
`molecule/<scenario>/` directory and returns the distinct images their
platforms declare, so a scenario that changes its platform cannot leave the
measurement behind. A tree with no scenario, a scenario with no platform, a
platform with no image and an image carrying an unexpanded Jinja delimiter, in
any of its three opening forms, are each refused rather than skipped: a
measurement that quietly covered a subset would report a cheap pull for a lane
that pulls more. So is a platform that does not declare
`pre_build_image: true`, whether it declares `false` or omits the key: Molecule
then builds the image inside scenario time, which is the cost this measurement
exists to separate out, and a built image's base pull reported as the lane's
image work would understate it.

A directory the walk cannot read is refused too, for the same reason. The tree
is walked explicitly rather than with `Path.glob`, which swallows a
`PermissionError` and returns the scenarios it could reach: a tree with one
unreadable branch would then report a complete measurement of an incomplete
list, and nothing downstream could tell that from a tree that genuinely holds
fewer scenarios. Publishing the report has its own boundary for the same
reason: a summary file that cannot be created or written raises
`ReportPublicationError`, so the step fails naming the path rather than with a
traceback, and the measurement itself is reported as having succeeded, because
it did.

Two narrower failures cross the same boundaries and are translated there too.
Podman's output is decoded as UTF-8 inside `subprocess.run`, so a child writing
a malformed byte raises `UnicodeDecodeError` before any handler around the call
can see it, and that is a `ValueError` rather than an `OSError`, so none of
them would have caught it. And the walk's own error handler covers a directory
it cannot enter but not the `is_file` on each candidate inside one it can: that
stat returns `False` for a missing path and re-raises `EACCES`. Both now become
the error each module documents, and each has a test that fails when the
translation is removed.

The measurement was taken over two runs on `ubicloud-standard-2`, and no cache
was added.

| Run         | Rocky 10 | Rocky 10 ubi-init | Total pull | Store     |
| ----------- | -------- | ----------------- | ---------- | --------- |
| 35007083956 | 4.3 s    | 6.6 s             | 11.0 s     | 518.0 MiB |
| 35079162236 | 4.8 s    | 8.5 s             | 13.3 s     | 518.0 MiB |

Around twelve seconds is the whole of what a cache could save, and it is spent
once per run rather than once per scenario. Against that, an archive of the
store is half a gibibyte: it is written on every save, downloaded and imported
on every restore, and it occupies the volume twice while `podman load` reads
it, on the shape whose binding constraint is free disk, which never rose above
5.6 GiB during the runs measured for the migration. A restore would have to
move and import half a gibibyte in under twelve seconds merely to break even.

The estate's rule is that a cache costing more runner time than the work it
avoids is removed, so this one is not added. The measurement stays. It is the
evidence for the decision, it costs the seconds it reports, and it is what
would show the decision changing if the images grew, the registry slowed, or a
scenario introduced a third image.

### Nothing in CI is built from source

No tool is built from source in CI. The install and smoke-step assertions live
in `tests/makeutil_contract.py`, called from
`tests/test_makeutil_ci_contract.py`; bump the pinned action reference there
and in the workflows together. Makeutil was the one exception until it
published prebuilt release binaries; the workflow now installs it with the
shared `install-makeutil` action, pinned by commit, and follows it with a
`Verify makeutil` step that requires the binary's version to equal the version
the action reports and a complete parse of the `Makefile`. The contracts assert
that no `cargo install` line remains anywhere in CI, that the action reference
is the pinned one with no `run` or `with` key, that the from-source variables
are gone, and that the smoke step directly follows the install. It collects
every non-option token from a `cargo install` line and compares it exactly,
because skipping by token shape would let `cargo install --version X <crate>`
through and a prefix comparison would conflate a crate with its neighbour.

The install action's `result` output (`installed` or `cached`) is the only
signal of which path ran, so the `lint-test` job's `Record cache observations`
step prints it. That step runs under `if: always()`, so a failed job still
reports it. It maps `MAKEUTIL_RESULT` from
`${{ steps.makeutil.outputs.result }}` and prints it with this command:

```bash
printf -- "- makeutil result: \`%s\`\n" "${MAKEUTIL_RESULT:-unset}"
```

`assert_result_observed` in `tests/makeutil_contract.py` pins all three. It
compares the step's executed lines to the complete expected command sequence,
not to one line of it, so wrapping the `printf` in `if false`, placing it after
`exit 0`, or defining it in an uncalled function fails the contract. Changing
the summary therefore means updating the expected sequence in that helper.

### Molecule scenario selection

A pull request runs only the scenarios its change can affect; the decision is
recorded in [ADR 0026](adrs/adr-0026-molecule-scenario-selection.md). The
`select` job in `.github/workflows/molecule.yml` runs
`scripts/molecule_scenario_selector.py` first, always succeeds, and writes the
reason to the job summary. The gate job runs
`make test-podman MOLECULE_SCENARIO_TARGETS="..."` with the selected targets.
It is skipped only when `mode` is not `all` and `count` is `0`; a fallback to
the whole suite reports `mode=all` with a count of `0` and must still run.

**What the comparison is against.** The selector diffs the pull request's head
with the merge base it shares with its base branch, never with the previous
push. A documentation commit on top of a role commit therefore still selects
that role's scenarios, so cancelling the older run when the new push arrives
cannot leave a role change untested.

**Where the graph comes from.** Nothing is listed by hand.
`scripts/molecule_selection_graph.py` reads the `MOLECULE_SCENARIO_TARGETS`
list and each target's recipe (role directory, scenario name, pytest files),
then follows what the scenario's files name: roles through `include_role`,
`import_role`, `roles:`, `role:` and `meta` dependencies, transitively; the
repository's own modules and filter plugins by name, with the `module_utils`
their imports reach; repository paths a file mentions; sibling scenarios a
scenario file points at; and the tests a recipe runs with their local imports,
`tests/conftest.py` and the pytest configuration. `make` is not asked to
resolve templated role names, so a role named by a template adds nothing
(`MOLECULE_PROJECT_DIRECTORY` is the role under test and is already owned).
`scripts/molecule_scenario_selector.py --graph` prints the table of each role
and the scenarios that reach it. A file the graph cannot read, decode or parse
(for example invalid YAML in a scenario's tree) is an error that names the
file; the selector then runs the whole suite and the job summary gives the
reason.

**The layered Makefile.** The selector reads the public `Makefile` only, which
is the file a public checkout has. The `$(SITE_MOLECULE_SCENARIO_TARGETS)` hook
inside the list names the private layer's scenarios, which `Makefile` does not
define, so the graph skips any entry that begins with `$(`. A change to a
private scenario is therefore never selected by this job; the private
repository runs its own scenarios in the full suite (`mode=all`).

**Running the selector.** The selector imports PyYAML and needs Python 3.12. The
`select` job in `.github/workflows/molecule.yml` runs it under
`uv run --no-project --python 3.12 --with "pyyaml==6.0.3"`. Run the same
command locally from the repository root:

```bash
uv run --no-project --python 3.12 --with "pyyaml==6.0.3" \
  python scripts/molecule_scenario_selector.py --graph
```

Drop `--graph` and pass `--event`, `--base-sha` and `--head-sha` to select
scenarios for a change set.

**What runs.** `scripts/molecule_selection_policy.py` classifies every changed
path, deletions included:

1. Shared infrastructure runs everything: the `Makefile`, the Molecule
   workflow, composite actions, `scripts/` (not `scripts/tests/`), `tools/`,
   `ansible.cfg`, `requirements.yml` and the interpreter pins. A `Makefile`
   change counts only if the dry run (`make -n`, with the instance suffix
   pinned) of `test-podman` and every scenario and cleanup target differs
   between the merge base and the head, so editing a lint list selects nothing.
2. A path the graph claims selects the scenarios that own it.
3. Documentation, `tests/` not run by a recipe, other workflows, spelling
   configuration, production-only playbooks and inventory, `python/`, and roles
   or plugins no scenario reaches select nothing.
4. Anything else is unrecognized and selects every scenario, as does an
   unreadable graph or diff. So does a path in a role under test that no
   scenario claims, such as the last file of a deleted directory.

Pushes to `main` and manual dispatches always run the full suite, which is what
catches a graph miss. (A weekly schedule is deliberately absent: the profiling
contract forbids a scheduled Molecule trigger, and every merge already runs the
suite.) The contract test `test_every_real_scenario_target_is_in_the_graph` in
`scripts/tests/test_molecule_selection_graph.py` fails if a
`molecule-scenario-*` target exists that the graph does not cover, or if its
scenario directory is missing.

**Known limits.** The image pull step still pulls every scenario's images, and
the profile and fingerprint steps read whatever logs exist, so a subset run
reports fewer scenarios than the suite. A module reached only through a
templated name is invisible to the graph; add a literal use or a recipe test if
a scenario depends on one.

### Profiling Molecule scenarios

The profile serialization helper converts parsed readings to the retained CI
JSON shape. Reuse it for JSON reporting adapters so their representation
remains consistent; parsing and timing calculations remain in their respective
modules.

`ci_evidence_reads.read_telemetry` decodes each JSONL line through
`molecule_telemetry_records` into a fixed `TelemetryRecord` shape. The
`ci_molecule_telemetry` selection functions operate on those records, and the
public `ci_molecule_profile.collect_gate_evidence` query retains the telemetry,
log-read and directory-listing statuses beside its scenario readings. Keep
those statuses when consuming partial evidence; an empty reading tuple alone
cannot distinguish an absent file from one that was unreadable or unproven.

Every scenario enables `ansible.posix.profile_tasks` through its
`provisioner.config_options`, so each retained log carries a timing line per
task and a `TASKS RECAP` block. The callback is set in the scenario
configuration rather than in `ansible.cfg`, because Molecule builds its own
configuration for a disposable run and would not read the site file, and an
environment variable would be inherited by the tests the roles invoke.
`ansible.posix` is pinned in `ansible/requirements.yml`. The gate's toolchain
record reads installed collection manifests in the effective collection search
order, and the fingerprint publishes those measured `collection_versions`
beside the requested `collection_pins`. The callback *is* that collection's
plugin, so two runs that resolved different versions measured with different
instruments. Every recorded collection is named in `collection_versions`, and
one whose installed version is absent or unreadable reads `unavailable`; the
requested pin never substitutes for it. A copy the record cannot examine is not
treated as absent, so a later copy on the search path cannot stand in for it
either.

The shared `ci_molecule_telemetry.run_records` query selects one identity and
its latest scheduler lifecycle for both the profile reader and scenario
inventory. It preserves the existing no-trace and no-lifecycle fixture
fallbacks. Profile readings and scenario telemetry are domain records; JSON
field dictionaries do not cross into the report or inventory modules.

The manifest-only query `molecule_collection_record.read_collection_version`
shares the existing collection-root and manifest validation with the Podman
provenance recorder. Its private `_manifest_version_value` helper extracts only
the decoded JSON field and stays local because no other consumer needs that
representation. The query reads the fixed `RECORDED_COLLECTIONS` allowlist into
`toolchain.json`; it does not configure Ansible's loader or retain search-path
directories. The fingerprint accepts only those collection names from that
record. A source checkout without a manifest shadows later copies, so its
version remains unavailable rather than borrowing a later installed version.

Four durations are recorded because they answer four questions:

- **Task duration.** The callback's per-task line: the only figure that names a
  task, and the first to reach for.
- **Action elapsed.** The cumulative elapsed value on the callback's last
  timestamp line in the action. A partial reading reports how far the action
  got, so it is not a measure of a finished action.
- **Scenario process.** The wall time the scheduler held one scenario, from its
  telemetry, including the create, destroy and cleanup around the play.
- **Run duration.** The scheduler's elapsed time for the whole gate.

The profile's JSON carries all four; the Markdown summary prints task, scenario
process and run duration.

**Concurrent scenario durations must never be added up and called wall-clock
time.** With several workers admitted at once, the sum of scenario process
times approaches the worker bound multiplied by the wall time they took, and is
not what any runner was billed for. The summary prints that sum beside the run
duration and labels it "scheduled scenario work". Only the run duration answers
"how long did the gate take".

The callback's output and the reporting step's duration are measured directly
and retained; the callback's own runtime cost is not resolved by them, and
[the bounded-scheduling ADR](adrs/adr-0019-bounded-molecule-scenario-scheduling.md)
records why. Do not describe a change as a saving unless it is measured
against a comparable run.

#### Reading and comparing a run

The workflow's "Summarize Molecule profiling" step runs `make molecule-profile`
after the gate and before the upload under `if: always()`, so the output
reaches the run summary and the retained logs whatever the outcome. The
scenario logs are the evidence; the summary is a view of them, and it names the
durations it could not measure rather than reporting them as zero.

The gate and reporting targets need the same directory and run suffix, because
`MOLECULE_LOG_DIRECTORY` defaults to a path ending in the Make process id, so a
bare `make molecule-profile` computes a fresh directory and run identity:

```bash
RUN_SUFFIX=local-$(date +%s)-$$
export MOLECULE_INSTANCE_SUFFIX="$RUN_SUFFIX"
export MOLECULE_LOG_DIRECTORY="/tmp/molecule-logs/$RUN_SUFFIX"
make test-podman
make molecule-profile
```

Export the two coordinates once instead of passing them to each target. The
gate re-invokes `make molecule`, and the scheduler re-invokes Make once per
scenario, so an exported value reaches every child without another chance to
diverge. A command-line `MOLECULE_INSTANCE_SUFFIX` is also supported and names
the run in the same way; the scheduler derives each worker's suffix from
whichever value the entry Make resolved. It passes that derived suffix, and the
marker saying the scheduler owns the scenario's cleanup, as assignments on the
child Make's own command line, where they outrank any inherited `MAKEFLAGS`
copy. `MOLECULE_EPHEMERAL_DIRECTORY` is not a run identity: the scheduler owns
one directory per worker. `make molecule` and `make test-podman` therefore
refuse a command-line value, including one inherited through `MAKEFLAGS`, at
parse time, and so does a private target the scheduler marked as its own. Leave
it unset and let the scheduler choose each worker's state.

The recipes also interpolate the run identity into shell text, so the Makefile
accepts only the characters the scheduler can emit: letters, digits, `.`, `_`
and `-`. Any other value, such as a quote, a semicolon, whitespace, a newline
or make syntax, is refused at parse time by an error that names the variable,
before a recipe line is expanded or a child shell starts. The identity also
names a directory under the retained-log root, so the bare components `.` and
`..` are refused for the same reason, even though they use permitted
characters. An empty value stays supported, and the check constrains characters
only, never length. The 40-character bound applies to the suffix
`scenario_suffix` derives for each worker, which truncates and digests a longer
identity; the supplied value itself also names the log directory and each
worker's container, so callers are told to keep it short. A value carrying
`$(shell ...)` cannot run while `make` parses, because the Makefile rewrites a
command-line assignment as a simply expanded variable above its first
`$(shell ...)` call, and the check removes the permitted characters with make's
own string functions instead of expanding the value. The check avoids a shell
probe deliberately: GNU Make 4.3 does not pass an `override` variable to
`$(shell ...)` even when it is exported, so a probe there reads an empty value
and accepts anything.

The scheduler's bounded telemetry reaches that file through
`molecule_scenario_telemetry_retention.retaining_telemetry`, composed in
`molecule_scenario_adapters`. `FanOutTelemetry` sends each event to the
existing standard-error stream and to a `TelemetryFileSink`, which appends and
flushes one line at a time. `open_telemetry_sink` creates the directory and
opens the file; if it cannot, it reports one bounded diagnostic and the run
keeps only the stream. `retaining_telemetry` and `production_runtime` are
context managers, so the runner's `main` holds the file open for exactly one
run and closes it however the run ends; a failed close reports one bounded
diagnostic rather than raising. The sink also fails soft: after a failed write
it emits one bounded diagnostic that names the file rather than its path, then
stops writing, so retention can neither change a gate's exit status nor flood
the log. Every diagnostic and reported record is itself written fail-soft,
because standard error can fail too. Both reporting targets run locally as
shown above: each uses `uv run --no-project` with `PYTHON_VERSION`, and
`make molecule-fingerprint` adds the pinned `PYYAML_VERSION` for the image
inventory, so neither needs the Molecule toolchain installed.

The scheduler itself runs the same way. `MOLECULE_SCHEDULER_PYTHON` defaults to
`uv run --no-project --python $(PYTHON_VERSION)`, Python 3.12 by default, which
uv provides when the host lacks it, because the scheduler scripts use Python
3.12 syntax. Overriding `MOLECULE_SCHEDULER_PYTHON` replaces that interpreter
command. The host `python3` still runs `scripts/molecule_toolchain_report.py`,
which has to describe the toolchain from outside it.

The scheduler appends to `scheduler-telemetry.jsonl` while each scenario log is
truncated, so a reused `LOG_DIR` holds several runs' telemetry beside only the
latest run's logs. `make molecule-profile` therefore reads only the records
carrying `MOLECULE_INSTANCE_SUFFIX`, which must be supplied consistently to
both commands even when the directory is named after it. Generate a fresh
suffix for each run, and give concurrent runs distinct suffixes: interleaved
records with the same identity cannot identify which process wrote them. Direct
invocation of `ci_molecule_profile.py` without `--run-suffix` can infer the
identity from the directory name; the Make target always passes its resolved
suffix explicitly.

The reader selects the latest scheduler run lifecycle carrying the requested
suffix, so a sequential rerun using the same suffix cannot inherit earlier
scenario membership, outcomes or durations. The fingerprint selects its
scenario inventory with the same suffix and lifecycle selector, falling back to
the directory name only when the suffix is unset. Handwritten fixtures without
scheduler lifecycle markers keep their matching records.

A matching scenario start or finish record establishes log membership because
the scheduler opens and truncates the log before emitting either. A scenario
whose log is missing remains visible with its recorded outcome and process
duration, but no task timings. Old logs without matching current-run records
are excluded from totals and rankings. A record with no `trace` at all is read
only when the file carries no trace anywhere, which preserves handwritten
fixtures and runs from before the field existed. Such wholly traceless evidence
keeps the legacy log fallback when its records are readable and complete. An
absent telemetry file also permits that fallback: the scheduler may have
stopped before writing it. An unreadable or undecodable file supplies no
scenario readings because its provenance cannot be established. Likewise, a
line that is not a scheduler record -- malformed JSON, or an object without the
`event` and `operation` every record carries -- makes the file unproven unless
the file also holds a traced record of the selected run, and an unproven file
supplies no readings either. A trace that belongs only to another run does not
count. A malformed trailing line beside the selected run's traced records is an
interrupted final write: it is ignored, and the complete records remain usable.
A traced file with no established matching run identity supplies no scenario
readings rather than attributing old tasks to it.

The evidence names which of these cases applied, so an empty result is never
ambiguous. `profile.json` records `telemetry` as `read`, `absent`, `unreadable`
or `unproven`, and lists in `unreadable_logs` every scenario whose log exists
but could not be read; such a scenario keeps its telemetry outcome and process
duration without task timings. `log_directory_listed` is false when the
directory itself could not be listed, in which case no log was read at all.
`make molecule-profile` lists each read failure under "Evidence that could not
be read" in the summary it publishes, prints the same list as `warning:` lines
on standard error, and still exits zero. An absent telemetry file produces no
warning, because it is a fact about the run rather than a reporting failure.

To compare two runs:

1. Check the "Molecule environment fingerprint" of each. Read the **executed**
   versions, not the pins: `ansible_core_version`, `python_version`,
   `executed_harness` and `collection_versions` are what ran, while
   `ansible_core_pin`, `python_version_pin` and `collection_pins` are what was
   asked for -- the `ansible-core` pin from the locked `tools/molecule`
   project, the interpreter from the job, the collections from
   `ansible/requirements.yml` -- and installed versions can differ. Executed
   versions come only from the gate's own record: one it did not record reads
   `unavailable`, because the reporting process cannot say what the scenarios
   ran. Then compare `runner_class`, `processor_count` and the `MOLECULE_JOBS`
   bound. If any of these or any executed version differs, the timings are
   incomparable and the comparison stops. `commit` is expected to differ,
   because it identifies the change being measured; record it rather than
   requiring it to match. An `unavailable` required fact in either fingerprint
   means comparability has not been established, even when both runs carry the
   same sentinel.
2. Confirm `scenario_inventory` and `scenario_images` agree. Then compare the
   `id` for every entry in `scenario_image_identities`; matching tags alone do
   not establish the same image contents. A missing ID or a different ID means
   comparability has not been established. Compare registry digests where both
   runs provide them; differing digests need investigation before comparison. A
   run that scheduled a different ordered scenario list, or used different
   image contents, measured a different workload whatever its durations say.
3. Compare the run duration, then per-scenario timings, then slowest tasks.
   Absolute durations and deltas are the evidence; a percentage alone does not
   say whether a change was inside the noise.
4. Treat a cache miss as a confounder: a cold run pays the collection install
   and image pull, so a cold run is comparable only with another cold run.
5. Use several observations. Scheduled scenario work varies by several minutes
   between runs of the same revision, so a single pair cannot separate a real
   change from that spread; report the sample count and the range.

The baseline for issue #287 is run 38567421352: 23 scenarios at a worker bound
of two on `ubicloud-standard-2`. CI's default bound has since become four, and
this baseline also predates `scenario-image-identities.json`, so no later run
can satisfy the image-ID comparison against it, whatever its worker bound. Take
a new baseline with image identities at the chosen bound. It executed
`ansible-core` 2.21.5 against a 2.20.5 pin, `molecule` 26.10.0,
`molecule-plugins` 26.10.12 and `containers.podman` 1.20.1, on Python 3.12.15
against a 3.12 pin, under Podman 4.9.3 rootless with the overlay driver. Its
run duration was 2,542.849 s and its retained logs 237,884 bytes.

A run that failed part-way is still evidence: the summary marks the truncated
scenario, keeps the tasks that finished, and names the run duration as
unavailable rather than zero. Read its limitations section before concluding.

#### The run-to-run spread is large

Measure it before attributing a difference to a change. Two ordinary required
runs over the same 23-scenario inventory at a worker bound of two differed by
730 seconds of scenario step time, with 22 of 23 scenarios slower in the later
run — the signature of runner or network drift rather than of any change in the
repository. A single before-and-after pair cannot resolve a difference smaller
than several minutes. Report absolute durations, the sample count and the
spread; the readings and run identifiers are in
[the bounded-scheduling ADR](adrs/adr-0019-bounded-molecule-scenario-scheduling.md).

#### Measured example: batched Git attribute observation

Issue #374 replaced one scenario task that started a Git process per case with
one module call per pass, and it is a worked example of the method above. The
`mcp-cli` scenario's Weave verification used to loop `git check-attr` over 16
cases through `ansible.builtin.command`, so the converge and idempotence passes
together started 32 module invocations and 32 Git processes. It now makes one
`df12.agent_configs.git_attribute_info` call per pass, which starts one
`git check-attr --stdin -z` process per repository and attribute vector and one
`git rev-parse --show-toplevel` validation process per repository, so the same
16 cases cost two module invocations and twelve Git processes. The expected
values stay in the scenario play, which asserts all 16 results on both passes.

| Measure                                     | Baseline    | Candidate  | Difference  |
| ------------------------------------------- | ----------- | ---------- | ----------- |
| Observation and assertion, converge pass    | 44.52 s     | 1.775 s    | -42.745 s   |
| Observation and assertion, idempotence pass | 55.22 s     | 2.994 s    | -52.226 s   |
| Module invocations, both passes             | 32          | 2          | -30         |
| Git processes, both passes                  | 32          | 12         | -20         |
| `mcp-cli` scenario process                  | 1432.959 s  | 932.178 s  | -500.781 s  |
| Scheduled scenario work                     | 12729.077 s | 9658.286 s | -3070.791 s |
| Run duration                                | 3687.965 s  | 3231.311 s | -456.654 s  |

The baseline is run 42996398669 at `970e038c`, the candidate run 43332421027 at
`be079d5c`. Their fingerprints agree on every fact the comparison requires:
`ubicloud-standard-2` with two processors, a worker bound of four, the same 26
scenarios in the same ordered inventory, identical scenario image IDs,
`ansible-core` 2.20.5, `molecule` 26.9.0, `molecule-plugins` 26.9.28,
`containers.podman` 1.20.1 and Python 3.12.16; only `commit` and `run_id`
differ. The two count rows are structural, read from the play, and do not
depend on timing.

The first two rows are the direct evidence. In the candidate the observation
task itself took 0.095 s and 0.035 s, and the separate assertion over all 16
cases took 1.680 s and 2.959 s; the baseline's single looped task observed and
asserted each case in turn, so the rows add the candidate's two tasks and
compare them with the baseline's one. Task durations are the `profile_tasks`
lines in `molecule-scenario-mcp-cli-rocky10.log`; the aggregate rows are from
`profile.json`.

The last three rows are what the gate is billed for, and they are confounded.
Between the two commits, unrelated work merged to `main`, so the scenarios
themselves were not identical: the candidate run installed a different
repository state, not merely a different observer. Runner drift runs in the
same direction: the baseline's converge play had already spent 69 s more than
the candidate's before either reached the observation task. The recorded spread
for 23 scenarios is 730 s, which exceeds the run-duration difference here. Do
not read the aggregate rows as the measure of this change; they are reported
because the gate's cost is what they record, and they are consistent with the
task-scoped rows rather than proof of them.

Issue #374 named run 42980265207. That is the `pull_request` run for PR #360,
and its fingerprint records the synthetic merge commit
`460c005c528d7477a0a9abac49faf9def8136955` that the workflow checked out, not
the branch head. The table uses the `push` run at `970e038c` because that is
the squashed commit of PR #360, which the named run could not record before it
existed. The substitution still compares the same code: the merge commit's tree
is `4191277580499421e6c7b0812728633218467bea`, identical to the tree of
`970e038c`, and the two fingerprints agree on every recorded fact except
`commit` and `run_id`, including the 26-scenario inventory and both image
identities. The named run's observation tasks took 44.704 s and 62.441 s across
the two passes, against 44.52 s and 55.22 s in the run used here, which is
run-to-run drift rather than a different observation. Its aggregate rows move
the other way again (`mcp-cli` process 1474.044 s, scheduled scenario work
12215.297 s, run 3513.568 s) and are excluded from the evidence for the reason
already given.

One baseline observation and two candidate observations were taken; the second
candidate, a replicate of the first, is run 43343496710 at `223d1b18`. Its
invocation and process counts are identical, because they are properties of the
play. Its observation and assertion tasks took 3.568 s and 3.200 s across the
two passes, against 1.775 s and 2.994 s in the first candidate run and 44.52 s
and 55.22 s in the baseline, so the task-scoped saving reproduces across runs.
Its aggregate rows move the other way: the `mcp-cli` scenario process took
1277.791 s, scheduled scenario work 12572.327 s and the run 4192.351 s, against
3231.311 s for the run in the first candidate. That is the confound described
above, not a regression in this change, and it is why the aggregate rows are
not offered as evidence.

#### Measured example: batched RPM package verification

Issue #375 replaced the packages scenario's per-name `rpm -q` loop with one
`ansible.builtin.package_facts` observation and measures the same way. The
baseline verify play queried 23 names through one looped
`ansible.builtin.command` task, so it made 23 remote module invocations and
cost 74.125 s. The candidate makes one observation of every installed RPM and
stages four assertions over the registered result, so the same check costs one
module invocation.

| Measure                                | Baseline    | Candidate   | Difference |
| -------------------------------------- | ----------- | ----------- | ---------- |
| Observation and assertion, verify play | 74.169 s    | 6.399 s     | -67.770 s  |
| Verify play, every task                | 77.456 s    | 9.829 s     | -67.627 s  |
| Remote module invocations, verify play | 23          | 1           | -22        |
| Prepare play                           | 59.238 s    | 72.079 s    | +12.841 s  |
| `packages` scenario process            | 483.661 s   | 499.234 s   | +15.573 s  |
| Scheduled scenario work                | 12215.297 s | 13080.798 s | +865.501 s |
| Run duration                           | 3513.568 s  | 4513.186 s  | +999.618 s |
| Molecule job span                      | 3581 s      | 4583 s      | +1002 s    |
| Gate span                              | 3518 s      | 4520 s      | +1002 s    |

The baseline is run 42980265207 for PR #360, whose fingerprint commit
`460c005c` is the synthetic `refs/pull/360/merge` commit whose tree equals
`970e038c`'s. The candidate is run 43602504725 for PR #418, whose fingerprint
commit `c1cbc877` is the synthetic `refs/pull/418/merge` commit whose second
parent is head `3ee9d1e6`. Their fingerprints agree on every fact the
comparison requires: `ubicloud-standard-2` with two processors, a worker bound
of four, the same 26 scenarios in the same ordered inventory, identical
scenario image IDs and digests, `ansible-core` 2.20.5, `molecule` 26.9.0,
`molecule-plugins` 26.9.28, `containers.podman` 1.20.1 and Python 3.12.16; only
`commit` and `run_id` differ. The invocation row is structural, read from the
play, and does not depend on timing.

Both runs used `quay.io/rockylinux/rockylinux:10` (image ID
`0b5329d806d053ad65ab6b21fc3e49f1025e970cd826547a01a93b3ce9012796`, digest
`sha256:827d37bc128288ccf160ee318bb3cb92d591164cb217e92f8bc61e3982ae1834`) and
`quay.io/rockylinux/rockylinux:10-ubi-init` (image ID
`5ac8627f7f19e875496fc2bca46ac6f328c6dff4f09bc30eca2c64b6ea3635db`, digest
`sha256:16c74e270bd761f32becce036b71b8e361aab5223146f87ddc8c410756bd86fe`), as
recorded in each run's `environment-fingerprint.json`. The job spans were 3581
s and 4583 s, from 07:33:04 to 08:32:45 UTC and from 14:00:33 to 15:16:56 UTC.
The gate clock the workflow brackets around the scenario run measured 3518 s
and 4520 s; the profile's own run clock measured 3513.568 s and 4513.186 s. One
run was sampled on each side, so the table claims no run-to-run range: the
invocation row is structural, the task-scoped rows measure the same work
directly, and the aggregate rows are billed cost under the confounds described
below.

The ordered inventory, identical in both fingerprints, was:

```text
molecule-scenario-packages-rocky10
molecule-scenario-system-rocky10
molecule-scenario-shellcheck-rocky10
molecule-scenario-shellcheck-rocky10-link
molecule-scenario-infra-tools-rocky10
molecule-scenario-infra-tools-rocky10-update
molecule-scenario-user-rocky10
molecule-scenario-bash-completion-rocky10
molecule-scenario-sccache-user-rocky10
molecule-scenario-agent-tools-rocky10
molecule-scenario-agent-tools-rocky10-codegraph-daemon
molecule-scenario-agent-tools-playwright-migration-rocky10
molecule-scenario-uv-tools-rocky10
molecule-scenario-node-packages-rocky10
molecule-scenario-mcp-cli-rocky10
molecule-scenario-paths-rocky10
molecule-scenario-rustup-rocky10
molecule-scenario-rust-crates-rocky10
molecule-scenario-dafny-rocky10
molecule-scenario-dafny-rocky10-update
molecule-scenario-coderabbit-cli-rocky10
molecule-scenario-cursor-cli-rocky10
molecule-scenario-deepseek-tui-rocky10
molecule-scenario-goose-rocky10
molecule-scenario-guildmaster-rocky10
molecule-scenario-admission-rocky10
```

The first row is the direct evidence. In the baseline the looped query took
74.125 s and the count assertion over its results took 0.044 s. In the
candidate the observation took 5.410 s and the four staged assertions took
0.109 s, 0.124 s, 0.581 s and 0.175 s, so the row adds the tasks that observe
and assert and compares like with like. Task durations are the `profile_tasks`
lines in `molecule-scenario-packages-rocky10.log`; the aggregate rows are from
`profile.json` and `scheduler-telemetry.jsonl`.

The second row is the whole verify play: 77.456 s against 9.829 s, with the
rpminspect stat and assertion unchanged in both. The candidate's play reports
`ok=7 changed=0`, keeps the `All 23 requested DNF tools are installed` success
message, and emits no per-item lines, so the work is batched rather than merely
faster.

The prepare row is the price of the observation. `python3-rpm` is installed with
`sudo` in the one DNF transaction the scenario already ran (25.759 s against
19.327 s), and the `import rpm` probe and its assertion cost 3.052 s and 0.043
s. That prerequisite is bought once per scenario and is what lets a single
observation replace 23 queries.

The last five rows are confounded and are not offered as evidence. Between the
two commits, unrelated work merged to `main`, so the scenarios themselves
differ. Package-manager throughput differed too: the candidate's
`Install system packages (RPM)` task took 304.547 s against 244.767 s for the
same transaction, 59.780 s slower. The converge play as a whole grew by 56.090
s and the prepare play by 12.841 s, which together exceed the 67.627 s the
verify play saved, so the scenario's process time rose by 15.573 s despite this
change. The rows are reported because the aggregate cost is what the gate bills.

### Running the Molecule lane locally

The hosted Molecule lane runs the same target a contributor runs:

```bash
make test-podman
```

The lane pins `MOLECULE_DRIVER=podman` and gives `MOLECULE_INSTANCE_SUFFIX` a
run-scoped value so concurrent runs cannot collide. Locally the Makefile
generates a bounded user, branch and process suffix instead. `MOLECULE_JOBS`
defaults locally to `max(2, min(10, nproc // 3))`: a 24-CPU host uses eight
workers and a 32-CPU host uses ten. CI sets its own default of four workers,
while a sizing dispatch can override that value. Set `MOLECULE_JOBS=1` for
serial diagnosis.

Rootless Podman is verified explicitly before the scenarios start. The Ubicloud
image is generated from GitHub's `actions/runner-images` templates but is not
identical to a GitHub-hosted image, and an hour is a long time to spend
discovering that the driver was unavailable. Scenario logs are uploaded as an
artefact whatever the outcome. A developer host keeps the connection plugin's
own mount-detection default, because the decision recorded below is scoped to
the measured CI arrangement and nothing here sets
`ANSIBLE_PODMAN_MOUNT_DETECTION`.

### Podman mount detection

The `containers.podman` connection plugin has a mount fast path: before
transferring a file it tries `podman mount`, and if that returns a directory it
copies through the filesystem instead of invoking `podman cp`. The plugin
re-probes on every connection while the mount point is unset, because
`_setup_mount_point()` records only success, and `ignore_mount_errors` defaults
to `true`, so failures are silent unless Ansible runs at `-vvv`.

**The lane leaves this fast path enabled, and issue #288's measurement is the
reason.** On the measured runner it never works — but the cost of that is not
worth a configuration change, and the evidence is recorded here so the question
is not reopened on a hunch.

*Runtime and storage conditions.* The measured runner is `ubicloud-standard-2`,
running Podman 4.9.3 with the `overlay` store, rootless, with the client local
rather than remote, and the Ansible process outside any container user
namespace. Rootless Podman outside `podman unshare` refuses `podman mount` with
exit 125, so total failure is the expected behaviour there rather than a
symptom of a broken runner.

*What was counted.* The measurement armed a `podman` shim on `PATH` that
appended one JSON line per invocation to a trace file, naming the subcommand,
the direction of a `cp`, the exit status, the elapsed time and the scenario
suffix, and nothing else. Baseline run `38167521158` (headSha `bff05552`)
produced 22,512 records over a 3,100.2s gate span:

| Quantity                        | Baseline `38167521158` |
| ------------------------------- | ---------------------- |
| `mount` probes                  | 3,239                  |
| `mount` probes that failed      | 3,239 — all of them    |
| `mount` probes that worked      | 0                      |
| `cp` transfers into a container | 3,239                  |
| Failed-probe time               | 84.1s (26.0ms each)    |
| `cp` time                       | 501.1s (154.7ms each)  |

Every transfer pays exactly one doomed probe, and the `podman cp` fallback is
what moves the data. The mechanical half of the hypothesis is confirmed.

*Why the setting is still not disabled.* The tolerance was that the
failed-probe time must exceed the gate's own run-to-run variance before the
configuration changes. Across 44 successful pull-request runs of this workflow,
whole-run times span 2,498s to 4,600s — a 2,102s range, mean 3,425s, standard
deviation 515s. The 84.1s of failed probes is 0.16 standard deviations, or 4.0%
of that range. Spread across the two workers in the balancer's own units that
would be about 42s of makespan, but that is an arithmetic estimate from a
balanced-worker model, not a measured saving and not a best-case bound: no run
here isolates it, and the per-worker figure assumes the probes distribute as
evenly as the scenarios do. A second baseline run, `38172149798` (headSha
`39785cb5`), reproduced the counts independently — 3,241 of 3,241 probes
failed, exactly 1:1 with as many `cp` calls — and spent 111.4s on its probes,
0.22 standard deviations. Its gate span was 3,670.3s against the first
baseline's 3,100.2s, which is the same 18.4% swing the 44-run history reports
between runs of an effectively unchanged tree. A saving smaller than the
ordinary variation between two runs of the same commit cannot be demonstrated
without far more measurement than it could repay, so
`ANSIBLE_PODMAN_MOUNT_DETECTION` stays unset and the plugin keeps its default.
Two further runs with the trace disarmed, `38182142284` (headSha `c7edeecd`) and
`38186671240` (headSha `f0f6ee65`), are discussed under the apparatus note
below.

The measurement's own apparatus makes the same point from the other side. With
`PODMAN_TRACE_ENABLED: "false"` the spans were 3,930.6s and 2,640.2s, against
3,100.2s and 3,670.3s with it armed. The first untraced run alone would have
suggested removing the trace made the lane slower — it was the slowest of
three. It is one of four, and the two untraced runs straddle the traced pair on
both sides: a 1,290.4s spread between two runs of the *same* configuration,
with both traced spans inside it. The untraced mean is 99.9s below the traced
mean: the direction is consistent with trace overhead, but the sample does not
establish its magnitude, and 99.9s is only 7.7% of that spread besides. A
spread that wide absorbs both the probe cost (6.5%–8.6% of it) and the trace's
own overhead, so neither is resolvable here. Do not read the trace-off numbers
as evidence that the probes are cheap; they are evidence that this gate cannot
resolve a difference this size. The verdict rests on the 44-run history above.

*Scope of the decision, had it gone the other way, and what stays true.* No
`molecule.yml`, `Makefile`, inventory, role task or `ansible/requirements.yml`
carries the setting, and `ignore_mount_errors` is unchanged at its default:
copy failures still surface as they always did. The setting is deliberately not
applied for rootful Podman, for the VFS storage driver, for a remote service,
for the Docker driver override, for the fork-runner fallback, or on a developer
host, none of which were measured — the last of these is why the section above
records that a local run keeps the plugin's default. Any future measurement of
this path must also account for its own apparatus: the trace shim costs about
6.8ms per call, so its 22,512 calls spent some 153s of worker time counting
84.1s of probes, and that overhead must be subtracted before a timing claim is
made.

*Rollback, or re-measuring.* Two levers, either of which restores the default
on its own. To restore the plugin's default for a diagnosis, set a job-level
`ANSIBLE_PODMAN_MOUNT_DETECTION=true`; the plugin reads the variable directly,
so an explicit value always wins. Or undo the change itself — the decision
policy is only ever written out when the runtime probe is passed
`--report-environment`, which the workflow deliberately does not pass, so a
branch that adopted the setting would revert by dropping that argument (or the
step that carries it) and the plugin's default returns with no other edit. To
collect fresh evidence, set `PODMAN_TRACE_ENABLED: "true"` in the workflow's
job environment — the trace is off by default because of its per-call cost —
and the wrapper is prepended to `PATH` and every `podman` call is counted
again. Task-level timings are not reported here because they depend on site
issue 287, and the runtime record this measurement wrote is intended to merge
into the toolchain manifest from site issue 286 when that lands.

### The Molecule toolchain

The lane's Python environment is committed, not resolved on the fly. The
Makefile used to launch each scenario through `uv run --with` with an unpinned
requirement string, so the environment a scenario ran in was whatever the index
held that morning and no file in the repository described it. The lane's setup
step had the same problem from the other side: it installed a pinned
`ansible-core` with `uv tool install`, and the scenarios then resolved their
own set on top. Two resolutions of the same tools means the version CI names is
not necessarily the version a scenario runs.

Two virtual projects now hold the intent and the resolved versions:

| Project              | Holds                                                   |
| -------------------- | ------------------------------------------------------- |
| `tools/molecule`     | `ansible-core==2.20.5`, Molecule and the driver plugins |
| `tools/molecule-bdd` | `ansible-core==2.18.6` and the controller/test set      |

Each is a `[tool.uv] package = false` manifest with a committed `uv.lock`.
Every entry point reaches its environment through `--locked --project <abs>`,
so uv refuses to run when the lock and the manifest disagree. `--frozen` would
read the lock without checking that it still describes the manifest, and
`--no-project` would resolve against whatever directory the recipe happens to
be in — for a scenario, the role under test. Both are asserted absent.

The Python interpreter comes from uv's managed set, declared as
`python-preference = "only-managed"` in each manifest. It belongs there rather
than in a `VAR=value` shell prefix on the runner: a prefix is exported to every
descendant, and these runners launch the test suites, whose children shell out
to uv themselves. A leaked `UV_PYTHON_PREFERENCE` makes uv refuse
`--managed-python`, which the Pylint tier passes explicitly.

#### Why two Core versions

`ansible-core` 2.20.5 runs the scenarios. 2.18.6 is the controller the
repository's local `make test` and `make typecheck` runs use, and
`tests/test_example_marker_role_harness.py` asserts
`ansible.release.__version__ == "2.18.6"` at run time, because the role harness
and the collection unit tests depend on that release's `validate_argument_spec`
diagnostics. One Python environment cannot hold both releases, and the pin is a
reviewed contract rather than an inherited default, so the difference is kept
rather than reconciled.

`make test` and `make typecheck` therefore run through `tools/molecule-bdd`,
the same resolution the pytest-bdd scenarios in the `bash_completion` scenario
observe. The tests and the live scenario that provokes them provably run the
same versions.

#### The driver extra

The Podman driver is the repository default and the only one CI exercises.
`tools/molecule` declares `podman` and `docker` as mutually exclusive extras
under `[tool.uv] conflicts`, and the Makefile selects one from
`MOLECULE_DRIVER`. Each plugin set claims the same driver entry point, so a
resolution holding both would make the selected driver depend on which wheel
won. The Docker arm resolves and installs but is not exercised by CI: no
workflow sets `MOLECULE_DRIVER=docker`, and the scenario images and assertions
are Rocky 10 / Podman specific. A driver outside the declared pair is refused
before uv starts, whether it is named as `MOLECULE_DRIVER` or as
`MOLECULE_TOOLCHAIN_EXTRA`, and the two must agree.

#### Resolving a fresh checkout

A clone needs no system-wide Molecule or Ansible. `uv` materializes both
resolutions from the committed locks:

```bash
uv sync --locked --project tools/molecule --python 3.12 --extra podman
uv sync --locked --project tools/molecule-bdd --python 3.12
```

`make test-podman` does this itself through `molecule-toolchain`, so the
commands above are only useful when materializing ahead of a run. The target
also verifies each lock against its manifest, probes both resolutions, and
records what it found. Run it on its own to see the result:

```bash
make molecule-toolchain
```

The summary is printed to standard output, so the fingerprint, the packages
count, the lock verdicts and the resolved-versions section all reach the
terminal without any further step. The journal and the summary file are also
written, defaulting under `$(MOLECULE_LOG_DIRECTORY)` — the same run-scoped
scratch directory the Molecule logs use — so nothing lands in the tree. CI
overrides both paths with the run's retained log directory, which is what its
artefact upload keeps.

One detail decides where a local journal lands: `MOLECULE_INSTANCE_SUFFIX`
includes the `make` process ID, so each invocation journals to a directory of
its own under `/tmp`, and an override that names a fixed path is the only way
to append to a journal across invocations:

```bash
MOLECULE_TOOLCHAIN_REPORT=/tmp/toolchain.jsonl make molecule-toolchain
MOLECULE_TOOLCHAIN_REPORT=/tmp/toolchain.jsonl \
  python3 scripts/molecule_toolchain_report.py summary
```

Both variables are read by the reporter rather than exported by the Makefile,
which is why the second invocation has to set the same path itself.

A probe records two readings per program, and they are separate evidence. One
is the absolute path `shutil.which` resolves from inside the locked
environment; the other is the banner the program prints when run with
`--version`. Recording both is what makes them checkable against each other: a
path resolving into the wrong environment is a fault the banner makes visible,
and a banner contradicting the resolution would be invisible if the path were
the only reading. The command the gate itself launches reports through the
trailing `--` argument instead, which is the strongest reading available
because it cannot drift from the command that runs.

`MOLECULE` and `ANSIBLE_GALAXY` default to those projects' tools rather than to
whatever `molecule` and `ansible-galaxy` the caller's `PATH` supplies. That
matters for the lane's setup step, which runs `molecule-dependencies` on its
own and no longer installs a Galaxy client beside it; a bare default there
would fail on a clean checkout with a command-not-found. Both variables stay
overridable, so a caller may still substitute its own command.

#### Changing a dependency

The manifest is the source of intent and the lock is the enforced resolution,
so both have to move together:

1. Edit `tools/<project>/pyproject.toml`.
2. Run `uv lock --project tools/<project>` and commit the regenerated
   `uv.lock` beside the manifest.

Ordinary test invocation never updates the lock: `--locked` fails a run whose
manifest has drifted instead of rewriting the resolution, and the Makefile uses
that form everywhere. A lock produced by an older uv is refused rather than
reinterpreted, because each manifest declares a `required-version` floor naming
the uv that wrote its lock.

#### Setup cost

Recorded so a later change can be compared against it. This is **not** a claim
that pinning shortened the suite: the expectation was that the gate costs about
the same, and that the resolution it used becomes inspectable rather than
implied. The figures below come from the ordinary required runs, with cold and
warm caches told apart. Step timings are the runner's own, to the second.

The two duration rows measure different things, and mixing them is an easy
mistake to make from the web interface, so each is defined here. The *gate* is
the lane's own bracket — `GATE_FINISHED - GATE_STARTED`, the stamps the job
summary reports — and where a run predates those stamps it is the scheduler's
own total from the last `scheduler.run` record. The *job* is the job API's
`started_at` to `completed_at` for the `Rocky 10 Podman scenarios` job. The
workflow run's own duration is a third figure, a few seconds longer than the
job, and is not quoted.

The gate figure in this table was measured over a **wider interval than the one
it now names**, and the historical values are kept as they stand so the
comparison across runs survives. When these figures were taken, each stamp sat
in the resource-reading step at its end of the run, so the interval began
before the sampler started and did not end until the post-scenario reading had
been taken — carrying the sampler lifecycle at both ends and the scenario-log
artefact upload in between. Both stamps now sit in steps of their own
immediately either side of the gate step, with sampling and upload outside
them, so a run from here on reports the gate and nothing else.

The interval was wide at both ends, though most of the observed cost sat at
one. In `38115146507` and `38111410199` the scenario step began in the same
second the resource step before it did, so the opening stamp cost nothing
measurable; the gate step ended at `06:27:11` and the post-scenario step began
at `06:27:14`, with the sampler shutdown and the artefact upload in between, so
the closing stamp made the published figure three seconds longer than the gate.
Three seconds is not the problem. The problem is that nothing bounded the
delay: an upload that stalled for a minute would have been published as the
gate growing slower, in the very figure this issue asks for. A step of its own
at each end is what removes it from the gate's account.

What the current interval still includes beyond `make test-podman` itself is
one step handoff at each end; the gate step's own `run` value has to stay
`make test-podman` and nothing else to remain recognizable as an unconditional
gate, so the stamps cannot live in its body.

| Measurement                                    | Before        | After, run 1 | After, runs 2-4 |
| ---------------------------------------------- | ------------- | ------------ | --------------- |
| Toolchain install (cold store)                 | 3 s           | 5 s          | 5-7 s           |
| Cache restores, both owners                    | 4-6 s         | 9 s          | 4-5 s           |
| Resolve and materialize, warm (dev host)       | 1.95 s        | 0.9-1.1 s    | 0.9-1.1 s       |
| Test gate, `make test-podman`                  | 2,616-2,854 s | 4,357 s      | 2,802-3,762 s   |
| Job, runner setup and artefact upload included | 2,662-2,912 s | 4,425 s      | 2,847-3,815 s   |

The first After column is run `38095483271`; the last column spans runs
`38107656295`, `38111410199` and `38115146507`. A figure such as the gate's is
not a point estimate but the range the runs produced, and the last column is a
range for that reason rather than for want of a single value.

The **Before** column is narrower than "before this change" implies. It is a
range over three selected main-branch pushes, not over main: thirteen
successful main-branch Molecule jobs across the week around this branch's work
(2026-10-04 to 2026-10-11) span 2,415-4,328 s. Four are slower than the row's
upper bound — 3,107 s, 3,274 s, 3,506 s and 4,328 s — and four are faster than
its lower bound, so compare a new run against that wider band rather than
against 2,662-2,912 s. The baselines predate the gate stamps, so their gate
figures could not be re-derived from the API and only the job row has been
re-checked.

The "After" column is branch run `38095483271` (commit `afef9477`, event
`pull_request`, both caches restored). Its dedicated setup step is the first
row's 5 s, against 3 s for the `Install ansible-core and Ansible collections`
step of the main-push baselines. That old step installed a pinned
`ansible-core` with `uv tool install` while the scenarios resolved their own
unpinned set inside the gate. The per-scenario resolution was never measured
separately, which is the attribution gap this change closes: what used to be
paid inside each of 23 scenarios is now paid once, in a step that reports its
own duration.

The 5 s materialization is cold in the sense that matters here. The run's uv
store restore was a *partial* match: `gate-uv-molecule-v1` now hashes both
projects' manifests and locks beside the Makefile and the requirements file, so
the generation it restored was keyed on the older input set and the store held
only part of what the new resolution wants. The step downloaded CPython 3.12.15
(32.7 MiB) and `ansible-core` before reporting ready. Both restore steps
reported `Cache restored successfully` and neither reported `Cache not found`,
so no run in this evidence resolved from an empty store. The same two
`uv sync --locked` invocations run again inside the gate and take 13 ms there,
because by then everything is present; on the development host a warm resolve
is 0.9-1.1 s against 1.95 s for the `--with` form it replaced, because uv finds
a complete environment and resolves nothing at all.

The gate and job rows need more care. The "After" run took 4,357 s of gate and
4,425 s of job, against 2,616-2,854 s and 2,662-2,912 s for three main pushes:
roughly 1.5 times the slowest of *those three*. Against the wider main-branch
band the caveat below records, that multiple shrinks — 4,425 s is 1.02 times
the slowest job in the whole period — which is a second reason the contended
run's duration is attributed to its conditions rather than to the pinning. That
run was contended, and the contention is measurable rather than assumed.

A later run measures the gate again once that contention had passed. Run
`38107656295` (commit `a203e32b`) reports 3,762 s of gate and 3,815 s of job,
with a 5 s toolchain setup. A third run, `38111410199` (commit `bfdb3f10`),
reports 2,802 s of gate and 2,847 s of job at the same 5 s setup, and its
toolchain output is byte-identical to the second run's — the same two
fingerprints, the same two cache generations, no `DIFFERS` or `NOT FROM LOCK`
flag, and both manifests still agreeing their locks. A fourth run,
`38115146507` (commit `f7c5523a`), reports 3,182 s of gate and 3,233 s of job
at a 7 s setup; its tree differs from the third's by a documentation section
alone, and its toolchain output is identical to it in every recorded value.
None of the four figures is offered as the steady state: the draws bracket it,
and together they say the 4,357 s belongs to that run's own conditions rather
than to the pinning. No After run saves a cache — both save steps skip on a
pull request, as designed — so each resolved from a partially matched
generation exactly as the first did, and the comparison is not
warm-against-cold.

- Three other Molecule lanes (runs `38094886871`, `38095087520` and
  `38097593349`) and a push to main overlapped its window.
- The branch's own resource sampler recorded a mean CPU busy share of 0.657
  across the two vCPUs, against 0.603-0.628 on the baselines.
- Every one of the 23 scenarios was slower, by between 1.08 and 2.35 times,
  with no single outlier. A step added to the recipe would hit the scenarios
  that invoke it, not all of them.
- Total scenario time rose from 4,538-4,904 s to 7,919 s, while the scheduler's
  own overhead — gate duration less scenario time shared between the two
  workers — stayed at 341-402 s in both arms. The workers were not idle waiting
  on the scheduler; the scenarios themselves ran slowly.

The two shorter draws are the sharpest observation available, because they ran
on trees that differ by one commit and that commit changes documentation only.
Between `a203e32b` and `bfdb3f10`, every input that decides the toolchain is
byte-identical — the Makefile, both projects' manifests and locks, the workflow
and the Galaxy requirements file — and the runs confirm it: the same two cache
generations and the same two resolution fingerprints. The lane's executing
environment is therefore not merely reproducible but *unchanged* across the
3,762 s and 2,802 s draws, so the 960 s between them, about 25 per cent, cannot
be toolchain drift. It is the runner.

The sampler's mean CPU busy share is 0.657 for the 4,357 s run, 0.655 for the
3,762 s one and 0.615 for the 2,802 s one, which orders those three draws the
same way their gates are ordered. It does not order all four: the fourth draw's
share is 0.561, the lowest of the set, against a 3,182 s gate 380 s longer than
the third's. The two are different measurements rather than conflicting ones —
the share counts iowait as idle by design, so it records how much of the lane's
own two vCPUs were occupied, not how long the run took. The peak one-minute
load does not track the gates either (6.37, 8.81, 6.98 and 6.76), so it is
quoted as a reading rather than as a ranking: load counts runnable processes
across the whole host, including work in other lanes, while the busy share
measures this lane alone.

The third draw is not merely a shorter number. All 23 of its scenarios finished
faster than in the second — strictly faster, none equal, by 0.59 to 0.97 times
— and the scheduler's own total of 2,796.8 s accounts for its 2,802 s gate, so
no scenario was starved, skipped or hidden.

The fourth draw extends that argument rather than repeating it: `f7c5523a`
differs from `bfdb3f10` by one ExecPlan section, and the lane's executing
environment is again unchanged — both fingerprints, both package counts and
both lock digests identical, with the summary's 28 and 35 corroboration counts
matching its JSONL. Its 3,182 s gate and 3,233 s job against the third's 2,802
s and 2,847 s are therefore another pair differing by the runner, and they
widen the observed runner spread to 4,425 s, 3,815 s, 2,847 s and 3,233 s of
job on trees whose toolchain inputs are identical. Both of that run's cache
restores were partial misses — the same cold-store condition the other three
ran on — so no draw in the set measures a fully warm store.

Whether the first run's excess reflects a saturated worker pool or a noisy
neighbour cannot be settled by these runs alone, and reproducibility is not
being sold as a speedup. The evidence is recorded because the issue asks for a
material regression to be investigated rather than explained away, and because
a later change needs the contended baseline to compare against as much as the
idle one.

The same run is also the "two installs from one lock resolve identically"
evidence. The lane probes the scenario project once from the dedicated setup
step and again through the gate, and both probes reported fingerprint
`4ff42accc475e6218c2b80cd` over 28 packages under lock
`250b3378f941554239c5eb00`. The lane also corroborates each probe against the
lock rather than publishing the digest alone: a coherent fingerprint is
satisfiable by an environment the lock never described, so the summary carries
the count of readings the lock accounts for beside it. The BDD project is
probed as well, because `make test` and the pytest-bdd suites run through it,
and a report describing only the scenario resolution would leave the suites
that observe a live scenario unexplained.

That fingerprint is recorded as the figure for run `38095483271` and no longer
describes later runs, because the digest covers the reading *names* as well as
their versions, and a later commit on this branch normalized those names to PEP
503 form so they can be compared against the lock (`PyYAML` became `pyyaml`).
The lock digest and the package count are unchanged across the two, so the
difference is spelling rather than resolution. Later runs report
`032da0a4c2f8310ce7cbb792` for the scenario project and
`b9f0b3b079f9c9a2d8f59eda` for the BDD one, and that pair is reproducible
across hosts: run `38107656295` on the CI runner and a probe on the development
host agree exactly, which is stronger evidence for this contract than two
probes agreeing within one run.

Four concurrent locked runs each succeed on the development host. That is a
local concurrency observation, not evidence about a CI runner's capacity; the
CI worker bound is `main`'s to set, and this branch sets neither the two
workers of the time nor the four used since `main`'s #344.

### Workflow contracts

Five test modules hold the CI contracts, over a structural reader split across
three support modules. `tests/ci_workflow_reader.py` owns the filesystem and
YAML boundary, `tests/ci_workflow_jobs.py` builds the job and step records, and
`tests/ci_workflow_judgements.py` makes the judgements about them.

The reader is the only one of the three that touches a file or the parser. Its
`repository_documents` is the single entry point that reads this repository
without being asked to; the record and query functions require the parsed
documents they work on, so no query can load a file as a side effect of being
called with an argument omitted, and a unit test that forgets its argument
fails rather than quietly asserting against the real workflows. Failures are
typed to match: a file that cannot be read, or text that is not YAML, raises
`WorkflowLoadError` naming the path and the operation and chaining the original
exception, while a construct the reader will not model raises
`WorkflowShapeError`. Both derive from one base, so a caller may catch either
distinction or neither.

`tests/test_ci_workflow_reader_unit.py` drives all of it with controlled
shapes: valid documents, malformed ones, a runner group, a conditional
placement written as a folded scalar and as a literal block, an expression the
reader declines to guess at, a reusable-workflow call, an unpinned action, the
boolean `on` key, a missing file, and invalid YAML.

- `tests/test_ci_runner_placement_contract.py` pins each public job's hosted
  placement and ceiling by coordinate, compares the pinned coordinates with the
  tree's jobs in both directions, and refuses any paid, self-hosted, Windows or
  macOS label. `tests/test_public_workflows_contract.py` holds the public
  workflows to `REQ-NO-SECRETS-CI`, and `tests/site/test_site_workflows.py`
  pins the private lanes, the fork fallback and the actionlint registration.
- `tests/test_ci_gate_step_contract.py` proves each gate gates. A step counts
  only when its whole `run` value is the gate command and neither the step nor
  its job carries `if` or `continue-on-error`.
- `tests/test_ci_cache_contract.py` pins the action references' shape, requires
  every cache-action reference to agree on one commit, pairs each save with its
  restore, pins the save guards verbatim, and polices source builds and
  unpinned tool installs.
- `tests/test_ci_saturation_contract.py` pins the sampler that brackets the
  scenarios, the worker bound CI chose, and the sizing dispatch that is the
  only other way to change it.
- `tests/test_ci_lane_setup_contract.py` pins what the others cannot see
  by construction, because they judge relationships between the steps that
  remain: the rootless-Podman probe and each of its lines, the resource
  readings either side of the scenarios, the full set of cache owners and the
  paths each claims, the components and hashed files in every key, and the
  explicit Python and Node setup with their versions resolved.
- `tests/test_xdist_ci_contract.py` pins the parallel `make test` step: its
  `PYTEST_XDIST="-n auto"` setting, the forwarding of `PYTEST_XDIST` to every
  pytest session in the `test` recipe, and the processor count logged before
  the step runs.

Two readings appear throughout and are not interchangeable. A requirement that
a command runs judges the whole invocation, because a contract that merely
finds the command is satisfied by `if false; then <command>; fi` and by
`<command> || true`. A prohibition may match a substring, because a neutered
command leaves its text in place to be found. Conditions are read as key
presence and never as a value: a reading that coerced `if` to text would report
the YAML boolean `false` as an empty string and call the step unconditional.

The contracts assert the shape of an action pin, not its value. Dependabot owns
the pins, so asserting a particular commit would fail every forward bump. What
they do assert by value is agreement: every reference to the cache action must
name one commit, because Ubicloud's transparent cache intercepts a known
version of that action and a partial repin would quietly send one lane's
traffic to GitHub's cache instead.

The `lint-test` workflow no longer caches the nose detector itself:
`df12-duplication install`, which `make duplication` runs, provisions and
verifies it.

CI scripts share three helpers: `ci_environment.environment_default()` treats
blank variables as unset; `ci_subcommand.dispatch_subcommand()` reports
declared errors as one diagnostic and status 1;
`ci_step_summary.publish_report()` prints a report and optionally appends it to
`GITHUB_STEP_SUMMARY`. Publication errors remain distinct from measurement
errors. `ci_image_store.py` and `ci_resource_sampler.py` are consumers. The
Molecule profiling commands, `ci_molecule_profile.py` and
`ci_environment_fingerprint.py`, use
`ci_step_summary.append_markdown_summary()` instead: it applies the same
destination rule, appends their rendered Markdown verbatim, and returns a
publication failure for the caller to print rather than raising it, because
those commands run after the gate and must not replace its exit status. Their
contracts are covered by `scripts/tests/test_ci_environment.py`,
`test_ci_subcommand.py` and `test_ci_step_summary.py`.

## Validation

The repository's Ansible configuration enables native Jinja types. Preserve
this setting: on Ansible 2.18, site wrappers otherwise turn templated integer
inputs such as the supervisor descriptor limit into strings, which collection
role validation rejects.

Run formatting, Python lint, typechecking, pytest, Ansible-lint, and Molecule
gates sequentially within the candidate worktree so they reuse the shared
caches safely; the [users' guide](users-guide.md#concurrent-build-limits) owns
how those gates queue behind compile admission. Run the applicable gates:

```bash
make check-fmt
make lint
make ansible-lint
make ansible-lint-site
make typecheck
make test
make test-molecule-profiling
make check
make markdownlint
make nixie
git diff --check
PACKAGING_MODULES=./ansible/ansible_collections/df12/packaging/plugins/modules
AGENT_MODULES=./ansible/ansible_collections/df12/agent_configs/plugins/modules
ANSIBLE_CONFIG=./ansible/site.cfg \
ANSIBLE_COLLECTIONS_PATH="./ansible:${HOME}/.ansible/collections:/usr/share/ansible/collections" \
ANSIBLE_LIBRARY="${PACKAGING_MODULES}:${AGENT_MODULES}" \
ANSIBLE_MODULE_UTILS=./ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
ansible-playbook -i ansible/inventory.ini ansible/site.yml --syntax-check
```

The parent of the in-tree `ansible_collections` directory precedes Galaxy's
user and system paths, preserving access to installed dependencies. When a
checkout has no `vault.yml`, a syntax-only run can use a temporary copy of
`ansible/site.cfg` without its vault password-file setting, following the guard
in `make ansible-lint-site`. Leave the checked-in configuration intact.

The repository separates the two test gates so contributors without Podman can
still run the fast suite locally:

- `make test` is the contract for all in-repository tests that do not require
  Podman or another container runtime. It runs the Python package tests, the
  repository-level unit, behavioural, snapshot, property, and parsed-YAML role
  contract tests, and the collection unit suites. It also runs the pytest
  collection role harness against the
  `dev_env_rocky_tests.role_harness.example_marker` fixture role. New modules
  must add their tests under one of the roots collected by `make test`, or
  update the target in the same change so the new tests are included by the
  default non-Podman gate. The fake-uv pytest files under
  `ansible/ansible_collections/df12/workstation/roles/uv_tools/molecule/rocky10/tests`
  are outside this gate. Run that suite directly:

  ```bash
  uv run --with pytest --with hypothesis pytest -v \
    ansible/ansible_collections/df12/workstation/roles/uv_tools/molecule/rocky10/tests
  ```

  `make test` also executes the docstring examples. Five of its invocations pass
  `--doctest-modules`: the repository tests together with the Rocky 10
  `agent_tools` fixture directory, each of the three collections' unit suites
  and utilities, and the scripts tree. The repository invocation executes the
  `FixtureGit` example in `fixture_git_runner.py` alongside the role-contract
  tests. An example that cannot run, because it needs a release archive or a
  converged host, carries `# doctest: +SKIP` and says why on the line above; an
  example whose output depends on the machine is rewritten to one that does not.
  `tests/test_makefile_doctests.py` reads both the tree and the target and
  fails when a module holding an example sits outside every doctest-enabled
  path, so a new example cannot quietly go unrun.

- `make test-molecule-profiling` drives one real Molecule run of the disposable
  scenario in `tests/fixtures/molecule_profiling` and reads the log it leaves,
  so a pass proves the callback seam rather than the presence of a
  configuration key. The scenario runs against the localhost and needs no
  container runtime, so the target is not part of `make test-podman`; it needs
  the uv-managed Molecule, which is why `make test` collects its modules and
  skips them. The `lint-test` lane runs this target as its own step, so the
  behavioural evidence is executed on every pull request rather than collected
  and skipped.

- `make test-admission-transitions` drives the production admission
  `install.yml`, `units.yml` and `activate.yml` task lists, the production
  restart handlers and both verification and retirement through the pytest role
  harness. It runs real Ansible on every transition, so it is not part of
  `make test`; `tests/conftest.py` excludes its test functions from directory
  collection because `--doctest-modules` would otherwise execute them. The
  target runs under pytest-xdist by default (`-n 2`; see
  `PYTEST_ADMISSION_XDIST` in the
  [Admission transition suite](#admission-transition-suite)). The `lint-test`
  lane runs the target as its own unconditional step.
- `make ansible-lint-site` runs site-playbook **and Molecule** linting with the
  repository Ansible paths, omitting the configured vault password file only
  when the checkout has no inventory `vault.yml`. It lints `ansible/site.yml`
  and then each role's Molecule `converge`/`prepare`/`verify` playbooks, setting
  `MOLECULE_PROJECT_DIRECTORY` per role so the converge role reference
  resolves without Molecule installed.
- `make test-podman` invokes the Molecule scenarios and `ansible-galaxy`
  through the locked `tools/molecule` project, using
  `uv run --locked --project <abs path> --extra $(MOLECULE_TOOLCHAIN_EXTRA)`,
  where the extra follows `MOLECULE_DRIVER`. The BDD acceptance suite runs
  through the locked `tools/molecule-bdd` project. See
  [The Molecule toolchain](#the-molecule-toolchain). The Makefile auto-detects
  the container runtime, preferring Podman and falling back to Docker. A
  contributor needs `uv`, one working OCI runtime and a host `python3` to
  exercise the container-backed roles. The admission scenario also needs Git
  and network access to its configured repository inside the managed host to
  install the standalone package. The target wraps `make molecule`, so
  per-scenario overrides such as `MOLECULE_INSTANCE_SUFFIX` and
  `MOLECULE_DRIVER=docker` continue to apply. The role scenario files keep
  `driver.name: ${CONTAINER_DRIVER:-podman}` as the direct-run default; the
  Makefile exports `CONTAINER_DRIVER` from `MOLECULE_DRIVER` and also passes
  Molecule's `-d` option so explicit driver overrides are honoured
  consistently. The scenario variable deliberately avoids the `MOLECULE_`
  prefix: Molecule defers interpolation of `MOLECULE_*` names to a later config
  pass, and from Molecule 26 the driver is resolved and validated before that
  pass runs, so a `MOLECULE_`-prefixed variable in `driver.name` fails schema
  validation.

  The target schedules independently callable scenario targets through
  `scripts/molecule_scenario_runner.py`. `MOLECULE_JOBS` defaults to
  `max(2, min(10, nproc // 3))`, which selects eight workers on a 24-CPU host
  and ten on a 32-CPU host. Set it to one for serial diagnosis or a constrained
  runner:

  ```bash
  MOLECULE_JOBS=1 make test-podman
  ```

  Each scenario writes a separate log beneath
  `/tmp/molecule-logs/<run-suffix>/`; override `MOLECULE_LOG_DIRECTORY` to
  retain evidence elsewhere. Progress output is limited to start and finish
  events followed by a stable timing summary. The first failure stops new
  scenarios from starting, while active scenarios complete their normal
  cleanup. An interrupt is forwarded to every active process group. After a
  failed or interrupted child, the scheduler invokes its exact private destroy
  target with the same suffix and waits for cleanup before returning. Do not add
  `make -j`, invoke the private `molecule-scenario-*` targets concurrently, or
  overlap this gate with another repository gate.

  The scheduler also sets `MOLECULE_EPHEMERAL_DIRECTORY` to
  `~/.ansible/tmp/dev-env-rocky-molecule-state/<scenario-suffix>`. Molecule's
  default state identity uses the role basename, which linked worktrees share;
  a container suffix alone cannot isolate generated inventories. The existing
  environment adapter assigns state by the same scenario identity for both
  provisioning and explicit cleanup, overriding inherited shared paths. The
  production-adapter regression protects separate runs and cleanup ownership.
  This follows Molecule's
  [parallel-environment guidance](https://docs.ansible.com/projects/molecule/ci/).

  Before starting workers, `molecule-dependencies` installs
  `ansible/requirements.yml` once through `ansible-galaxy`. This serial
  preflight installs the pinned collections before any worker starts, so each
  worker's dependency stage finds the pinned versions already present and
  writes nothing to the shared `~/.ansible/collections` path. Both
  `make test-podman` and direct `make molecule` runs use the executable
  selected by `ANSIBLE_GALAXY`, which defaults to the locked `tools/molecule`
  runner.

The root BDD runners and their typechecking lane take their pytest pair from
the locked `tools/molecule-bdd` project, which resolves pytest 9.1.1 with
pytest-bdd 9.0.0. pytest 9.2 removed the fixture storage that this plugin uses
during parsed-step lookup and `target_fixture` injection, so the project's
manifest bounds pytest below 9.2 and the lock holds the reviewed pair. No
Makefile line requests either package of its own: a `--with` pair beside the
lock could drift from it without any recipe failing, and
`tests/test_bdd_dependency_policy.py` refuses one.
`make test-bdd-compatibility` exercises parsed-step lookup and fixture
injection through the same runner as the live bash-completion acceptance suite.
It runs before Galaxy installation and the scenario scheduler in
`make molecule`, including through `make test-podman`, so an incompatible
update fails before container work begins. Its verbose pytest header records
the versions executed in that BDD process; the Molecule environment's versions
are separate evidence.

To try a different pair, edit the bound in `tools/molecule-bdd/pyproject.toml`,
run `uv lock --project tools/molecule-bdd`, and run
`make test-bdd-compatibility` against the new lock. Then update the
`PYTEST_VERSION` and `PYTEST_BDD_VERSION` constants in
`tests/test_bdd_dependency_policy.py` and run the full sequential gates. The
retired `PYTEST_VERSION` and `PYTEST_BDD_VERSION` Makefile variables are no
longer read: a run-time version override would resolve beside the lock that
`--locked` exists to enforce. Keep the three real bash-completion BDD cases in
`make test-podman`; the cheap probe supplements their managed-host assertions.
The standalone buildlimits package maintains its own BDD dependency lock and
tests in [its repository](https://github.com/leynos/buildlimits). Update and
validate that lock there. A restored uv cache is package storage, not a lock;
the repository's Molecule BDD manifest and lock participate in the gate cache
fingerprints.

The repository includes a lightweight sanity check for this split. The
`tests/test_make_test_contract.py` check compares the pytest roots in
`make test` with the repository-visible `test_*.py` files reported by
`git ls-files --cached --others --exclude-standard`, excluding every path
beneath a `molecule` directory. Molecule scenarios belong to
`make test-podman`, while the fake-uv Python suite uses the focused pytest
command above. This is a guardrail for obvious omissions, not an exhaustive
proof of pytest collection semantics.

### Snapshot testing with syrupy

Syrupy snapshot tests pin rendered output byte-for-byte, so a format change
fails the gate instead of slipping through a narrow regex or substring check.
The committed `.ambr` files live in `tests/__snapshots__/`, beside the test
modules that produce them; `make test` only compares them.

Redact nondeterministic fields before comparing. The `redact_structured_logs()`
helper in `tests/coderabbit_installer_log_redaction.py` replaces timestamps,
durations, and retry counts, and accepts literal replacements for
caller-specific temporary paths such as a pytest install directory. `ambrleaks`
scans every tracked snapshot for unredacted paths, addresses, URLs, and
identifiers, so a volatile value left in a snapshot fails `make lint` as well
as the next test run.

When a change to the output format is intentional, regenerate the affected
snapshots by running the repository's uv-managed test toolchain:

```bash
PYTHONPATH=ansible uv run --locked --project tools/molecule-bdd --python 3.12 \
  pytest tests/test_coderabbit_cli_installer.py --snapshot-update
```

Narrow the path to the modules whose contract changed. Review the resulting
`.ambr` diff and commit it with the change that altered the format; never
regenerate and commit snapshots blindly.

### Documentation contract snapshots

`tests/documentation_projection.py` renders the registered documentation
projections. Three snapshots are registered, all under `tests/__snapshots__/`:
`developers_guide_collection_boundary.md`,
`developers_guide_role_variable_contracts.md`, and
`adr_002_collection_boundary.md`.

`python tests/documentation_snapshots.py --check` compares the generated
projections with the committed snapshots and exits non-zero with a unified diff
naming each stale or missing snapshot. `make test` runs this check in-process
by calling `check_snapshots()`, so continuous integration remains check-only
and never writes a snapshot.

Regenerate stale snapshots with:

```bash
make docs-snapshots
```

This target runs `documentation_snapshots.py --write` with `PYTHONPATH=tests`.
Writing regenerates only the registered snapshots. The `--write` mode renders
every projection first and raises `ValueError`, refusing to write anything, if
any rendered projection still contains an unresolved `<not found: ...>` anchor
marker; a failed lookup can therefore neither be committed nor partially
overwrite the registered set.

Inspect the regenerated diff and commit intended snapshot changes deliberately;
do not regenerate and commit blindly.

The comparison is wrap-insensitive: it normalizes both sides through
`tests/documentation_snapshot_normalisation.py`, so a Markdown formatter
re-wrapping a snapshot does not fail the gate.

### Test organization

Use a `Test...` class when several tests share setup or fixtures, or exercise
one unit's contract from several angles. Keep `test_`-prefixed method names,
parametrization, and assertions intact so grouping changes navigation rather
than behaviour.

Leave small, independent contract checks as module-level `test_` functions. Do
not introduce a class solely to make test files look uniform.

### Role Harness

Use the pytest role harness for fast collection-role checks that do not need a
container. The harness runs a target collection role against `localhost` with
`connection: local`, redirects Ansible-controlled state into a per-test
temporary directory, parses `ansible-runner` events and stats, and exposes the
result as normal pytest assertions.

The implementation lives in `tests/role_harness/`. Its public API is the
`role_harness` package root; `role_harness.runner`,
`role_harness.runner_inputs`, and `role_harness.runner_support` are private
adapter infrastructure internal to the test suite, not part of that API.
`runner_inputs` renders the isolated inventory, wrapper playbook, extravars,
and environment the harness hands to ansible-runner. The supported methods are:

- `RoleHarness.converge(role_vars)` runs the role normally.
- `RoleHarness.check(role_vars)` runs the role with `--check`.
- `RoleHarness.idempotence(role_vars)` runs the role twice; both runs must
  succeed and the second run must report `changed_count == 0` (otherwise an
  `AssertionError` carrying the offending domain result is raised). It returns
  the second result.
- `RoleHarness.expect_arg_spec_error(role_vars, variable=..., kind=...)`
  asserts that `meta/argument_specs.yml` rejects bad input with a classified
  `missing`, `type`, `choices`, or `other` error.

`RoleHarnessConfig(extra_envvars=...)` adds environment variables to the runner
process. The admission transition suite uses it to enable its
configuration-write callback.

Each of these methods returns a `RoleResult`, whose concrete type is either
`SuccessfulRoleResult` or `FailedRoleResult`. The common stable fields are
`changed_count`, `ok_count`, `failed_count`, and `argument_errors`.
`argument_errors` contains classified argument-spec failures with their
variable, kind, and message. A failed result additionally exposes
`failure_reasons`, a tuple of `RoleFailure` values. Each reason has a stable
`RoleFailureKind` of `incomplete_result`, `execution`, or `task_failures`, plus
a domain-level diagnostic message. Callers can use these fields to inspect
failure results without depending on ansible-runner process metadata or raw
event dictionaries. The harness retains that infrastructure data privately.
`docs/adrs/adr-0009-role-harness-result-boundary.md` records that boundary
decision.

`is_successful()` returns `True` only for a `SuccessfulRoleResult`, and
`has_failures()` returns `True` only for a `FailedRoleResult`. These methods
are the supported way to branch on the outcome.

`RoleHarnessConfig` carries optional runner settings. `collections_path` picks
the collection root for the role under test. `roles_path` adds a role root,
such as `ansible/roles`, so a site wrapper resolves by name; the public roles
resolve by their `df12.workstation.<role>` name through `collections_path`.
Both paths must resolve inside `repo_root`. `tasks_from` selects one task entry
point inside the role, matching `import_role`'s `tasks_from`.
`result_registers` names task registers to record after the role finishes; the
harness writes their values to `RoleHarness.outcomes_path`. `runner_run` and
`repo_root` exist for deterministic contract tests.

`RoleHarness.outcomes_path` is the file receiving recorded register outcomes.
`RoleHarness.read_outcomes()` returns that mapping, returns `None` when no
outcomes file exists, and raises `TypeError` when the file is not a mapping.
For example:

```python
harness = RoleHarness(
    tmp_path,
    "df12.workstation.agent_tools",
    config=RoleHarnessConfig(
        collections_path=REPO_ROOT / "ansible/ansible_collections",
        tasks_from="goose_model_providers.yml",
        result_registers=("agent_tools_goose_secret_results",),
    ),
)
result = harness.converge({"agent_tools_run_runtime_config": True})
assert result.is_successful()
outcomes = harness.read_outcomes()
```

`REPO_ROOT` is the repository root exposed by `conftest`. Selecting
`collections_path` keeps the in-repository collection ahead of any installed
copy that the same-named module could otherwise resolve from.

Import `RoleHarness`, `RoleHarnessConfig`, the result types (`RoleResult`,
`SuccessfulRoleResult`, and `FailedRoleResult`), the failure types
(`RoleFailure`, `RoleFailureKind`), the argument-error types (`ArgumentError`,
`ArgumentErrorKind`), and the fixture-collections path
(`DEFAULT_COLLECTIONS_PATH`) from the `role_harness` package root rather than
reaching into the private `role_harness.runner` and
`role_harness.runner_support` modules.

New collection-role tests should use the `role_harness` fixture and the
`assert_role_baseline` helper when the role has the standard converge,
idempotence, and check-after-converge shape:

```python
import pathlib

from role_harness import RoleHarness
from role_harness.conftest import assert_role_baseline


def test_example_role_baseline(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    assert_role_baseline(
        role_harness,
        {"example_marker_path": str(tmp_path / "marker")},
    )
```

The fixture collection under `tests/role_harness/fixtures/` is test-only. Do
not reference it from `ansible/site.yml`, production roles, or `make site`.

When a harness test fails after invoking Ansible, inspect the test's
`tmp_path / "_runner"` directory. It contains the generated inventory, wrapper
playbook, extravars, and ansible-runner artefacts for that failed invocation.

This harness is a fast inner-loop gate, not a Molecule replacement. It does not
prove privilege escalation, SELinux behaviour, DNF transactions, systemd-user
services, or other managed-host effects that require a real Rocky container.
Keep using `make test-podman` or `make molecule` for those cases. If
`ansible-runner` becomes unsuitable, the documented fallback is a subprocess
`ansible-playbook --connection=local` invocation with
`ANSIBLE_STDOUT_CALLBACK=json`, while preserving the `RoleHarness` public
methods.

The repository has a dedicated `.ansible-lint-site-compat.yml` profile that
`make ansible-lint-site` uses for full-site playbook linting. The target puts
the in-repo collection, library, and module-utils paths on the environment, so
the profile omits the `mock_modules` that `.ansible-lint` declares for a bare,
env-less `ansible-lint ansible/site.yml` invocation. The site-local roles this
profile once excluded while they were migrated now satisfy the strict
production profile, so it no longer excludes any paths. Prefer
`make ansible-lint-site`. When the checkout has no inventory `vault.yml`, the
target lints against a temporary copy of `ansible/site.cfg` with its vault
password-file setting removed, so the `ANSIBLE_CONFIG` in the command below is
an approximation: it points at the committed `site.cfg` rather than that
generated temporary file. The command is otherwise:

```bash
PACKAGING_MODULES=ansible/ansible_collections/df12/packaging/plugins/modules
AGENT_MODULES=ansible/ansible_collections/df12/agent_configs/plugins/modules
ANSIBLE_CONFIG=ansible/site.cfg \
ANSIBLE_INVENTORY=ansible/inventory.ini \
ANSIBLE_COLLECTIONS_PATH=ansible/ansible_collections:~/.ansible/collections:/usr/share/ansible/collections \
ANSIBLE_LIBRARY="${PACKAGING_MODULES}:${AGENT_MODULES}" \
ANSIBLE_MODULE_UTILS=ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
ansible-lint --config .ansible-lint-site-compat.yml ansible/site.yml
```

The target also lints the Molecule scenario playbooks. They cannot share the
site invocation because each role's `converge.yml` resolves its role from
`MOLECULE_PROJECT_DIRECTORY`, so the target loops over the roles and points
that variable at each one (with the same environment as above):

```bash
MOLECULE_PROJECT_DIRECTORY="$PWD/ansible/ansible_collections/df12/workstation/roles/paths" \
ansible-lint --config .ansible-lint-site-compat.yml \
  ansible/ansible_collections/df12/workstation/roles/paths/molecule/rocky10/converge.yml \
  ansible/ansible_collections/df12/workstation/roles/paths/molecule/rocky10/prepare.yml \
  ansible/ansible_collections/df12/workstation/roles/paths/molecule/rocky10/verify.yml
```

`make ansible-lint-site` is a private target (`site.mk`): it needs the
inventory and the site playbook. It runs in the private `site-lint` GitHub
Actions workflow (`.github/workflows/site-lint.yml`). The public
`make ansible-lint`, which `lint-test.yml` runs, lints `examples/site.yml`
against `examples/inventory.ini.example` under `.ansible-lint-public.yml`, and
lints every Molecule scenario playbook of the `df12.workstation` roles, so
regressions in the playbooks and the scenarios are caught in CI without Podman
and without any private file.

Lint new collection roles directly as well, so they are checked under the
default strict profile rather than only through the site playbook. Exclude the
role's `molecule` directory: its helper task files are not playbooks, and the
target above already lints each scenario's playbooks.

```bash
PACKAGING_MODULES=ansible/ansible_collections/df12/packaging/plugins/modules
AGENT_MODULES=ansible/ansible_collections/df12/agent_configs/plugins/modules
ANSIBLE_COLLECTIONS_PATH=ansible/ansible_collections:~/.ansible/collections:/usr/share/ansible/collections \
ANSIBLE_LIBRARY="${AGENT_MODULES}:${PACKAGING_MODULES}" \
ANSIBLE_MODULE_UTILS=ansible/ansible_collections/df12/agent_configs/plugins/module_utils \
ansible-lint ansible/ansible_collections/df12/workstation/roles/uv_tools \
  --exclude ansible/ansible_collections/df12/workstation/roles/uv_tools/molecule
```

Run focused collection tests when editing custom modules:

```bash
PYTHONPATH=ansible UV_CACHE_DIR=.uv-cache \
uv run --locked --project tools/molecule-bdd --python 3.12 \
pytest -q \
  ansible/ansible_collections/df12/agent_configs/tests/unit/plugins/modules
```

The locked `tools/molecule-bdd` project supplies `ansible-core`, pytest and
`tomlkit`; see [The Molecule toolchain](#the-molecule-toolchain).

See [Collection module test harnesses](#collection-module-test-harnesses) for
the test-only support imports used by these focused suites.

The root `tests/conftest.py` file patches `AnsibleModule.exit_json()` and
`AnsibleModule.fail_json()` for in-process module tests. Keep that fixture at
the repository-test boundary only; module code should still be exercised
through Ansible-style `main()` entrypoints or a real `ansible-playbook`
subprocess when behaviour crosses the functional boundary.

Run the Molecule role scenarios when editing role behaviour that depends on the
managed host shell or package-install environment. Prefer the consolidated
`make test-podman` entrypoint, which already pulls Molecule and the Podman or
Docker plugin into a uv-managed environment:

```bash
make test-podman
```

`make test-podman` delegates to `make molecule` and passes `MOLECULE` and
`ANSIBLE_GALAXY` explicitly as the locked `tools/molecule` runners, the same
commands `make molecule` selects by default. The Makefile anchors
`UV_CACHE_DIR` and `UV_TOOL_DIR` to the repository root with
`$(CURDIR)/.uv-cache` and `$(CURDIR)/.uv-tools`, even though scenario recipes
change directories. A relative value would be resolved per process by uv, so
each `cd` into a role directory would create its own store rather than share
one. `$(CURDIR)` is the Makefile's own directory under the recursive invocations
`test-podman` uses, so it names the repository root from any recipe directory.
When running the equivalent command manually from a nested directory, resolve
the repository root first so uv keeps its storage in the checkout:

```bash
repository_root=$(git rev-parse --show-toplevel)
PYO3_USE_ABI3_FORWARD_COMPATIBILITY=1 \
  UV_CACHE_DIR="$repository_root/.uv-cache" \
  UV_TOOL_DIR="$repository_root/.uv-tools" \
  uv run --locked --project "$repository_root/tools/molecule" --python 3.12 \
    --extra podman molecule
```

Use `--extra docker` instead of `--extra podman` on a Docker-only host. The two
extras are mutually exclusive, and `--locked` makes uv fail when the manifest
and `uv.lock` disagree.

Override the detected runtime explicitly when testing a Docker-only host:

```bash
MOLECULE_DRIVER=docker make test-podman
```

`make molecule` defaults `MOLECULE` and `ANSIBLE_GALAXY` to the same locked
runners, so it needs no override. Supply a custom `MOLECULE` value only when
running against a system-wide Molecule install or another command:

```bash
MOLECULE='molecule' make molecule
```

#### Admission transition suite

`make test-admission-transitions` compares the production admission role's
restart-intent and legacy-retirement behaviour with an independent model. The
model is `tests/admission_transition_model.py`; it imports neither Ansible nor
the role's YAML, and it documents its rule table and its finite input space.
The harness in `tests/admission_transition_harness.py` gives every example a
fresh root, managed home, command substitutes and a descriptor-limited
supervisor process. It includes the production `tasks/install.yml`,
`tasks/units.yml` and `tasks/activate.yml` by absolute path and links the
production handlers and templates into a disposable collection role. Two
modules sit beside it: `tests/admission_transition_fakes.py` owns the
substitute paths and installer, `tests/admission_transition_logs.py` reads the
JSON-line logs they append, and `tests/admission_transition_preflight.py`
proves the isolation boundary before any converge.

`tests/admission_transition_suite.py` carries:

- four explicit sequences: `restart-failure-retry`,
  `interrupted-install-retry`, `deferred-unit-change` and
  `failed-verification-retry`;
- one bounded Hypothesis property over one to three transitions, two revisions,
  two slot values, three install faults, a boolean restart fault and two
  verification outcomes, with `max_examples=3`, `derandomize=True` and
  `database=None`;
- six anchored mutants of copied production files: `late-install-intent`,
  `early-marker-clear`, `late-config-intent`, `retire-before-verify`,
  `retire-before-healthy-verify` and `suppressed-adoption-notify`, each
  required to raise its own named mismatch; and
- an isolation control that removes the `systemctl` substitute and requires the
  preflight to fail before any admission converge.

`tests/admission_transition_evidence.py` is loaded only by the Make target. It
fails the session unless every node named by `REQUIRED_NODE_IDS` reaches a
passing call phase, no designated setup or teardown fails, and the trace
records at least one completed generated example. The plugin prints the node
count, completed generated examples, transition count and elapsed time.

The trace is `.uv-cache/admission-transitions-trace-<pid>.json`. Under
pytest-xdist each worker writes its own file, `<trace>.gwN`, because the trace
is a read-modify-write JSON document that two workers would corrupt. Only the
controller acts on the whole run: at session start it removes the previous
run's controller trace and every stale worker file, and at session finish it
merges them through `load_aggregate_trace` in
`tests/admission_transition_trace.py` and delivers the verdict. A worker never
judges, because it holds only its share of the evidence. A serial run has no
workers and writes only the controller trace.

`PYTEST_ADMISSION_XDIST` sets the worker option of the Make target. It defaults
to `-n 2`: the suite's twelve real-role tests spend part of their time waiting,
so two workers took 198 s against 372 s serial on a two-core runner. An empty
value (`PYTEST_ADMISSION_XDIST= make test-admission-transitions`) runs the
suite serially, and a value such as `-n 4` chooses another count. The variable
is separate from `PYTEST_XDIST`, which governs `make test` and defaults to
serial because that session is CPU bound.

The harness also enables `tests/fixtures/admission_transition_callback`, a
notification callback that records restart-marker presence when the
configuration-write task reports a change. The callback writes to a per-example
probe file, and the oracle compares that value with the model. It runs in the
playbook process, so the observation does not depend on asynchronous event
delivery.

The isolation layers are fail-closed, but they are not an operating-system
sandbox. The substitutes reject unknown argument vectors. The primary guard is
that the `systemctl` substitute resolves first on `PATH`; the preflight fails
closed if it does not, and a `systemd_service` canary proves the resolution.
D-Bus and runtime variables are removed, and the synthetic uid's `/run/user`
directory must be absent as an additional check, although `systemd_service`
derives `XDG_RUNTIME_DIR` from the runner's effective uid. The oracle accounts
positively for every expected user-manager operation. The managed home remains
writable by anything the test process runs.

Limitations: the suite does not run the role's `limits.yml` preflight, does not
perform a real systemd restart, and does not exercise graceful preservation of
running or queued work. The Molecule `admission` scenario covers the real
restart and the held-and-queued upgrade. The generated property samples a
finite space; it is not exhaustive and it is not a formal proof. Preserve the
direct regression tests in `tests/test_admission_*.py` independently of this
suite. The issue-363 ExecPlan records the example count and the observed
runtime.

### Scenario scheduler internals

`make molecule` schedules its role scenarios through
`scripts/molecule_scenario_runner.py` rather than a Make loop. The scheduler is
an ordinary Python package split along a domain/adapter boundary, and every
infrastructure effect it needs is injected, so the whole scheduling policy runs
under fakes without Podman or a container runtime.

The boundaries are:

- `molecule_scenario_policy` holds pure decisions: the worker default as a
  function of a processor count, the scenario-to-cleanup target mapping, the
  bounded identifier, and the `RunnerConfig` and `ScenarioCommand` values.
- `molecule_scenario_scheduler` owns admission, failure policy, and summary
  ordering; `molecule_scenario_processes` starts, finishes, and tears down one
  child; `molecule_scenario_outcomes` records what became of each target;
  `molecule_scenario_signals` tracks interrupts and forwards them to active
  process groups; and `molecule_scenario_reporting` prints progress and the
  final table.
- `molecule_scenario_events` builds one bounded event per lifecycle point, and
  `molecule_scenario_telemetry` names and renders it.
- `molecule_scenario_protocols` declares the seams and
  `molecule_scenario_adapters` implements them, except the log seam, which
  `molecule_scenario_logs` implements. Those two modules are the only ones in
  the set that import `os`, `signal`, or `pathlib`.

`SchedulerRuntime` in `scripts/molecule_scenario_protocols.py` is the injected
record that carries those seams: `clock`, `processes`, `logs`, `environment`,
`signals`, `report`, and `telemetry`. `run_scenarios(config, runtime)` requires
one, and `main` in `scripts/molecule_scenario_runner.py` is the composition
root that builds the only production instance through
`production_runtime(invocation.log_directory)`. There is deliberately no
default runtime, so a new caller cannot acquire host access by omission; a test
supplies the fakes in `scripts/tests/molecule_scheduler_fakes.py`,
`scripts/tests/molecule_scheduler_fake_logs.py`, and
`scripts/tests/molecule_scheduler_simulation.py` instead.

To extend the scheduler, keep the decision in a policy module and, when it
needs a new effect, add the member to the relevant protocol and implement it in
the adapter module that owns that concern; the fakes then need the same member.
Keep telemetry bounded: `molecule_scenario_telemetry` renders fixed names and
bounded values, identities pass through `bounded_identifier`, and log paths,
command arguments, environment values, and raw exception text never enter an
event. A new scheduler module must also be listed in `MOLECULE_SCHEDULER_PY` in
the Makefile and in the mirroring `PYTHON_PATHS` tuple in
`tests/makefile_python_paths.py`; that list is what puts it in front of ruff,
both pylint configurations, interrogate, Skylos, and `ty`, and the same lint
scope caps each module at 400 lines.

Every event of a run also carries that run's bounded identity as its `trace`,
so interleaved runs on a shared host can be told apart. A process event names
the operation that owns it as its `parent`, so a cleanup reports the scenario
it tears down rather than being matched to it by a shared ordinal.
`RunCorrelatedTelemetry` stamps the trace once at the run boundary, so a new
emission site cannot forget it. Compile-admission queue-depth metrics are
specified in [ADR 013](adrs/adr-0013-compile-admission-metrics.md); they do not
cover the Molecule scheduler. Its worker-utilization and queue-depth metrics
remain tracked by follow-up issue #187.

### System role forwarding guard and rootless kind modules

The `system` role's container host support has two parts, each behind its own
switch. `tasks/rootless_kind_preflight.yml` runs first in `tasks/main.yml`,
reads only, and fails the run when the kernel lacks a module;
`tasks/rootless_kind.yml` then writes the module load list and loads what is
missing.

`tasks/ipv4_forwarding.yml` selects among `ipv4_forwarding_discover.yml` (reads
and reports), `ipv4_forwarding_guard.yml` (writes and applies, and includes
`ipv4_forwarding_guard_declined.yml`, and `ipv4_forwarding_guard_files.yml`
twice, first in check mode to learn whether a file will be replaced),
`ipv4_forwarding_redirects.yml` (reports what changed),
`ipv4_forwarding_guard_remove.yml` and `ipv4_forwarding_guard_leftovers.yml`.
`ipv4_forwarding_guard_tables.yml` lists the kernel's tables and records why
their state is unknown, if it is. Its two callers judge that: the left-over
path refuses any fault, and a declined guard proceeds when `nft` is missing but
fails, before anything changes, when a listing fails or cannot be read.

`ipv4_forwarding_guard.yml` may write a file that a running unit has not yet
read. The restart marker, `restart-pending` beside the guard script, records
that. It is written before the first guard file is replaced, when a file will
be replaced or the marker is already there. It is removed only after the
restarted unit has been verified, or when the guard is removed. A run with
apply false, or one that stops part way, therefore leaves it for the next
applying run.

The marker, the script and the rules are written before the unit, so the unit
file alone does not say whether the role wrote anything. With forwarding off
and apply true, a present unit selects `ipv4_forwarding_guard_remove.yml`,
which removes the table when the installed unit passes `--rules` or the rules
file exists. Without a unit, any of the other three files selects
`ipv4_forwarding_guard_leftovers.yml`, which removes them and leaves the
forwarding value alone. It fails before changing anything when the guard table
is loaded, and when the table's state cannot be established: `nft` is missing
or fails, or `nft list tables` prints a line that is not a table. A skipped or
failed query is never read as an empty listing. With apply false no query is
made, and the report says that the table has not been checked.

`files/forward_guard.py` is the only writer of `net.ipv4.ip_forward`, and never
writes an IPv6 setting. The unit `templates/df12-forward-guard.service.j2` runs
its `on`, `watch` and `off` actions, ordered after `systemd-sysctl.service` and
before `network-pre.target`; the role runs `check`, which writes nothing. The
script has three parts: `Ruleset` runs `nft` and compares its JSON listing,
`ForwardingControl` reads and writes `ip_forward`, and `Guard` keeps the order.
`Ruleset.is_loaded` raises `GuardError` when `nft` cannot be read, and writes
nothing; `check` reports that failure and leaves forwarding alone. Only the
commands set forwarding to `0` first. The `EXPECTED` listing in the script and
`templates/df12-forward-guard.nft.j2` must change together;
`test_the_rules_file_declares_what_the_script_expects` holds them equal.
[ADR 0032](adrs/adr-0032-guard-first-ipv4-forwarding.md) records the design.

The tests are:

- `tests/test_forward_guard_script.py`: each action against a recording `nft`,
  with listings in `tests/forward_guard_fakes.py`.
- `tests/test_forward_guard_coordinator.py`: the order `Guard` keeps, with a
  fake for each of its parts.
- `tests/test_forward_guard_properties.py`: a Hypothesis state machine over the
  actions, outside changes and `nft` faults.
- `tests/test_system_forwarding_apply_behaviour.py`: the role's live path, with
  package and systemd modules replaced by recorders.
- `tests/test_system_forwarding_restart_behaviour.py`: the staged,
  interrupted, failed and check-mode restart cases.
- `tests/test_system_forwarding_rollback_behaviour.py`: switching off after a
  first install that stopped part way, and a loaded table without its unit.
- `tests/test_system_container_host_behaviour.py` and
  `tests/test_system_forwarding_switches_behaviour.py`: the switches, check
  mode, discovery faults and the module preflight.

Two shared fixture modules, registered by `tests/conftest.py`, each build a
disposable copy of the role. `tests/system_container_host_fixtures.py` provides
`Host`, `make_host` and the `make_container_host` fixture;
`tests/system_forwarding_host_fixtures.py` provides `Host`, `make_host` and the
`make_forwarding_host` and `host` fixtures. They are public fixture APIs, so
they carry NumPy-style docstrings.

The `rocky10-forwarding` Molecule scenario sends real packets through the
guard. Run it with `make molecule-scenario-system-rocky10-forwarding` and
remove its guest with `make molecule-cleanup-system-rocky10-forwarding`. Its
`prepare.yml` installs `iproute`, `iputils` and `nftables` and copies
`files/packets.sh`, which builds two network namespaces and sends packets
between them. It enters them with `nsenter`, because `ip -n` and
`ip netns exec` mount `/sys`, which the guest may not do.

### System role scenario

`make site` and `make check` reuse the existing `molecule-dependencies`
preflight to install `ansible/requirements.yml` before invoking the playbook.
Galaxy receives an explicit `-p "$HOME/.ansible/collections"`, so a
controller's configured collection path cannot redirect installation outside
the playbook's lookup paths. Their collection search path keeps the in-tree
collections first and includes installed user and system collections.
`ANSIBLE_SITE_COLLECTIONS_PATH` retains that repository path even when a caller
overrides `ANSIBLE_COLLECTIONS_PATH`; the caller's paths follow it.
`tests/test_make_provisioning.py` executes both targets with local recorder
commands: it proves install order, lookup paths, and that dependency failure
stops before the playbook, without connecting to any host.

The `system` role owns the host inotify allowance in
`/etc/sysctl.d/90-dev-env-inotify.conf`. `ansible.posix.sysctl` persists
`fs.inotify.max_user_instances=512`, applies it immediately, and repairs
runtime drift even when the file is unchanged. `system_inotify_apply` defaults
to true; the rootless scenario sets it to false because inotify quotas are
shared with the host and its `/proc/sys` is not writable. The scenario verifies
the persistent file and idempotence; it does not prove live sysctl application
or a host reboot. The `rocky10-codegraph-daemon` scenario verifies
`LimitNOFILE=4096` both through systemd and the running fixture's
`/proc/<pid>/limits`. Since
[inotify instances are descriptors](https://man7.org/linux/man-pages/man2/inotify_init.2.html),
that cap bounds instance accumulation; the fixture does not test how the real
engine behaves at exhaustion. See the users' guide for the watch-usage decision
and post-provisioning checks.

The role owns `vm.swappiness` the same way, in a second dedicated drop-in,
`/etc/sysctl.d/90-dev-env-swappiness.conf`, rather than sharing the inotify
file. A separate flag, `system_vm_swappiness_apply`, decides live application,
and the rootless scenario sets it false for the same reason: `vm.swappiness` is
not namespaced, so a container write would change the host's policy for every
other process. `ansible.posix.sysctl` reads the current value with
`sysctl -e -n`, rewrites the file only when it differs, and would write the
running kernel and run `sysctl -p` when both `sysctl_set` and `reload` are
true. A task-level `ansible.builtin.assert` precedes every sysctl write,
because the argument spec converts a string for its own type check and would let
`-e system_vm_swappiness=20` reach sysctl. The assertion requires a real
integer in `0`–`200`; the tests below cover the boundary, the default, a group
override and refusal before any sysctl write.

The `system` role also owns the transparent huge page defrag policy
([ADR 015](adrs/adr-0015-build-host-memory-policy.md)). It templates the single
`w /sys/kernel/mm/transparent_hugepage/defrag - - - - <mode>` line into
`/etc/tmpfiles.d/90-dev-env-thp.conf`, after creating `/etc/tmpfiles.d`. With
`system_thp_defrag_apply`, it reads the control's bracketed mode and runs
`systemd-tmpfiles --create` on the drop-in only when that mode differs, so the
running kernel and the next boot share one writer. The rootless scenario sets
`system_thp_defrag_apply: false`, like `system_inotify_apply`, and verifies the
drop-in's single line, ownership and mode, and that
`systemd-tmpfiles --dry-run` parses it. `tests/test_system_role.py` pins the
tasks, the drift guard, the rendered line for every allowed mode, and the
defaults' parity with `meta/argument_specs.yml`.

`tests/test_system_role_swappiness_behaviour.py` deep-copies the production
validation, directory and persistence tasks into a disposable collection role
under `tmp_path`, redirects the drop-in directory and `sysctl_file`, and runs
them through `RoleHarness` with live application disabled. It proves the
persisted bytes for the default and both inclusive bounds, a zero-change second
converge, and refusal before the directory exists for out-of-range, boolean,
float and string values. The persistence cases skip only when `sysctl` or the
`ansible.posix` collection is unavailable. Neither it nor the rootless scenario
proves live application or a reboot; the users' guide owns both operator checks.

#### PSI kernel argument

`tasks/psi.yml` looks for `grubby` with `/bin/sh -c 'command -v'` (the
`command` module does not run a shell, so it cannot call the builtin itself)
and includes `tasks/psi_boot.yml` only when it is found; otherwise it warns, or
stays quiet when `system_psi_enabled` is false, and the run still succeeds. The
silent skip does not mean the argument was removed. The reboot marker tasks sit
inside `psi_boot.yml`, so a host without `grubby` never writes or clears the
marker: one left earlier persists until a reboot empties `/run`.
`tasks/psi_boot.yml` reads `grubby --info=ALL` (`check_mode: false`, because it
only reads) and the running command line, derives the stale boot entries and the
`system_psi_reboot_required` fact, runs `grubby --update-kernel=ALL` with
`--args=psi=1` or `--remove-args=psi=1` only when an entry is stale, and then
includes `psi_token_file.yml` once for `/etc/kernel/cmdline` and once for the
`GRUB_CMDLINE_LINUX` assignment. A separate `debug` task with
`changed_when: true` reports the pending change in check mode, because the
`command` module is skipped there and would otherwise report nothing. The role
has no reboot task and `tests/test_system_psi_role.py` fails if one is added.
The marker lives under `/run` so that a reboot clears it.

Jinja inside a YAML folded scalar is not unescaped: write regular expressions
with single backslashes (`\s`, `\1`), unlike in a double-quoted YAML string.

The internal variables `system_psi_grubby`, `system_psi_running_cmdline_file`,
`system_psi_kernel_cmdline_file`, `system_psi_grub_defaults_file` and
`system_psi_reboot_marker` live in `vars/main.yml` so that tests can redirect
the role. `molecule/rocky10/files/fake-grubby.sh` keeps one `args` line per
fake boot entry beside itself, applies `--args` and `--remove-args` the way
grubby does, and logs each call. The scenario installs it as `grubby`; its two
platforms exercise addition (default) and removal (`sssd_absent` group, with
`system_psi_enabled: false`). `tests/test_system_psi_behaviour.py` runs the
same script and the production task files through `RoleHarness` to prove
addition, removal, a zero-change second converge, check mode, the marker, and
that absent or unparsable sources are never created or rewritten. Neither
proves that a real boot enables PSI; the users' guide owns that check.

[ADR 0028](adrs/adr-0028-psi-kernel-argument-through-grubby.md) records the
real-`grubby` evidence behind the fake's semantics.

PSI costs little: the kernel accounts stalls only on scheduling and reclaim
paths, and the major distributions enable it by default.

#### Journald retention

`tasks/journald.yml` is an ordered include list for validation
(`journald_validate.yml`), marker state (`journald_marker.yml`) and the write
(`journald_persist.yml`). Its validation unit emits the stable
`[system-journald-invalid-size]` token for a bad size grammar, a systemd clamp
(a `SystemMaxUse` below 1 MiB, a `SystemMaxFileSize` below 512 KiB or above the
4 GiB compact-mode cap) and a budget below twice the file size; it emits
`[system-journald-invalid-file-count]` for a non-integer or out-of-range file
count. A read-only `stat` of the drop-in directory runs before any write, and
check mode skips the template only when that parent is absent. The bounds use
the requested byte values; journald aligns the file by up to one page and the
total by up to two pages when it applies the two-file rule. The marker unit
creates the drop-in directory, parses the marker once into a single state fact
(`absent`, `pending`, `changed`, `activating` or `checksum`), queues an
activation from that state, and records pending intent. The persistence unit
renders the four-limit `[Journal]` template. It records the drop-in checksum in
the marker as `pending <checksum>` before every real template write, and clears
it when the post-write checksum is unchanged and the template reported no
change. A template change records `changed <checksum>`, including a mode-only
repair. `pending`, `changed`, a checksum difference or `activating` keeps the
marker, so a write that races an earlier observation and a run that stops
before the handler still retry, while a completed no-op does not restart
journald. A run stopped with `pending` intent schedules one activation, because
the template result is not yet known. When the marker is `activating`,
`pending` or `changed`, or records a checksum different from the drop-in, the
queue task notifies the handler even if the content is already unchanged; this
retries an activation interrupted after a write or a metadata-only repair.
Activation decisions use the marker state and content, not timestamps. The
last-restart stamp records a confirmed activation but is not a retry input. In
check mode the template is skipped only when the parent does not exist; a
metadata-only directory change must not hide a stale drop-in.

#### Journald flush recovery

`tasks/journald_flush_recovery.yml` installs the recovery script, eight modules
under `files/`, in `/usr/local/libexec/df12-journald-flush-recovery/`, which
Python puts on its path because it holds the entry script. The modules split by
reason to change, and because no linted file may exceed 400 lines:

- `journald_flush_policy.py`: the pure decision, with the size grammar and the
  effective settings. It touches no file and runs no command.
- `journald_flush_host.py`: the `Environment` (file adapter, command runner,
  clock, free space, logger, sleep), `Files`, the adapter every file operation
  goes through, and `Paths`, the one place file locations are injected, plus
  every argument vector the script runs.
- `journald_flush_store.py`: the `failed` and `waiting` stamps. A corrupt stamp
  raises `StampError` rather than reading as absent.
- `journald_flush_runtime.py`: the default journal's runtime files, named by
  machine ID, and shedding. Namespace journals are never counted or touched.
- `journald_flush_actions.py`: observing (query-only) and recording a failure.
- `journald_flush_apply.py`: the flush, the restart polling and the check of
  its outcome.
- `journald_flush_messages.py`: the operator-facing text, which is the only
  place naming the role's variables.
- `journald_flush_recovery.py`: the entry point, `run` and its failure
  boundary.

`Paths` says where the files are and `Environment.files` does every operation
on them; no other module calls a file method itself, which
`tests/test_journald_flush_recovery_files.py` checks. A test points `Paths` at
a temporary tree, and may replace `Files` to watch or refuse operations.
`tests/test_journald_flush_recovery_observe.py` checks that the queries write
nothing by stamping the tree with an old modification time first, which catches
a same-size or temporary write. `run` catches `OSError` and `ValueError` (which
include `StampError` and `SizeError`) and reports them through `fail`, so an
unreadable machine ID file or a setting that is not a size ends as a `FAILED`
line and a back-off, not a traceback.

The recovery files are enrolled through the `SYSTEM_JOURNALD_FLUSH_PY` Make
variable in `Makefile`. That variable feeds `PYTHON_PATHS` (Ruff, Pylint and
formatting) and the `ty check` arguments of `make typecheck`. It lists the
`files/journald_flush_*.py` modules and the Molecule fixture
`molecule/rocky10/files/journald_fixture.py`. A module added to the role's
`files/` directory, or another fixture, must be added to the variable, and to
`system_journald_flush_modules` in `vars/main.yml` so the role installs it, or
it escapes lint and typecheck, or is missing on the host.

The role also installs a oneshot service and a timer (templates beside it), and
runs the `systemctl` calls through `ansible.builtin.command` so a stateful fake
`systemctl` can stand in for the manager. The `is-enabled` probe accepts status
4 (no unit file), which a first check-mode run reaches. Validation comes first
and emits `[system-journald-flush-invalid-setting]`. The unit locations and
ownership are internal vars, overridable in tests. Setting
`system_journald_flush_recovery: false` removes the units and script and stops
the timer first.

What journald does, read from `src/journal/journald-server.c` (v257) and
confirmed against a real journald in a container:

- When rotation cannot create a new system journal file, `system_journal`
  becomes null and journald opens the runtime journal, then
  `server_drop_flushed_flag()`. `server_system_journal_open()` tries the system
  journal again only while `flushed` exists (or when a flush is requested), so
  the state is permanent until `journalctl --flush` (varlink `FlushToVar`).
- The state is detected by one `stat`: persistent storage configured (read from
  `systemd-analyze cat-config`, not guessed), `flushed` absent, runtime journal
  files present, and `systemd-journal-flush.service` active or failed (while it
  is pending the state is the normal early-boot one). Free space low enough to
  vacuum persistent files is not the trigger. In a container with the journal
  on a tmpfs and `SystemMaxFileSize=8M`, journald kept vacuuming at 20 MiB and
  10 MiB free, and fell back at 5 MiB free: the trigger is free space below one
  new file, with nothing left to vacuum.
- `server_flush_to_var()` copies every entry in one event-loop dispatch and
  never pings the watchdog, so its duration must stay below `WatchdogSec`, and
  worst case below half of it, because the next ping may be half an interval
  away, so a flush should stay well inside half. Measured at about 100,000
  entries a second on tmpfs: 1.6 million entries in 15 seconds. With
  `WatchdogSec=8`, a flush of that size was killed after about 7 seconds
  (`Watchdog timeout (limit 8s)`), journald restarted and `NRestarts` went up;
  no entry was lost, but the memory-only state persisted.

journald caches the free space of each journal file system for 30 seconds
(`RECHECK_SPACE_USEC`), and a flush vacuums archived persistent files down to
the limit that cache implies. A flush inside 30 seconds of the space being
freed can therefore use the old, small limit and delete older persistent
entries, even though the file system has room. Measured in a container: after
freeing space and flushing at once, every persistent entry written before the
fall back was gone; after waiting 31 seconds, none was. The script cannot see
the cache, so it waits instead (`SETTLE_SECONDS`, 31). The first run that finds
room records a `room` stamp and logs a notice (`START_SETTLE`); runs inside the
window do nothing (`SETTLING`); a run at or after 31 seconds flushes or sheds.
Any run that finds the room gone, or a healthy host, or a successful flush,
removes the stamp. A refusal is not delayed, because it changes nothing. The
Molecule cases run the service as soon as room appears, assert nothing was
flushed, wait 32 seconds, run it again, and assert that no persistent cursor
recorded beforehand is missing. The remaining risk is space lost and freed
again between two runs, less than 31 seconds before the second: the stale stamp
then looks like old room.

The wait bounds the delay after space is freed. The timer sets
`OnUnitInactiveSec` to the interval *I* and keeps the default `AccuracySec` of
one minute, with no `RandomizedDelaySec`, so one run follows the last by at
most *I* + 1 minute. The run that records the stamp is at most that long after
the space is freed, and the run that flushes at most that long after the stamp:
2*I* + 2 minutes in all, about twelve minutes at `5min`, plus the time the runs
take. When *I* is under 31 seconds the next run may be too early, and the bound
is 31 seconds longer. A back-off is outside the bound.

The decision is a pure function of an observation (`decide`), tested without a
host; `run` gathers the observation through an `Environment` of paths, command
runner, clock and logger. Resume threshold: effective `SystemKeepFree` +
runtime journal as it will be flushed + one `SystemMaxFileSize`. A runtime
journal above `--max-runtime-size` is refused, or shed through
`journalctl --directory=<runtime machine directory> --vacuum-size=...`; the
`--directory` keeps the vacuum off the persistent journal, which a bare
`--vacuum-size` would also trim. A vacuum removes archived files only (those
with `@` in the name), so `decide` refuses before deleting anything when the
active files alone exceed the limit. After shedding, `run` checks the vacuum's
exit status, measures the journal again, and decides again on the new
observation; a flush follows only if that is `FLUSH`. Sizes are read with the
grammar of systemd's `parse_size`: terms of a number, an optional fraction and
a suffix, added together (`1.5G`, `1G 512M`). After a flush the script checks
the exit status, that the flag exists, that no runtime file remains and that
journald's `InvocationID` is unchanged, waiting up to ten seconds for a
restarted journald to be active again before comparing. Every failure writes a
`failed` stamp, and a failure inside the back-off window is silent. Lines go
through `syslog(3)`, not stdout: a flush that kills journald breaks the
service's stdout stream, and the failure line is the one a person needs;
`/dev/log` survives the restart.

Tests: `tests/test_journald_flush_recovery.py` (size grammar, effective
settings, `decide`), `tests/test_journald_flush_recovery_properties.py`
(Hypothesis invariants of `decide`, `parse_size` and the default reserve),
`tests/test_journald_flush_recovery_run.py` and
`tests/test_journald_flush_recovery_shed.py` (`run` with a fake host: the
flush, shedding, namespaces and the failure boundary),
`tests/test_journald_flush_recovery_observe.py` (the queries write nothing),
`tests/test_journald_flush_recovery_files.py` (every file operation goes through
`Environment.files`), `tests/test_journald_flush_fixture.py` (the Molecule
fixture uses up the room while journald writes),
`tests/test_system_journald_flush_role.py` (defaults, argument specs,
templates), `tests/test_system_journald_flush_behaviour.py` (the tasks through
Ansible with a stateful fake `systemctl`). The `system` Molecule scenario
drives a real journald on its `sssd_absent` instance
(`tasks/flush_recovery.yml` and the `flush_*.yml` cases it includes, with
`files/journald_fixture.py`): a tmpfs stands in for the full disk, the fixture
writes until journald logs to `/run` only, and the cases cover a healthy host
(silent), waiting (one `waiting` line), flushing once there is room, an
oversize journal refused and shed (the persistent journal untouched), and a
flush that outlasts a four-second watchdog (`FAILED`, journald restarted, back
off, judged for either outcome because a fast host may finish inside the
watchdog). The cases stop the timer first so it cannot flush the fixture
between steps, and the shed case checks every persistent cursor survives. The
fixture undoes every change it makes in an `always` section, which also starts
the timer again.

`tasks/journald_restart.yml` is the handler entry point: a read-only service
probe, the activation actions, the named confirmation decision and the final
asserts/bookkeeping. It probes `systemctl is-active`, writes `activating` into
the pending-activation marker before touching the service, invokes
`systemctl try-restart` only for an active unit, and then probes again: a
successful restart is not proof that the unit stayed up. A `failed`
post-restart state stops the play and leaves the marker and stamp untouched,
while `inactive` is accepted as an operator stop that raced the restart. A
`failed` unit is started before a fresh probe, and the start must confirm
`active`; any other result stops the play and leaves the marker. The failed
branch is a deliberate service-start contract, not only a retry of the role's
own restart: a failed journal daemon is a fault to recover, even when the
failure predates the run, while `inactive` is an operator stop that is left
alone. The handler writes the stamp and clears the marker only when the fresh
post-restart probe confirmed `active` or `inactive`, the original probe was
`inactive`, or the recovery start confirmed `active`. A failed, unknown or
empty probe leaves the marker so a later run retries; `try-restart` also
preserves a stop that races the probe. The internal paths, ownership, marker
and stamp locations live in `vars/main.yml`, so the tests can redirect them
through extra vars.

`tests/test_system_journald_role.py`,
`tests/test_system_journald_dropin_tasks.py` and
`tests/test_system_journald_restart_role.py` pin the static task contract;
`tests/test_system_journald_behaviour.py`,
`tests/test_system_journald_recovery_behaviour.py`,
`tests/test_system_journald_interruption_behaviour.py` and
`tests/test_system_journald_limit_validation.py` execute the production tasks
and handler through `RoleHarness` with a logging fake `systemctl`. The property
tests in `tests/test_system_journald_properties.py` exercise the declared size
grammar, bounds and floor expressions over generated inputs. `verify.yml` owns
the root-owned persisted file, the operator fixture and the merged `cat-config`
precedence; it does not prove live daemon consumption, elapsed retention or
reboot persistence. [ADR 0023](adrs/adr-0023-journald-retention.md) records the
retention decision.

`build_limits_user` adds `MOLD_JOBS=1` to the handover's environment and to
Claude's `env` and Codex's `shell_environment_policy.set` while
`build_limits_user_serialize_mold_links` is true; a false toggle omits the
entries, because the handover refuses empty `environment_d` values. The
handover retires a recorded setting that leaves `handover_settings`, restoring
its earlier value, and reloads the user manager through `handover_systemctl`
when it writes or removes an `environment_d` file. The site's
`test_build_limits_user_mold_jobs.py` renders the role variables with Ansible's
templar for both toggle values, `tests/test_buildlimits_handover_role.py`
exercises retirement and the reload with a recorder in place of `systemctl`,
and the standalone package's group tests guard that the supervisor passes the
caller's `MOLD_JOBS` through on cached and direct launches.

mold locks `$XDG_RUNTIME_DIR/mold-lock`, or `/tmp/mold-lock-<user>` without
that variable. The standalone buildlimits package gives every admitted compiler
with `MOLD_JOBS=1` the supervisor's `mold_lock_dir`, the owner's runtime
directory, and leaves other environments untouched. `build-limits-supervisor`
exits 2 at start-up, before taking its singleton lock, when it cannot open and
lock `mold-lock` there as mold does, or the lock is not a regular file;
contention with a running link is not a fault, and a relative `mold_lock_dir`
is a configuration error. The standalone package's mold-lock tests hold the
lock in a private directory and link real programs with mold from callers with
no, the same and another `XDG_RUNTIME_DIR`, asserting that each waits while a
control using its own runtime directory does not; it skips without `cc` and
`ld.mold`.

The system role scenario lives at
`ansible/ansible_collections/df12/workstation/roles/system/molecule/rocky10/`.
The `sssd_installed` fixture installs `sssd-common`, while `sssd_absent` removes
`sssd-common`. `prepare.yml` removes `/var/log/sssd` before convergence for
both fixtures. The installed fixture restores the RPM-owned directory, and
`verify.yml` checks `sssd:sssd`, mode `0770`, and the policy-default SELinux
context. The absent fixture's verify step proves that the directory remains
absent. The scenario has an idempotence converge. The
`ansible/ansible_collections/df12/workstation/roles/system/molecule/rocky10/collections.yml`
file requires `community.general` and `ansible.posix`, which Molecule installs
during dependency setup.

Run the focused scenario through the locked `tools/molecule` project. The
commands below change into a role directory, so the project and the uv store
are named from the repository root:

```bash
repository_root=$(git rev-parse --show-toplevel)
cd ansible/ansible_collections/df12/workstation/roles/system
MOLECULE_INSTANCE_SUFFIX="$(id -un)-$(git branch --show-current | tr '/' '-')-manual-$$" \
UV_CACHE_DIR="$repository_root/.uv-cache" \
uv run --locked --project "$repository_root/tools/molecule" --python 3.12 \
  --extra podman molecule test -s rocky10
```

Use `--extra docker` on a Docker-only host; the extras are mutually exclusive.

Run every role scenario through Podman with:

```bash
make test-podman
```

Molecule is intentionally a full commit gate, not the fastest edit-test loop.
Use focused scenario commands during development and reserve `make test-podman`
for the pre-commit check:

```bash
repository_root=$(git rev-parse --show-toplevel)
locked_molecule() {
  UV_CACHE_DIR="$repository_root/.uv-cache" \
    uv run --locked --project "$repository_root/tools/molecule" --python 3.12 \
    --extra podman molecule "$@"
}
cd ansible/ansible_collections/df12/workstation/roles/uv_tools
locked_molecule converge -s rocky10
locked_molecule verify -s rocky10
```

Use `make test-podman` (or `make molecule`) instead of invoking role scenarios
directly when multiple coding agents may run tests on the same VM. The Makefile
assigns a unique `MOLECULE_INSTANCE_SUFFIX` to each run, capped at 40
characters so the longest platform prefix (`coderabbit-cli-rocky10-`) keeps
container names within the 63-character DNS label limit, and the Podman
scenarios append that suffix to their platform names. A 64-character name can
be accepted by Podman but make Python's hostname lookup reject the label;
Ansible may then omit platform facts such as `ansible_architecture` while its
gathering task reports success. The bounded scheduler derives a separate suffix
for each scenario by reserving an ordered token and, whenever sanitizing or
truncating the identity would lose information, a digest of the raw top-level
identity. This keeps concurrent agents and scenarios from reusing container
names, suffix-scoped fact caches, or Molecule inventories. The scheduler passes
the derived suffix and its cleanup-ownership marker as assignments on the child
Make's own command line, so a command-line or inherited `MAKEFLAGS` value on
the outer invocation cannot replace them. `MOLECULE_EPHEMERAL_DIRECTORY` stays
scheduler-owned: the `molecule` and `test-podman` entry goals, and a private
target the scheduler marked as its own, refuse a command-line value at parse
time. For focused manual scenario runs, set both identities explicitly:

```bash
MOLECULE_RUN_ID="manual-$$"
MOLECULE_INSTANCE_SUFFIX="${MOLECULE_RUN_ID}" \
MOLECULE_EPHEMERAL_DIRECTORY="${HOME}/.ansible/tmp/dev-env-rocky-molecule-state/${MOLECULE_RUN_ID}" \
locked_molecule test -s rocky10
```

`locked_molecule` is the shell function defined above, so the scenario runs the
same locked Molecule as `make test-podman`.

The `infra_tools` scenarios keep their instance alive for a retained-instance
experiment. `make molecule-scenario-infra-tools-rocky10` (and its
`rocky10-update` twin) destroys any stale instance, runs the complete scenario
with `--destroy=never`, then runs
`tests/test_infra_tools_retained_prepare_behaviour.py` against the container
the scenario kept. The experiment forces preparation on that instance, verifies
an unchanged rerun preserves the settled fixture, changes one fixture version
and checks that only its own archive is rebuilt, and rebuilds a deliberately
corrupted archive. Run the same phases by hand with a private base
configuration that reduces each action to the step it names, because the
scenario's own sequences would destroy and recreate the instance:

```bash
locked_molecule --base-config ./check-only.yml prepare -s rocky10 --force
locked_molecule --base-config ./check-only.yml check -s rocky10
```

The base configuration needs `scenario.check_sequence: [check]` and
`scenario.converge_sequence: [converge]`; a version change travels through
`ansible.executor.args.ansible_playbook: ['--extra-vars', '@<absolute file>']`
and must leave `MOLECULE_INSTANCE_SUFFIX` and `MOLECULE_EPHEMERAL_DIRECTORY` as
the scenario set them, so the experiment addresses the same container and its
own state directory.

Keep every new Podman-backed `molecule.yml` platform name suffixed with
`${MOLECULE_INSTANCE_SUFFIX}`. Do not use shell-style default expansion in
Molecule platform names; Molecule interpolates environment variables rather
than running those names through a shell.

Keep Molecule scenarios fast without weakening their behavioural coverage:

- Use `pre_build_image: true` and fake local CLIs or release fixtures instead
  of live network installers where the role contract permits it.
- Put fixture scratch paths on `/tmp` tmpfs, but keep persistent package caches
  outside containers and let the host package managers serialize access
  normally.
- Keep fact gathering disabled when the scenario can provide deterministic
  fixture values directly, and otherwise scope it with `gather_subset`.
- Use Molecule's suffix-scoped JSON fact cache, so idempotence does not pay for
  the same setup data twice when facts are genuinely required.
- Prefer explicit fixture variables over broad fact gathering for Podman
  connection details that are fixed by the scenario, such as
  `ansible_user_id: root` for root-owned containers.
- Do not disable Ansible pipelining in scenario-local `config_options` unless a
  role has a documented incompatibility.
- Do not use timetravel tools such as `freezegun` for Podman lifecycle waits.
  Container creation, deletion, and connection readiness are real external
  state transitions. Use injectable retry delays only for code that explicitly
  sleeps as part of the unit under test.
- Let `make test-podman` own bounded scenario parallelism. Its default is
  `max(2, min(10, nproc // 3))`, and `MOLECULE_JOBS=1` restores serial
  execution. Do not run it through external `make -j`, invoke its private
  scenario targets concurrently, or overlap it with another repository gate.

The Molecule scenarios use Podman with the `quay.io/rockylinux/rockylinux:10`
image. They cover the `packages` role's requested RPM set; the `shellcheck`
role's pinned upstream binary install path; the `sccache_user` role's
user-local cache and agent configuration files; the `agent_tools` role's skill
distribution fixtures; the `uv_tools` role's uv install loop with a fake uv
fixture, including executable PATH checks for Ansible workflow tools and the
`molecule-plugins[podman]` dependency for Molecule's Podman driver; the
`node_packages` role's Bun global install flow with a fake Bun fixture,
including trusted postinstall handling for `css-view` and a run of the managed
`tsc --version`, which `fake-bun.py` answers; the `paths` role's managed PATH
precedence for login shells; the `coderabbit_cli` and `cursor_cli` roles' local
installer fixtures; the `rustup` role scenario, which verifies the stat-based
Cargo detection path, pinned rustup-init download, non-login-shell PATH
behaviour, and idempotent skip after the bootstrap pass; the DeepSeek-TUI role
scenario, which uses a fake Bun fixture with file locking around its JSONL
command log and verifies persisted package metadata plus rendered DeepSeek-TUI
configuration after the idempotence pass; the `user` role scenario, which seeds
the managed owner user into an unrelated group before installing `mock`, then
verifies the converge appends the `mock` group without dropping the seeded one
and that the owner can run `mock --print-root-path` through its group-gated
consolehelper wrapper; and the goose role scenario, which installs a fake
`goose` binary so the installer's `creates` guard is satisfied and then
verifies the rendered `config.yaml` extensions, `.goosehints` managed block,
plugin `hooks.json`, recipe YAML files, and skill directory after the
idempotence pass. The `.github/workflows/molecule.yml` workflow runs the same
`make test-podman` gate on a Podman-capable GitHub Actions runner for pushes to
`main` and pull requests.

### Property-based testing with Hypothesis

[Hypothesis](https://hypothesis.readthedocs.io/) is a required test dependency.
It is declared in the locked `tools/molecule-bdd` project, which the `test` and
`typecheck` Makefile targets run through, so the type checker resolves
Hypothesis strategy types and the test runner discovers `@given`-decorated
tests. The `scripts` test lane and the duplication-gate lanes, which run their
own deliberately pinned environments, still request it with `--with`.

The agent-config collection's `test_manage_named_json_entry_properties.py`
properties cover named-entry JSON idempotency and preservation of unrelated
entries. Its `test_manage_custom_model_properties.py` properties cover
idempotency, replacement by an existing model key, and preservation of
unrelated models during insertion or removal. Its
`test_claude_code_mcp_properties.py` properties drive the `claude_code_mcp`
module with generated stdio definitions and seeded `.claude.json` documents: an
identical second present run reports no change and preserves the file bytes, a
real write preserves every unrelated top-level value and peer server, and
removal deletes only the selected server before repeating idempotently. Keep
`max_examples=50` for these eight filesystem properties.

pytest's `tmp_path` and `monkeypatch` fixtures are function-scoped, so one
fixture instance is shared by every generated example in a `@given` test. Two
isolation approaches are in use. A test that keeps `tmp_path` resets the file
between examples and suppresses `HealthCheck.function_scoped_fixture`, naming
`HealthCheck.too_slow` beside it, as the named-entry and custom-model
properties do. A test that needs a clean directory allocates a
`tempfile.TemporaryDirectory()` inside each example instead, as the
`claude_code_mcp` properties do. This local choice does not set a
repository-wide Hypothesis policy or make a performance claim.

#### `HealthCheck.too_slow` is suppressed for the suite

The check times the drawing of the first examples on the wall clock, so on a
loaded host it can report a stall instead of a slow strategy, as the
per-example deadline does. Hypothesis's own CI profile suppresses it, which
left only developers' machines to fail. `make test` has to pass on a loaded
host, and a suppression added test by test leaves the next test to find the
failure again, so [the suite's profile](#the-hypothesis-profile) suppresses it.
No test needs to suppress it for itself, unless the test passes a list of its
own, which replaces the profile's and so repeats `HealthCheck.too_slow`.

What is lost is the warning that a strategy is slow on every draw. A strategy's
cost is judged instead from the output of `--hypothesis-show-statistics` or
from the time that the test takes, and a slow strategy is made cheaper.

Property-based tests live in
`tests/test_coderabbit_cli_installer_properties.py`,
`tests/test_coderabbit_cli_installer_home_paths_properties.py`, and
`tests/test_coderabbit_cli_installer_alias_properties.py`. They cover
deterministic Python helpers imported from
`ansible/ansible_collections/df12/agent_configs/plugins/module_utils/coderabbit_install.py`,
including retry parsing, elapsed-time normalization, home-directory expansion,
download retry sequencing, and the published `cr` alias. Add new
`@given`-decorated tests to these files whenever new deterministic installer
helpers are introduced.

The home and alias properties share the strategies in
`tests/coderabbit_installer_path_strategies.py`. Running the installer
properties by themselves exercises only part of the coverage, so the focused
command names all three modules:

```bash
uv run --locked --project tools/molecule-bdd --python 3.12 pytest -v \
  tests/test_coderabbit_cli_installer_properties.py \
  tests/test_coderabbit_cli_installer_home_paths_properties.py \
  tests/test_coderabbit_cli_installer_alias_properties.py
```

The retry-budget property drives raw `CODERABBIT_DOWNLOAD_RETRIES` strings
through `parse_retry_count()` and `download_file()` and asserts the exact
failed-attempt count. Invalid or blank values select three attempts,
nonpositive values select one, and values above ten select ten. The typed
Ansible module rejects nonpositive values instead of normalizing them. A
companion property proves a failure that writes no bytes at all leaves no
destination file, which is separate from the partial-write case where
`download_file()` deliberately leaves cleanup to its caller's staging
directory. Home properties stub `pwd.getpwnam` for named-user expansion and
generate HOME names and path spellings with spaces, Unicode, repeated
separators, and spellings both with and without a trailing separator. The alias
property runs the installer subprocess in a fresh isolated root for each
generated install-directory form (absolute, relative, and owner tilde), asserts
`cr` is a symlink whose relative target is `coderabbit`, and checks the
resolved target. Follow the guidance in the CodeRabbit CLI Role section of this
guide for path-edge cases to cover (spaces, Unicode, symlinks, trailing slashes,
`~user` forms).

Feature-flag matrices with a small finite state space should use explicit
`pytest.mark.parametrize` coverage instead of sampled property tests. The
agent_tools flag matrix has 32 combinations and is covered by
`tests/test_agent_tools_feature_flags.py`, so each combination runs exactly
once and review can see the intended exhaustive coverage directly.

### Integrate descriptor headroom with admission safety

The issue #255 rebase onto `57026344cb30c8af381af93b67ff3032557b13c8` retains
issue #254's configurable supervisor `LimitNOFILE`, manager and kernel ceiling
preflight, and running-process limit verification. Higher limits supply
headroom; queue budgeting and relocation remain responsible for safe admission.
The cache keeps its inherited limits and starts after supervisor readiness. A
changed limit is applied by the supervisor's graceful restart. The status
document's descriptor fields are documented with the package, in the
[buildlimits developer's guide](https://github.com/leynos/buildlimits/blob/main/docs/developers-guide.md).

The combined Molecule verification changes its disposable supervisor limit only
after every pressure request completes, all tokens return, and both fixture
services are stopped. Its later group-membership refusal keeps that verified
limit unchanged, so it exercises credential verification independently of the
restart-required settings guard.
