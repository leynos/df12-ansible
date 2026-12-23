# df12-ansible

*Ansible collections that turn a bare Rocky Linux 10 host into a development
workstation that coding agents can share.*

The four `df12.*` collections install the toolchains, wire up the agent
command-line tools, and keep concurrent builds from flattening the machine.
They hold no inventory, no vault and no credentials: your site supplies those.

______________________________________________________________________

## Why df12-ansible?

- **Roles take arguments, not secrets**: every role declares its variables in
  `meta/argument_specs.yml` and reads nothing your site did not pass it.
- **Agent tooling as configuration**: modules manage the settings, skills and
  Model Context Protocol (MCP) servers of Claude Code, Codex, Goose and
  friends, and change nothing on a second run.
- **Builds that share nicely**: `df12.buildlimits` admits builds against the
  memory the host really has, so ten agents compiling at once is a queue, not
  an incident.
- **Tested where it runs**: Molecule scenarios converge the roles on Rocky
  Linux 10 containers, run them again to prove idempotence, and then check the
  behaviour you can observe.

______________________________________________________________________

## Quick start

### Installation

The collections install from Git at a commit you pin. Put this in a
`requirements.yml`, with a full commit SHA in place of `<commit>`:

```yaml
---
collections:
  - name: https://github.com/leynos/df12-ansible.git#/ansible/ansible_collections/df12/agent_configs
    type: git
    version: <commit>
  - name: https://github.com/leynos/df12-ansible.git#/ansible/ansible_collections/df12/packaging
    type: git
    version: <commit>
  - name: https://github.com/leynos/df12-ansible.git#/ansible/ansible_collections/df12/buildlimits
    type: git
    version: <commit>
  - name: https://github.com/leynos/df12-ansible.git#/ansible/ansible_collections/df12/scaleway
    type: git
    version: <commit>
  - name: https://github.com/leynos/df12-ansible.git#/ansible/ansible_collections/df12/workstation
    type: git
    version: <commit>
```

```bash
ansible-galaxy collection install -r requirements.yml
```

### Basic usage

Address the roles by their fully qualified names and pass each one its
arguments:

```yaml
---
- name: Configure the workstation
  hosts: workstation
  become: true
  roles:
    - df12.workstation.system
    - df12.workstation.packages
    - role: df12.workstation.user
      vars:
        user_name: example
```

[`examples/site.yml`](examples/site.yml) is a fuller playbook to copy, with its
inventory and variables beside it.

______________________________________________________________________

## Features

- `df12.workstation` — 23 roles for packages, the owner account, Rust, Bun, Go
  and uv toolchains, and the agent tools that sit on top.
- `df12.agent_configs` — modules that manage agent settings, skills, plugins
  and MCP server registrations.
- `df12.packaging` — modules for Bun, uv and `cargo-binstall` installs.
- `df12.buildlimits` — roles that install build admission control and its
  supervisor.
- `df12.scaleway` — a module that creates a Scaleway block storage volume and
  attaches it to an instance.

Each collection's own README lists what it contains.

______________________________________________________________________

## Learn more

- [Users' guide](docs/users-guide.md) — what the roles do and how to drive
  them
- [Developers' guide](docs/developers-guide.md) — gates, tests and how the
  repository is put together
- [Roadmap](docs/roadmap.md) — planned work and progress

______________________________________________________________________

## Licence

ISC — see [LICENSE](LICENSE) for details.

______________________________________________________________________

## Contributing

Contributions are welcome. [AGENTS.md](AGENTS.md) sets out the working rules
and the gates a change must pass; `make help` lists the targets.
