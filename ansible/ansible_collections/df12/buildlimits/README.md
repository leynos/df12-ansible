# df12.buildlimits

Limit how many Cargo compiler groups run at once on a development host. A
guildmaster token pool holds the machine-wide budget; a per-owner admission
supervisor takes one token for each compiler group and returns it only when
every process of that group has exited. The design is
`docs/rfc-concurrent-build-limits.md` with ADRs 011 and 012 in the
dev-env-rocky repository; the Python package it installs is developed in
[leynos/buildlimits](https://github.com/leynos/buildlimits).

## Roles

Run `guildmaster` first, as root, with the owner among its clients; then
`admission` as the owner; then `handover` when the site enables admission. The
`guildmaster` role also refreshes a client's user manager when its running
process predates the group grant, so the supervisor it starts inherits the
group; a manager that already holds the group is never restarted. `admission`
installs the package from leynos/buildlimits at one pinned commit, so the
managed host needs `git` and network access to GitHub. Each role has a README
and `meta/argument_specs.yml`.

| Role                           | Runs as | Purpose                                                        |
| ------------------------------ | ------- | -------------------------------------------------------------- |
| `df12.buildlimits.guildmaster` | root    | Pinned guildmaster package, capacity, clients, activation      |
| `df12.buildlimits.admission`   | owner   | Adapters, supervisor, managed sccache server and archive timer |
| `df12.buildlimits.handover`    | owner   | Hand compiler wrappers to admission and back                   |

_Table 1: Collection roles._

## Modules

### `df12.buildlimits.user_manager_info`

Reports whether a running systemd user manager holds a group, without changing
anything. It resolves the account and group identifiers, the account's
membership and linger state, the `user@UID.service` unit's state and main
process, and the running manager's group credentials from `/proc/<pid>/status`.
It reports `stale: true` only when the account holds the group, the manager is
active with a live main process, and that process's credentials lack it; a
process that has already exited is reported as not running, not stale. A file
access check accepts the filesystem GID or a supplementary group, and so does
this module. The `process_has_group` filter exposes the same predicate to role
templates.

```yaml
- name: Restart only a manager that predates the group grant
  df12.buildlimits.user_manager_info:
    user: "{{ owner_user }}"
    group: guild
  register: manager

- name: Replace a stale manager
  ansible.builtin.systemd_service:
    name: "{{ manager.unit }}"
    state: restarted
  when: manager.stale
```

### `df12.buildlimits.user_unit_memory`

Makes the kernel hold the `MemoryHigh`, `MemoryMax` and `MemorySwapMax` that
the calling user's manager reports for a running unit. systemd 257 does not
write a reload's new values to the unit's control group; systemd 258 does. The
module writes them with `set-property --runtime`, removes the drop-ins that the
command creates and reloads, so nothing restarts and no runtime drop-in
overrides a later change. It fails rather than replace a runtime limit that
somebody else set, or write a `MemoryMax` that the unit's anonymous and shared
memory does not fit. Given the `expected` settings, it also fails when the
manager reports other ones. With `plan_only` it only reads.

```yaml
- name: Make the kernel hold the server's limits
  df12.buildlimits.user_unit_memory:
    name: buildlimits-sccache.service
    runtime_dir: "/run/user/{{ owner_uid }}"
```

### `df12.buildlimits.guildmaster_info`

Reports a guildmaster pool without taking a token: the unit's state and exit
status, the capacity its main process was started with (`argv_capacity`, read
from its command line), the capacity its current invocation logged, whether
`/dev/cuse` and the token device exist, and which processes hold the device
open. A read from the device would take a token, so the module never opens it.
Run it as root for a complete list of holders; otherwise `holders_complete` is
false.

`invocation_id` names the invocation the reported capacity belongs to, and
`invocation_changed` says whether the unit's `InvocationID` changed between the
first read and the read that followed the journal query. A changed invocation
withholds the capacity, so `logged_capacity` is null when the unit has no
invocation, when the invocation's readable journal holds no capacity line
(which is normal once the journal has rotated), or when the invocation changed
during the observation. `argv_capacity` is the evidence and `logged_capacity`
only corroborates it; `argv_error` says why `argv_capacity` is null whenever it
is. The recheck narrows that race without making the observation atomic.

```yaml
- name: Wait until nothing holds the pool
  df12.buildlimits.guildmaster_info:
  register: pool
  until: pool.holders | length == 0
  retries: 60
  delay: 5
```

### `df12.buildlimits.compiler_wrappers`

Hands compiler-wrapper settings over to admission and gives them back. With
`state: present` it records each setting's value before its first takeover,
refuses the whole takeover if any setting holds a value that is neither absent,
already managed, nor listed as replaceable, and returns the edits to make. It
also restores recorded settings omitted from the managed list: apply those
edits and run the module again to finish retirement. The record retains pending
entries until their restorations succeed. If an omitted setting has changed
since takeover, the module warns, leaves it unchanged, and drops its entry. With
`state: absent` it restores all recorded values; run it again after applying
the edits, and it removes its record.

The module only plans and records. Apply its `changes` with the structured TOML
and JSON modules the playbook already uses, so each file keeps a single writer:

```yaml
- name: Plan the takeover
  df12.buildlimits.compiler_wrappers:
    record: ~/.local/state/buildlimits/wrapper-handover.json
    settings:
      - path: ~/.cargo/config.toml
        format: toml
        key: build.rustc-wrapper
        value: "{{ ansible_env.HOME }}/.local/bin/build-limits-rustc"
        replaceable: ["{{ ansible_env.HOME }}/.local/bin/notdeadyet", sccache]
  register: handover

- name: Apply the TOML edits
  df12.agent_configs.toml_file:
    path: "{{ item.path }}"
    key: "{{ item.key }}"
    value: "{{ item.value }}"
    state: "{{ item.state }}"
  loop: "{{ handover.changes | selectattr('format', 'equalto', 'toml') }}"
```

Keys are dot-separated; escape a literal dot as `\.`. A setting that someone
changed after the takeover is left alone on restoration, with a warning.

## Tests

The unit tests live in `tests/unit` and run under `make test`, with the module
utilities' doctests. They include a Hypothesis property that a takeover
followed by a restoration returns every setting to its prior value.
