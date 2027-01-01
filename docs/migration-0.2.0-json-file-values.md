# Migrating to 0.2.0: stricter values in structured files

## What changed

`df12.agent_configs.json_file` treats the following differently:

- A key holding `null` on the way to the managed key is no longer replaced by an
  object. A `state: present` task fails and leaves the file untouched, and a
  `state: absent` task changes nothing.
- A file holding `NaN`, `Infinity`, `-Infinity` or a number that a float would
  change, such as `1e999`, `1e-400` or one with more than about 17 significant
  digits, is refused untouched. The other collection modules that read JSON
  through the same loader refuse it too.

`json_file` and `toml_file` now compare types as well as values, so `1`, `1.0`
and `true` are three different values at any depth.

## Who is affected

Hosts whose managed files hold such values, and playbooks that relied on a
`null` being replaced.

## Operator actions

Run with `--check --diff` first.

- Correct a `null` or a refused number in the file by hand; the task names
  the file.
- Expect one change where a file holds, say, `1` for a value the playbook sets
  to `true`.

## Further reading

- [Users' guide](users-guide.md#concurrent-configuration-updates), section
  "Concurrent configuration updates".
