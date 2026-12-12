# Migrating to the skill layout observation module

## What changes

The `df12.agent_configs` collection gains one read-only information module,
`skill_layout_info`. It observes an expected skill layout — a root directory
and a list of skill names — and reports one correlated record per target.

The `agent_tools` Rocky 10 Molecule verifier now sends its whole expectation
matrix through one call to that module instead of running
`ansible.builtin.stat` once per directory and once per `SKILL.md`. The matrix
grows from 39 to 40 targets because DeepSeek's group now also covers
`df12-documentation-skill`, and the remote executions fall from 78 to one.

The module writes nothing. It reports `changed: false` in normal and check
mode, and its observations use `lstat`, so a symlinked skill directory or
`SKILL.md` is reported as a symlink rather than being followed.

`verify_skill_git_fixtures.py` is unchanged. It remains the oracle for exact
pack bytes, modes, provenance, manifests and coordinated ownership; the new
module verifies layout only.

## Who is affected

- Anyone reading the verifier's task list or scenario log. The two `stat`
  loops are replaced by one module call, one completeness assertion and two
  loop assertions, so task names and per-target timing lines differ.
- Anyone adding a verifier or a scenario that copies the observation call.
  Read the reuse boundary in the
  [developers' guide](developers-guide.md#skill-layout-observation-utilities)
  before doing so. `skill_layout_info` is the only supported entry point for
  role verifiers.
- Anyone parsing the verifier output. The module returns one result document
  with `targets`, a per-state `summary` and `complete`, rather than one
  registered `stat` result per path.

Managed hosts are unaffected. No role default, inventory variable, installed
file, cache or skill changes, and no publication engine runs.

## Operator actions

None are required for an existing deployment. There is no inventory,
configuration or managed-host change to apply, and re-running the site playbook
is not necessary for this change.

Contributors who run the gate see the new task shape but need no new invocation:

```bash
make test-podman
```

If you reuse the module in your own play, supply `groups`, a non-empty list of
mappings with a stable `id`, a `root` and a non-empty `skills` list. Duplicate
group ids and duplicate skill names are rejected, each skill name must be a
single path component that is not hidden, a NUL character is rejected, and a
leading `~` in a root is expanded.

The [users' guide](users-guide.md#skill-layout-observation-module) documents
the accepted arguments and the returned fields. Issue site issue 372 records
the measurement that motivated the change.
