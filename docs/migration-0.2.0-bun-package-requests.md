# Migrating to 0.2.0: Bun package requests

## What changed

The `df12.agent_configs.bun_global` module (and the `df12.packaging` module of
the same name) now compares a supplied `spec` against the install target
recorded in the global Bun manifest. A package installed from a `spec` is
reinstalled when the recorded target differs from the requested one, so a pin
that has moved to a new revision or commit is applied on the next convergence. A
`spec` whose recorded form matches the request plans no install, so an
unchanged pin does not reinstall the package. A separate requested trust step
may still run when `trust_postinstall` is enabled, the package is not yet
trusted and it has a script to run.

A request that supplies no `spec` is unaffected: it is still satisfied by any
installed version, and a user-installed update still survives a playbook run.
The `node_packages` role supplies a `spec` only for `css-view`.

Validation tightened at the same time. A `name`, `spec`, or `version` that is
present but blank is now refused with a descriptive message instead of being
treated as absent. `df12.agent_configs.codex_cli_skill` now rejects
`openai_yaml` and `openai_yaml_content` whenever both are supplied, rather than
only when both are truthy, so an empty `openai_yaml: {}` no longer slips past
the mutual exclusion.

## Who is affected

- Hosts that install a Bun package from an explicit `spec` and whose pin has
  changed since that package was installed: the next convergence reinstalls it
  and reports `changed`.
- A playbook that supplies a blank `spec` or `version`: the run now fails with
  a message naming the offending parameter instead of proceeding. A blank
  `name` also fails; provide a non-blank package name or remove that package
  entry.
- A skill definition that supplies `openai_yaml: {}` together with a non-empty
  `openai_yaml_content`: the run now fails instead of writing one of the two.

## Operator actions

### Apply the migration

Run the normal site convergence, or the narrower play that applies the
`node_packages` role. A changed pin reinstall is reported as a normal changed
task; no manual package removal is required.

### Review requests that could be refused

Check playbooks and group variables that pass `spec`, `name`, or `version` to a
Bun package entry for values that are present but empty. Omit a blank `spec` or
`version`; supply a non-blank `name` or remove that package entry. Skill
definitions that pass both `openai_yaml` and `openai_yaml_content` should keep
only the intended one.

### Verify the recorded target

After convergence, confirm that the global manifest records the requested
target:

```bash
python3 -m json.tool ~/.bun/install/global/package.json
```

The entry for a package installed from a `spec` should name that spec.

## Further reading

- [Users' guide](users-guide.md), section "Bun package requests".
- [Developers' guide](developers-guide.md), sections "Module Utilities API"
  and "bun_global".
