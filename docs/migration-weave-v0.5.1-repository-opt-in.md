# Migrating to Weave v0.5.1 and user-wide enrolment

This guide keeps its original file name so that existing links still resolve.
The repository opt-in policy it first described has been superseded by
[ADR 0020](adrs/adr-0020-weave-user-wide-enrolment.md).

## What changed

The deployment pins `weave-cli` and `weave-driver` to the upstream Git tag
`v0.5.1`, replacing `v0.3.6`. Both packages are installed with
`cargo install --git https://github.com/Ataraxy-Labs/weave.git --tag v0.5.1
--locked --force --root {{ ansible_env.HOME }}/.cargo`.
The pin is a policy change, not a claim that `v0.5.1` fixes the reported merge
corruptions.

Weave merge-driver activation went through two stages:

1. The `v0.3.6` deployment enrolled thirty extensions everywhere through a
   global `~/.config/git/attributes` block marked
   `ANSIBLE MANAGED BLOCK - weave merge driver`, including JSON, YAML, TOML and
   Markdown.
2. The first `v0.5.1` deployment (ADR 010) removed that activation and left
   enrolment to each repository. Ordinary repositories never invoked Weave, and
   a handwritten global rule failed the next converge.

The current deployment enrols reviewed source types user-wide through a managed
block marked `ANSIBLE MANAGED BLOCK - weave user-wide enrolment`, in the global
attributes file Git actually reads. The default enrols `*.rs`, `*.py`, `*.ts`
and `*.tsx`. Data, Markdown and lock files are refused user-wide. After writing
the block, the role checks with `git check-attr` that every enrolled type
resolves to `weave` in a repository without attributes of its own. The driver's
registered name is now `Entity-level semantic merge (user-wide enrolment)`.

## Who is affected

- Hosts converged under the repository opt-in policy: the next converge adds
  the managed block, so ordinary repositories start merging enrolled source
  types through Weave.
- Hosts still carrying the `v0.3.6` block: the next converge removes it whole,
  and removes every markerless historical line for each extension that is not
  enrolled, including duplicates, in one pass. Legacy JSON, YAML, TOML and
  Markdown activation therefore stops.
- Hosts with a handwritten global line that disables an enrolled type, such as
  `*.rs -merge` after the managed block: the converge fails. Change
  `weave_global_merge_extensions` instead, or bypass per repository.
- Repositories with their own Weave attributes: unaffected. Repository
  attributes take precedence over the global file.

Operator lines and other tools' blocks in the global attributes file are
preserved byte-for-byte, and a differently named driver such as
`merge=weave-custom` is left alone.

## Operator actions

### Already-provisioned host

Keep agents and builds paused. From the repository root, run the focused
playbook `ansible/weave.yml`. It removes the legacy activation first, installs
and verifies the pinned tools, then registers the driver and applies enrolment,
and touches nothing else. Check, dry-run, converge and verification steps are
in weave-deployment.md (held in the site repository).

### Repository that must not use Weave

Bypass enrolment in that repository. Add `*.rs !merge` to
`.git/info/attributes` for one clone, which falls back to `merge.default`
(Git's text merge unless configured), or commit `*.rs merge=text` to
`.gitattributes` for every clone, repeating the entry for each enrolled type
the repository should bypass. Do not use `-merge`, which makes Git treat the
file as binary.

### Repository that wants data or Markdown merged by Weave

Enrol the reviewed paths in that repository's own `.gitattributes`, for example
`schema/*.json merge=weave`. The role will not enrol these types user-wide.

### Operator who wants different user-wide enrolment

Set `weave_global_merge_extensions` in inventory to a list of bare, lower-case
extensions such as `[rs, py]`. Do not edit the managed block by hand; the next
converge rewrites it.

## Verifying the new state

```bash
weave --version
weave-driver --version
weave check --help
git config --global --get merge.weave.name
git check-attr merge -- probe.rs guide.md
```

Both tools must report `0.5.1`, and the capability probe must succeed. Run
`git check-attr` from a repository without its own attributes: `probe.rs` must
report `weave` and `guide.md` `unspecified`. The full verification sequence,
including provenance and idempotence checks, is in weave-deployment.md (held in
the site repository).

## Further reading

- Weave deployment and recovery (held in the site repository), the authoritative
  procedure for host reconciliation and verification.
- [Users' guide](users-guide.md), section "Rust Crates".
- [ADR 0020: Weave user-wide enrolment](adrs/adr-0020-weave-user-wide-enrolment.md),
  the current activation decision.
- [ADR 010: Weave repository opt-in](adrs/adr-0010-weave-repository-opt-in.md),
  the installation decision and the superseded activation policy.
