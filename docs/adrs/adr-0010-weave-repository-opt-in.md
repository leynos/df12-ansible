# ADR 010: Make Weave a repository opt-in

## Status

Proposed, and proposed to be superseded in part by
[ADR 0020](adr-0020-weave-user-wide-enrolment.md), which is also Proposed. ADR
0020 replaces the repository opt-in activation policy with managed user-wide
enrolment of reviewed source types. It also changes the maintenance entrypoint:
`ansible/weave.yml` still removes legacy activation first, but now installs and
verifies the tools before the `weave` role registers the driver and enrols. The
remaining installation contract, driver registration and validation guidance
below remain in force. This decision changes provisioning policy; it does not
assert that a managed host has converged or that upstream merge regressions
have been fixed.

## Context

The previous deployment installed Weave from GitHub tag `v0.3.6` and activated
its merge driver globally for thirty extensions. A reported host also exposed a
`0.2.6` CLI alongside a `0.3.6` driver. The supplied 8 September 2026 incident
report describes clean-exit Rust and Markdown corruption, including replacement
of a real test body by a valid stub that survived compilation and testing.

Upstream tag `v0.5.1` contains both packages at version `0.5.1` and documents
`weave check` and stderr merge events. Availability of these checks does not
establish that this version repairs the reported cases. Installing a tool and
implicitly selecting it for every repository are different policy decisions.

## Decision

Install `weave-cli` and `weave-driver` from the upstream `v0.5.1` Git tag,
using the locked Cargo installation route and an explicit owner-scoped
installation root. Retain source-aware detection, supplement it with canonical
executable version probes, and verify the installed versions and check
capability. Fail on stale managed-PATH versions without deleting operator-owned
shadowing files.

Remove only the role-owned global attributes block. Retain global driver
registration for explicit repository opt-in and configure `merge.conflictStyle`
as `zdiff3`. The registered driver uses the canonical absolute executable and
`WEAVE_EVENT=1`; it does not create audit sidecars by default.

For unattended rebases, native Git text merging is the default. Dogfooding is
an explicit repository/operator choice with preserved inputs, per-replay
compiler checks, captured driver diagnostics and an independent audit of the
actual result. Clean exit status, compilation and `weave check` are
complementary signals, not interchangeable proofs of semantic preservation.

Keep the Git configuration policy in the site-local `weave` role. Keep the
installation contract in `rust_crates/tasks/weave.yml`, imported by the normal
Rust role and the focused `ansible/weave.yml` maintenance entrypoint. This is a
cohesive task extraction, not a new collection or general installer framework.
The maintenance entrypoint removes legacy activation before installing tools
and does not run agent lifecycle roles.

## Consequences

Ordinary repositories no longer inherit this role's Weave activation. Existing
repository attributes, unmarked global entries and local driver overrides
remain operator-owned and require explicit inspection. Users who want Weave
must opt in to reviewed paths; data, Markdown and lock files are not enrolled
by default.

The focused maintenance path requires an existing owner account, Git and Rust.
Partial installation or PATH shadowing leaves the converge failed; operators
must not resume agents merely because one binary upgraded successfully.

Pin update: the installation pin has since moved from `v0.5.1` to `v0.7.1`. The
driver interface (`weave-driver %O %A %B %L %P`, `WEAVE_EVENT`, the executable
names and the `weave check` capability) is unchanged, so the decision above
stands with the newer tag. The version now lives in the single role default
`rust_crates_weave_version`; the deployment and recovery guide (held in the
site repository) records what the intervening upstream releases change.

The larger `weave-git-merge` skill changes are owned by
`leynos/agent-helper-scripts` and are not silently included in this repository
change. The deployment and recovery guide (held in the site repository) records
host reconciliation, activation inspection, bypass semantics and validation
limits.
