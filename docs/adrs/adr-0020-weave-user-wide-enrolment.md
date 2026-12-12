# ADR 0020: Enrol reviewed source types in Weave user-wide

Renumbered from 0011 on 2026-11-23 (duplicate number).

## Status

Proposed. Once accepted, it supersedes the activation decision in
[ADR 010](adr-0010-weave-repository-opt-in.md); the `v0.5.1` installation
contract, driver registration and validation guidance in ADR 010 remain in
force. This decision changes provisioning policy; it does not assert that a
managed host has converged or that upstream merge regressions have been fixed.

## Context

ADR 010 kept the Weave merge driver registered globally but removed every
global activation, leaving enrolment to each repository's `.gitattributes`. On
a host converged under that policy, `~/.config/git/attributes` was empty,
`core.attributesFile` was unset and `git check-attr merge` reported
`unspecified` for Rust sources in repositories without their own attributes
(issue 227). An eleven-branch stack rebase of such a repository therefore never
invoked Weave: a configuration conflict and a semantic conflict in a Python
test were both left to Git's line merge.

The role also asserted that no global line selected the driver, so an operator
who added one by hand failed the next converge. Estate-wide Weave had no
managed path and a manual path that provisioning rejected.

The corruption history in ADR 010 still applies. The reported clean-exit
failures included Markdown damage, and data or lock files gain little from
entity-level merging while being easy to corrupt silently. Weave `v0.5.1`
parses many of those formats, so an extension list derived from Weave's
language support would enrol them too.

## Decision

The `weave` role writes a managed, marker-delimited block to the global Git
attributes file selecting `merge=weave` for each extension in
`weave_global_merge_extensions`. The default enrols `rs`, `py`, `ts` and `tsx`:
the reviewed source languages the estate actually merges. The block uses the
marker `weave user-wide enrolment`, distinct from the legacy
`weave merge driver` marker the role still removes, so the legacy removal can
never delete the enrolment.

The target file is the one Git reads: `core.attributesFile` when it is set,
otherwise `$XDG_CONFIG_HOME/git/attributes`, falling back to
`~/.config/git/attributes`. The role requires that resolved path to be
absolute: a relative `core.attributesFile` or a relative `XDG_CONFIG_HOME`
fails the converge, because it resolves differently in every working directory,
and the failure names whichever setting produced it. Legacy removal and
enrolment act on this same file, so historical lines in a custom
`core.attributesFile` are cleaned too; a default-path file that Git no longer
reads is inert and left alone.

Enrolment is enforced by observation, not by file content. After writing the
block, the role initializes an attribute-free scratch repository and requires
`git check-attr merge` to report `weave` for every enrolled extension. A hand
removal is rewritten by the next converge; a later global line that overrides
the block, such as `*.rs -merge`, fails it. Check mode writes nothing and skips
the probe.

Enrolled extensions must be bare and lower case, because Git matches attribute
patterns case-sensitively. Data, Markdown and lock files are refused user-wide.
The role validates the extension list against
`weave_global_merge_refused_extensions` in `vars/main.yml`, case-insensitively:
`csv`, `json`, `json5`, `jsonc`, `lock`, `markdown`, `md`, `mdx`, `toml`, `xml`,
`yaml` and `yml`. The list lives in role vars rather than defaults so
inventory cannot quietly override it. A repository may still enrol such paths
through its own attributes after review.

Legacy removal is retained. The historical marked block is removed whole, and
every markerless historical line for an extension that is not currently
enrolled is removed in a single pass, including duplicates. Markerless lines
for enrolled extensions are left in place: they select the same driver as the
managed block, and removing them would strip the managed block's identical
lines on every converge.

The role registers the driver before enrolling anything, and asserts that the
canonical `~/.cargo/bin/weave-driver` is executable before it enrols. The site
play already runs `rust_crates` before `weave`. The focused `ansible/weave.yml`
playbook removes legacy activation first, because removal only narrows
enrolment and must not wait on a successful installation, then installs and
verifies the tools, then applies the role. The driver name becomes
`Entity-level semantic merge (user-wide enrolment)`.

Legacy removal lives in `roles/weave/tasks/legacy.yml`, which the role runs
first, and enrolment in `roles/weave/tasks/attributes.yml`. Driver registration
stays in `tasks/main.yml`, which uses `community.general.git_config`.

Removal beyond the marked block is one call to
`df12.agent_configs.weave_attributes_cleanup`. The role supplies the resolved
attributes path and three typed vectors: the historical extensions it removes,
the extensions currently requested, and the refused extensions. The module
computes the removable set as those that are not requested or are refused,
reads the file once, removes every exact `*.<extension> merge=weave` line for
that set, and replaces the file at most once. The role reduces the inventory
value to a list of strings before the call, because the module enforces its
typed inputs: an invalid value such as a mapping or a list with a null element
still reaches cleanup with the membership the previous Jinja loop applied, so
removal happens before validation fails the converge. It preserves every other
byte, including operator lines, comments, other drivers, near matches, newline
style and a missing final newline. It follows a symlink to replace its target,
preserving ownership and mode, and resolves that target once, checking it again
after the replacement, so a link retargeted before or during the replacement
fails instead of writing the wrong file. A missing file and an empty removable
set are no-ops. Validation still runs in `attributes.yml`, after removal, so a
refused extension requested by an invalid inventory is removed. The module
lives in `df12.agent_configs` under the boundary in
[ADR 002](adr-0002-collection-boundary.md): it carries no site policy and takes
every extension list as an input. The behaviour suite converges these task
files against a scratch home with real Git, so they may use any module it can
resolve.

## Consequences

Ordinary repositories merge enrolled source types through Weave without any
per-repository change. Every such merge is subject to the validation guidance
in the deployment guide (held in the site repository): per-replay compiler
checks, captured driver diagnostics and an independent audit of the result.

Repositories keep a documented bypass, because repository attributes take
precedence over the global file. `*.rs !merge` in `.git/info/attributes`
returns Rust files to `merge.default`, which is Git's text merge unless
configured, for one clone; `*.rs merge=text` in `.gitattributes` does so for
every clone. A command-scoped `merge.weave.driver` override bypasses Weave for
one unattended rebase without editing any attributes.

A global line that disables an enrolled type now fails provisioning, so an
operator who wants less enrolment changes `weave_global_merge_extensions`
rather than editing the managed file. An operator who wants data or Markdown
enrolled must do so per repository.

The `weave-git-merge` skill and its contract test live in
`leynos/agent-helper-scripts` and still describe repository-level activation.
They need a matching update there; this repository does not change them.

Today's observability for the Git-to-Weave merge path is the JSON event that
the driver emits to stderr for each invocation (`WEAVE_EVENT=1`), together with
the converge failing, with a message naming what Git resolved, whenever
enrolment does not hold. This change deliberately does not implement bounded
invocation-count, duration, outcome or failure-category metrics, or invocation
correlation (the span equivalent), for the merge driver. That work is tracked
by the open issue site issue 186 ("Add generic process observability for Weave
merge-driver execution") and is an accepted, documented exception to this ADR
rather than something this ADR delivers. `#186` must not be read as implemented
or validated here.

Hosts migrating from ADR 010 gain enrolment on their next converge. Hosts still
carrying markerless legacy lines keep only those for enrolled extensions;
legacy data and Markdown lines are removed.
