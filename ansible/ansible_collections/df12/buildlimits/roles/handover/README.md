# df12.buildlimits.handover

Hand compiler-wrapper settings over to compile admission, and give them back.
The role plans with `df12.buildlimits.compiler_wrappers`, applies the edits with
`df12.agent_configs.toml_file` and `df12.agent_configs.json_file`, and writes
environment files that it owns outright.

## Behaviour

- `state: present` records each setting's value before its first takeover,
  then installs the managed values. It refuses the whole takeover, before
  changing anything, if a setting holds a value that is neither absent, already
  managed, nor listed in that setting's `replaceable`. That value may be a
  wrapper the site has not declared, and dropping it silently would change what
  the owner's builds run. On the next enabled run, settings removed from the
  managed list are restored to their recorded prior values. A setting already
  at its prior value is simply dropped from the record. If an operator changed
  it after takeover, the role warns, leaves it unchanged and drops its record.
  The environment files are rewritten from `handover_environment` on every run,
  so a value dropped from it disappears from them too.
- Codex ignores the top-level `env` table of its `config.toml`, so a setting
  naming a key there is refused before anything changes; name it under
  `shell_environment_policy.set`. An entry already recorded for that table is
  not given back: the managed value is removed and no earlier value is written.
  Codex's file is recognized by its `.codex` directory, so one moved with
  `CODEX_HOME` is treated like any other file.
- `state: absent` puts every recorded value back, skipping with a warning any
  setting someone changed after the takeover. It then removes the record and
  the role-owned files. With no record it changes nothing, so a site can run it
  on every play while admission is disabled.
- Writing or removing an `environment_d` file runs
  `systemctl --user daemon-reload`, because the user manager reads
  environment.d only when it reloads. Processes it already started keep their
  environment, so launchers still need a restart. The role writes
  `handover_reload_marker` before it changes an `environment_d` file, judging
  the change from the file's checksum against the rendered template, and
  removes the marker only after a successful reload. A run after a failed write
  or reload therefore retries the reload even though no file changes.
- Unrelated keys in each file are kept, because only the structured modules
  write the shared files.
- `environment_d` files are written double-quoted, with backslash, double
  quote and backtick escaped with a backslash and `$` written as `$$`, so
  values keep their literal contents through environment.d's parsing and `$`
  expansion. Shell fragments are still written with POSIX shell quoting.
- Before changing anything, the role refuses an empty or multi-line value in
  `handover_environment` when an `environment_d` file is configured, because
  environment.d drops empty values and cannot hold newlines.

## Variables

| Variable                     | Default                          | Meaning                                          |
| ---------------------------- | -------------------------------- | ------------------------------------------------ |
| `handover_state`             | `present`                        | `present` or `absent`                            |
| `handover_record`            | `~/.local/state/buildlimits/...` | The record of earlier values                     |
| `handover_settings`          | `[]`                             | `path`, `format`, `key`, `value`, `replaceable`  |
| `handover_environment`       | `{}`                             | Variables for the role-owned files               |
| `handover_environment_files` | `[]`                             | `path` and `format` (`environment_d` or `shell`) |
| `handover_systemctl`         | `systemctl`                      | Runs the user-manager reload                     |
| `handover_reload_marker`     | Beside `handover_record`         | Marks a reload still owed after a failure        |

_Table 1: Role variables; `meta/argument_specs.yml` holds the full contract._

## Example

```yaml
- name: Route Cargo through admission
  ansible.builtin.include_role:
    name: df12.buildlimits.handover
  vars:
    handover_settings:
      - path: "{{ ansible_env.HOME }}/.cargo/config.toml"
        format: toml
        key: build.rustc-wrapper
        value: "{{ ansible_env.HOME }}/.local/bin/build-limits-rustc"
        replaceable: ["{{ ansible_env.HOME }}/.local/bin/notdeadyet"]
    handover_environment:
      RUSTC_WRAPPER: "{{ ansible_env.HOME }}/.local/bin/build-limits-rustc"
    handover_environment_files:
      - path: "{{ ansible_env.HOME }}/.config/environment.d/60-build-limits.conf"
        format: environment_d
```

## Tests

`tests/test_buildlimits_handover_role.py` runs the role through the
repository's role harness against a temporary home. It checks a takeover, its
idempotence, a full restoration, the retirement of a setting dropped while
admission stays enabled, the user-manager reload through a recorded
`systemctl`, the refusal of an unknown wrapper, check mode, the double-quoted
escaping of `environment_d` values, and the refusal of an empty or multi-line
`handover_environment` value. It also verifies that an enabled run restores a
removed setting before recording its replacement.
`tests/test_buildlimits_handover_reload.py` checks the reload through the
default `systemctl` and that a failed reload is retried by the next run.
