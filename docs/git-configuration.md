# Git configuration

The `git` role configures Git for one non-root account. A site playbook applies
it in the account's play after the account and system packages exist. The role
applies the committer identity and each entry of `git_settings`, an empty list
by default; the site supplies its own settings through that list. The
`packages` role can install `difftastic`, which provides `difft`.

## Opt-in Difftastic

Provisioning removes `diff.external` from the owner's global Git configuration
using `community.general.git_config` with `state: absent` and `scope: global`.
This migrates existing hosts as well as configuring new ones. Removing the key
is intentional: an empty value is not an equivalent configuration.

A site that sets `alias.difft` in `git_settings` gets this alias instead:

```gitconfig
[alias]
    difft = -c diff.external=difft diff
```

Use `git difft` for a semantic, human-readable diff. Ordinary Git diff commands
no longer opt into Difftastic through the provisioned global configuration. The
alias enables the external tool for one invocation without persisting the
setting. Examples:

```bash
git difft
git difft --cached
git difft HEAD~1 HEAD
```

Difftastic is not uninstalled. Other managed Git settings and unrelated user
configuration remain in place.

## Apply and verify

Apply the updated provisioning with `make site`, as described in the
[users' guide](users-guide.md). Run the following commands as the owner
account, not as root:

```bash
git config --global --get-all diff.external
git config --global --get-all alias.difft
```

The first command should print nothing and exit with status `1`, meaning the
key is absent. The second should print exactly `-c diff.external=difft diff`
and exit successfully.

This role manages the owner's global configuration only. When `diff.external`
is inherited from a file included by the global configuration, the role reports
the value and leaves the included file unmanaged rather than removing it.
Repository-local settings, system configuration, and `GIT_EXTERNAL_DIFF` from
an existing shell remain out of scope. Inspect configuration origins and the
command environment separately when diagnosing unexpected external diffs.

For recovery patches, keep the defensive native-output flags even after this
migration:

```bash
git --no-pager diff --no-ext-diff --no-textconv --binary > tracked.patch
```

That command captures unstaged tracked changes only; staged changes and new
untracked files require separate preservation. Do not use `git difft` output as
a patch for replay.

## Regression coverage

The existing Rocky 10 `user` Molecule scenario also applies the Git role to two
non-root owner accounts. Preparation seeds the first account with two legacy
`diff.external` entries, an outdated `alias.difft`, an unrelated alias, and a
separate root config. A second, include-only account starts with a global
config that includes a file holding `diff.external`. Verification reads the
resulting owner Git config with Git itself and requires that the first account's
`diff.external` is absent, the opt-in alias matches exactly, the unrelated
alias survives, and root's config is byte-for-byte unchanged. It also requires
that the include-only account's `included-diff-tool` value stays effective and
unmanaged and that it receives the opt-in alias. Molecule's idempotence stage
repeats convergence without re-seeding the legacy state, proving that
convergence does not churn on the unmanaged included value.

Run the repository's managed-host gate with:

```bash
make test-podman
```

## Context-pack contract

The [planning handoff RFC](rfc-claude-code-codex-planning-handoff.md) passes
evidence between sessions in context packs. Each planning task owns one pack,
governed by this contract:

- **Owner.** The implementation owner creates the pack and refreshes it after
  each major milestone.
- **Time to live (TTL).** 24 hours.
- **Required sections.** `request`, `constraints`, `decisions`, `evidence`,
  `validation`, and `open_questions`.
- **Repository anchors.** Entries that identify the task plan, the site
  playbook (`ansible/site.yml`), every changed role or module entry point, and
  the focused tests.
- **Maximum rendered size.** 32 KiB.
- **Chat handoff.** A chat reply returns the `pack_id` and a short summary
  instead of the full evidence.

## Task-manifest contract

Each planning task records a manifest holding these fields:

- **Repository path.** The absolute path to the repository.
- **Branch.** The branch under change.
- **User request.** The verbatim request that started the task.
- **Planning mode.** The planning mode recorded for the task, such as a
  plan-first handoff or direct implementation.
- **Allowed tools.** The permitted tools and MCP servers.
- **Sandbox policy.** The sandbox and approval policy for tool execution.
- **Output paths.** The locations of the context pack, the gate logs, and the
  changed artefacts.

The CodeWhale rename ExecPlan (held in the site repository) instantiates both
contracts for this repository.

Triage: `[type:docstyle]`
