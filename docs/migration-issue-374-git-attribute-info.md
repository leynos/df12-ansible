# Migrating Git attribute checks to `git_attribute_info`

## What changes

The `mcp_cli` Molecule scenario's Weave verifier previously asked the managed
host about each of the sixteen enrolment cases separately. It now uses the new
`df12.agent_configs.git_attribute_info` module, which answers the same
`git check-attr` question for many paths and repositories in one invocation.
The scenario still compares every case after both passes; the expectations
remain in the play, outside the observer.

No operator action is required for provisioning. The role's behaviour, the
enrolled extensions and the attributes files it writes are unchanged.

## Who is affected

Anyone who reproduces or extends the Weave verifier, and anyone writing their
own playbook checks against Git attributes. Playbooks that call
`git check-attr` through `ansible.builtin.command` for several paths can use
the module instead:

```yaml
- name: Resolve the merge driver for each managed repository
  df12.agent_configs.git_attribute_info:
    queries:
      - id: ordinary
        repository: /srv/repos/ordinary
        paths: [src/main.rs, README.md]
        attributes: [merge]
      - id: bypassed
        repository: /srv/repos/bypassed
        paths: [src/main.rs]
        attributes: [merge]
  register: weave_attributes
  changed_when: false
```

## Apply the migration

Replace a direct `git check-attr` task with the module and read
`weave_attributes.observations`. Each entry carries the query `id`, the
repository and path it was asked about, the attribute, and Git's own `set`,
`unset`, `unspecified` or string value.

The module is read-only and reports `changed: false` in normal and check mode.
It requires Git 1.8.5 or newer. Each named repository must be the root of a
work tree; a subdirectory, a bare repository or one that Git resolves elsewhere
fails the task instead of answering for a different directory. Malformed Git
output, a missing `git` and an unreadable work tree also fail the task rather
than reporting `unspecified`.

An inherited `GIT_DIR`, `GIT_WORK_TREE` or `GIT_COMMON_DIR` is ignored for the
query, because it would select a different repository despite `git -C`. Every
other Git setting is preserved, including `GIT_INDEX_FILE`, `GIT_ATTR_SOURCE`
and the effective user's configuration, so an inherited index or attribute
source answers as `git check-attr` would answer in that environment.

The users' guide describes the module under
[`git_attribute_info` module](users-guide.md#git_attribute_info-module), and
[ADR 002](adrs/adr-0002-collection-boundary.md#addendum-git-attribute-observer-2026-11-13)
records why it lives in the agent-configuration collection.
