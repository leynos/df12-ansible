# ADR 0021: Gate the repository on a pinned code-duplication detector

Renumbered from 0014 on 2026-11-23 (duplicate number).

## Status

Accepted on 2026-10-10. Adopts the code-duplication gate as a blocking part of
`make lint`.

Update, 2026-11-14: the vendored gate scripts, their tests, the
`make install-nose` and `make duplication-test` targets, and the detector pins
in the Makefile and CI were replaced by the `df12-duplication` command from
`df12-python-lints`, run locally through `make duplication` and in CI through
the shared-actions `df12-duplication` action. The decision to run the gate, the
scan scope and the exception contract stand; `[tool.nose] version` is now the
only detector pin, and the implementation notes below describe the earlier
vendored form. The scan now runs with `top = 0`: every reported family is
adjudicated, either refactored away or recorded with a specific reason.

Amended by ADR-0030 (2026-12-31): see [Amendments](#amendments).

## Context

Repeated logic in this repository has been found by review rather than by
tooling. The known cases are the twinned package modules in the `agentic` and
`packaging` collections, tracked as issues site issue 171, site issue 129 and
site issue 174. Each was found after the fact, and nothing in the local gates
or continuous integration would have reported the next one.

This repository has no Rust source. Its Python surface is uv-managed packages
under `python/`, maintenance scripts under `scripts/`, and Ansible collection
plugins under `ansible/ansible_collections/*/*/plugins`.

The estate has already run the detector competition and recorded the outcome.
`leynos/episodic` selected nose and documented the decision in its ADR-021,
merged as [PR #276](https://github.com/leynos/episodic/pull/276) at revision
`d9e5ac0d254f375e2986f52d91a3b88c117c833b`. That decision stands here by
reference; this repository does not rerun the comparison, and adopts none of
the alternatives that were considered and rejected there.

## Decision

### Detector

Use [nose](https://github.com/corca-ai/nose) at the pinned release `0.20.0`,
installed by `cargo-binstall` into `.tools/nose/nose`. nose is a Rust clone
detector, unrelated to the older Python `nose` test runner; the PyPI package of
that name is not involved and must not be installed.

The scanner is not published on crates.io, so `cargo-binstall` installs
`nose-cli@0.20.0` in Git source mode from the pinned
`https://github.com/corca-ai/nose` repository. Compilation fallback and
unapproved third-party binary sources are prohibited: the installer passes
`--disable-strategies compile,quick-install`. If no trusted artefact is
available for the platform, provisioning fails loudly rather than substituting
an unverified binary or a locally compiled one. `CARGO_BINSTALL` is overridable
for an offline or otherwise pinned installer.

The installed binary must report exactly `nose 0.20.0`. The version is checked
after installation and again before every scan, so a discovered or cached
binary of another version fails the gate rather than running it. A correct
version makes the install a no-op.

### Scan scope

`[tool.nose]` in `pyproject.toml` is the single authoritative configuration.
The gate scans four maintained production roots together, in one detector
invocation, so a family spanning two roots is still reported as one family:

- `scripts`
- `ansible/ansible_collections/df12/agent_configs/plugins`
- `ansible/ansible_collections/df12/packaging/plugins`
- `ansible/ansible_collections/df12/buildlimits/plugins`

Test trees, Molecule fixtures, caches, and build output are outside the scan.
They are first-party code, but their parallels are deliberate fixtures rather
than duplicated logic, and a gate over them would report its own scaffolding.
The omission is recorded here rather than left implicit.

Three of the four roots contain no test tree, so their exclusion is structural.
`scripts` is the exception: `scripts/tests` sits inside it and the root alone
would sweep it in, so `[tool.nose].exclude` names `**/tests/**`. Exclusion
patterns are gitignore-style and anchored at the repository root. A contract
test in `tests/test_toolchain_pin_contract.py` holds the two halves of the
scope together: a root that is a test tree's ancestor must be covered by an
exclusion, so widening a root cannot silently re-admit test scaffolding.

The detector fails closed on a root that does not exist, so a mistyped or
deleted path cannot present itself as a clean scan.

### Channels and thresholds

All three channels are pinned explicitly rather than left to the detector's
defaults: `syntax` for verbatim (Type-1) clones, `semantic` for exact
fingerprints (Type-4), and `near` for fuzzy (Type-3) clones.

The semantic channel is a limited, witness-backed check. It does not find every
Type-4 clone, and the gate does not claim that it does.

`min-size = 24` is expressed in nose's intermediate-language tokens, not in
Python lines or abstract syntax tree nodes, so the number does not correspond
to a line count a reviewer would estimate by eye.

### Ranking budget

`surface = "all"` widens the reported surface to families nose keeps off its
default dashboard. It does not make `top = 30` exhaustive.

`top = 30` is a **ranking budget, not a completeness guarantee**. The gate
adjudicates the 30 highest-ranked families before exceptions. Allowed families
still occupy surface places, so a family that a reasoned exception silences
prevents a lower-ranked family from being adjudicated in the same run.

The population is larger than the budget: dropping only `top` and re-running
the same roots, channels and `min-size` measured 72 families on the tree where
the gate was adopted. That number is a property of that tree rather than a
constant -- the detector re-partitions families on every edit, so the gap is
re-measured rather than remembered -- and it is not a completeness guarantee
either, because the semantic channel does not find every Type-4 clone.
Lower-ranked duplication is therefore reported, not enforced. The budget is
raised only with a documented repository-specific reason, and never lowered,
nor the thresholds raised, to obtain a green run. Two consequences follow, and
both are recorded in the developer guidance: a family can enter the ranked
surface because a higher-ranked one was removed, and an exception whose family
leaves the surface is reported as unmatched rather than deleted.

### Exception contract

Exceptions are reasoned entries in `[tool.duplication_gate.allow]`, matched by
location rather than by line span or detector identifier:

```toml
[[tool.duplication_gate.allow]]
members = ["scripts/a.py::operation", "scripts/b.py::operation"]
reason = "A specific, reviewed explanation of why these remain separate."
```

An entry sets exactly one of `unit` (one key) or `members` (at least two). Keys
are repository-relative POSIX globs with an optional `::name` suffix that must
match an exact reported unit name; a fragment with no name is never matched by a
`::name` key. A key that normalizes to no path at all -- `.`, `./`, `././` --
names nothing and is refused. One entry must cover **every** location of a
family: a new member outside the entry's keys blocks the gate rather than being
absorbed by it. Reasons must be non-blank and entries are matched whole, so no
two entries may name the same key set: with nothing but prose to tell them
apart, neither could be reported as unused. The loader enforces that rather
than leaving it to review, because the failure is self-concealing -- a
duplicated entry matches on every run, so it can never appear in the
unmatched-entry report that exists to catch exactly this staleness. Two entries
are one key set when their *keys* are equal as a set, whatever order they are
written in and whichever of `unit` or `members` spells them. The writer
enforces the same rule rather than only the loader: a second
`make duplication-allow` write for a key set already recorded revises that
entry's reason in place, so the writer cannot produce a manifest the loader
then refuses.

Matching reads **only the keys**, so an entry's scope is its keys and nothing
else. A key whose first path segment contains a wildcard is rejected outright,
rather than left to review. The policy is deliberately the conservative one:
`ans*/*.py` stays selective while `*/*.py` does not, and the two are hard to
tell apart at a glance, so no first-segment wildcard is admitted instead of
judging each key's reach. That is a policy choice, not a claim about matching
-- a leading wildcard does not by itself make a key repository-wide. A wildcard
deeper in the key still scopes the entry to one directory through the
root-anchored match and is permitted.

The gate reports stale entries so resolved duplication does not leave dead
configuration behind. Absence from a capped ranked report means "unmatched in
this scan", not proof that the duplication disappeared, so a removal is
confirmed by source inspection or an adequately widened scan rather than
deleted on the strength of one run.

### Gate behaviour

The gate keeps policy, persistence, detector execution, report validation,
atomic file replacement, and command-line composition in separate modules.
`nose_schema.py` owns normalized findings and report validation;
`nose_detector.py` owns configuration, version checks, and process execution;
`duplication_policy.py` owns key validation, family matching, and finding
partitioning without filesystem or TOML dependencies;
`duplication_allowlist.py` adapts TOML to policy entries and persists updates
under a lock; `atomic_write.py` owns the neutral temporary-file replacement; and
`duplication_gate.py` composes those boundaries for the CLI. Policy tests
import the policy and report model directly, while persistence and command
tests exercise their respective adapters.

Exit status is `0` when clean or fully allowed, `1` when unsuppressed families
remain, and `2` for a configuration or tool error. A missing or wrong-version
binary, a timeout, a failed command, malformed JSON, or an invalid report shape
all fail closed with an actionable diagnostic; none of them can present as an
empty findings list or a skipped check.

`NOSE_BIN` overrides the binary path, resolved against the repository root.

### Commands

- `make duplication` provisions the pinned binary into `.tools/nose` and runs
  the blocking gate.
- `make duplication-allow FIRST='path[::name]' [SECOND='path[::name]'] REASON='...'`
  records one reasoned exception, revising an entry that already covers the
  same key set rather than appending a twin. `FIRST`, `SECOND` and `REASON` are
  read from the make command line only, never from ambient environment
  variables, and the values pass through quoted so a reason containing spaces,
  quotes, dollar signs or command-substitution text is stored literally.

`make lint` depends on `duplication` and runs the gate as one of its tiers, so
the check blocks the canonical local and continuous-integration lint step.

### Tooling environment

The gate and its tests run under an isolated uv-managed CPython 3.14 with only
their own two dependencies. The wrapper declares that interpreter floor itself.
It never imports the application, so running the gate does not require
installing the packages, building native extensions, or starting services, and
the application's Python floor, interpreter matrix, and runtime dependencies
are unchanged. Gate helper tests use an injected command runner or a stub
executable rather than downloading the detector.

The helper uses `fcntl.flock` and POSIX directory operations, so the gate is a
Linux and WSL developer and continuous-integration concern. This repository's
supported platforms are unchanged, and native Windows gate operation is not
claimed.

## Consequences

- A new copy of existing logic fails `make lint` unless it is extracted or
  covered by a reviewed exception, so repetition is now found by the gate
  rather than by review.
- Adjudication is real work. The first adoption pass resolved the ranked
  surface by extracting genuinely shared logic into new module utilities
  (`skill_resources`, `skill_specs`, `mcp_server_params`,
  `mcp_server_definition`, `key_paths`, `ci_subcommand`) and editing the
  modules that had carried the copies, and by recording reasoned exceptions for
  families that must stay parallel.
- The gap between the adjudicated surface and the measured population is a
  permanent limitation of the ranking budget, not a defect to be fixed by
  raising `top` in passing. Measured on the adoption tree it was 72 families
  against 30 adjudicated. It is disclosed in the developer guidance so that a
  green run is not read as a clean tree.
- Deferred duplication is tracked by the existing issues #171 and #129; their
  exceptions hold that work in the open where it can be reviewed, rather than
  hiding it behind an opaque baseline. Issue #174 was satisfied across the base
  and this adoption: the base already contained the extracted
  `module_utils/key_paths.py` scanner and both repointed callers. This branch
  adds direct unit tests for that scanner in the collection's unit-test tree.
- Provisioning needs a working `cargo-binstall`, access to the trusted
  prebuilt upstream release artefact, and a supported x86-64 Linux environment.
  Compilation and quick-install strategies are disabled, so a Rust compiler or
  toolchain is not required. The unchanged gate helper uses POSIX file locking
  and directory operations; Linux or WSL is supported, and native Windows is
  not.

## Addendum: post-acceptance clarifications — 2026-10-25

This addendum records implementation decisions made after acceptance on
2026-10-10. It supplements the accepted text above and preserves the history of
the policy refinements.

- **`ff2edc61` — identical exception key sets are one entry.** The two
  `uv_tool` entries that covered the same locations were merged. The loader now
  rejects any second entry with the same key set, because both entries would
  match every scan and neither could appear in the unmatched-entry report.
- **`100f7738` — empty paths and first-segment wildcards are rejected.** A key
  that normalizes to no path names nothing. The wildcard rule is deliberately
  conservative: even a selective first-segment pattern such as `ans*` is
  refused, while a deeper wildcard remains scoped beneath a literal root. Equal
  key sets are compared as sets, independent of order or `unit` versus
  `members` spelling.
- **`f4ace56c` — the writer follows the loader's key-set rule.** Writing an
  exception for an existing key set revises its reason in place instead of
  appending a manifest that the loader would refuse on the next run.
- **`25a8f3d3` — the gate's module boundaries are named explicitly.** Policy,
  TOML persistence, detector execution, report validation, atomic replacement
  and CLI composition live in separate modules, with tests importing policy
  directly and exercising the persistence and command adapters at their own
  boundaries.
- **`e5f32402` — issue #174 is satisfied across the base and this adoption.**
  The base already contained `module_utils/key_paths.py` and both repointed
  callers; this branch contributes direct unit tests for the shared scanner.
  This distinction keeps the acceptance record accurate without claiming the
  extraction was first introduced by this branch.

## References

- [nose](https://github.com/corca-ai/nose) `v0.20.0`
- `leynos/episodic` [PR #276](https://github.com/leynos/episodic/pull/276),
  revision `d9e5ac0d254f375e2986f52d91a3b88c117c833b`, and that repository's
  ADR-021 for the detector decision adopted here by reference
- [ADR 002](adr-0002-collection-boundary.md) for the collection boundary that
  several deferred exceptions rely on
- Site issues 171 and
  site issue 129 for the deferred cross-collection duplication, and site issue
  174 for the key-path scanner extraction

## Amendments

### 2026-12-31: CI route

Amended by [ADR-0030](adr-0030-run-the-gates-in-ci-through-make-lint.md).

CI no longer calls the shared-actions `df12-duplication` action. The job
already runs `make lint`, which runs the gate, so the separate step only
repeated it. This replaces the CI route named earlier in this record; the rest
stands.
