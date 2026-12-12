# coderabbit_cli

The `coderabbit_cli` role installs the CodeRabbit CLI for one managed user. It
delegates installation to the `df12.agent_configs.coderabbit_cli` module, which
installs the `coderabbit` binary and `cr` alias. The role can also authenticate
the CLI with a vaulted API key.

## Requirements

- `git` on the target host.
- `python3` and `python3-httpx` on the target host.
- Network access from the target host to `https://cli.coderabbit.ai`.

## Role Variables

| Variable                          | Type    | Default                                    | Description                                              |
| --------------------------------- | ------- | ------------------------------------------ | -------------------------------------------------------- |
| `coderabbit_cli_user`             | string  | `{{ ansible_user_id }}`                    | Account the CLI is installed for and the role runs as.   |
| `coderabbit_cli_home_dir`         | string  | `~{{ coderabbit_cli_user }}`               | Home directory used for installation and authentication. |
| `coderabbit_cli_install_dir`      | string  | `{{ coderabbit_cli_home_dir }}/.local/bin` | Directory where `coderabbit` and `cr` are installed.     |
| `coderabbit_cli_api_key`          | string  | `''`                                       | Optional API key used for `coderabbit auth login`.       |
| `coderabbit_cli_download_url`     | string  | `https://cli.coderabbit.ai/releases`       | Base URL for CodeRabbit CLI release downloads.           |
| `coderabbit_cli_version`          | string  | `''`                                       | Exact release; empty resolves the current release.       |
| `coderabbit_cli_channel`          | string  | `''`                                       | Release channel; empty infers it from the release URL.   |
| `coderabbit_cli_download_retries` | integer | `3`                                        | Maximum attempts for metadata and archive downloads.     |
| `coderabbit_cli_download_timeout` | float   | `300.0`                                    | Per-request download timeout in seconds.                 |

The `coderabbit_cli_home_dir` and `coderabbit_cli_install_dir` variables may use
`~`, `~/...`, `~user`, or `~user/...` shorthand. The role resolves those paths
on the managed host before installation; the authentication command uses the
same resolved home directory.

The module supports check mode and returns the resolved home, install, binary,
and alias paths. If the executable already exists, it reports no change. The
role then ensures that `cr` points to `coderabbit` and validates both paths.

`coderabbit_cli_api_key` is a secret: pass it from a secrets store such as
Ansible Vault, and never commit it. Its argument spec marks it `no_log`. The
role skips authentication when the value is empty. When it authenticates, the
role runs `coderabbit auth login` under `umask 077` so
`~/.coderabbit/auth.json` is owner-only from its first write; a later `file`
task enforces mode `0600` as a defensive backstop. Inherited default ACLs
override the umask, so the role also clears them on `~/.coderabbit` and refuses
to authenticate when a probe file still gains group or other access. The role
assumes one owner user per managed host.

## Example Playbook

```yaml
---
- name: Install CodeRabbit CLI
  hosts: workstations
  vars:
    coderabbit_cli_user: deploy
    coderabbit_cli_api_key: "{{ lookup('ansible.builtin.env', 'CODERABBIT_API_KEY') }}"
  roles:
    - role: coderabbit_cli
```

## Licence

ISC

## Author

df12 Productions
