# vk_watch

Lets [`vk watch`](https://github.com/leynos/vk/blob/main/docs/users-guide.md)
sign in as a GitHub App, so waiting for continuous integration (CI) spends the
App's request allowance instead of the user's. It does not install `vk`.

The role runs as the account that uses `vk` and writes two files in
`~/.config/vk`:

- `github-app.pem`, the App's private key, readable only by that account. The
  role checks that the value is an unencrypted private key before it replaces
  the file, and keeps it out of Ansible's output.
- `watch-host.toml`, which holds the App's ID. The role owns this file, so it
  replaces any other settings there.

It leaves `config.toml` in the same directory alone.

| Variable               | Default        | Meaning                                            |
| ---------------------- | -------------- | -------------------------------------------------- |
| `vk_watch_app_id`      | `0`            | The GitHub App's ID; `0` leaves the host alone     |
| `vk_watch_private_key` | empty          | The App's private key; empty leaves the host alone |
| `vk_watch_config_dir`  | `~/.config/vk` | Where `vk` looks for `watch-host.toml` and the key |

*Table 1: Role variables.*

The role does nothing until both the App ID and the key are set. Keep the key
in a secrets store, such as Ansible Vault, and map it onto the variable:

```yaml
- hosts: workstations
  become: true
  become_user: "{{ workstation_user }}"
  roles:
    - role: df12.workstation.vk_watch
      vars:
        vk_watch_app_id: 123456
        vk_watch_private_key: "{{ my_vaulted_vk_key | default('', true) }}"
```

The managed host needs `openssl`, which checks the key. Clearing the variables
later does not remove the files.
