# Migrating to 0.2.0: CodeRabbit CLI module

## What changed

The `coderabbit_cli` role no longer copies a Python installer source file and
its sibling modules into the managed user's cache. The
`coderabbit_cli_installer_src` variable and the role's cache-copy and
installer-script tasks have been removed. Installation is now owned by the
`df12.agent_configs.coderabbit_cli` Ansible module in the collection.

The module resolves `home_dir` and `install_dir` to absolute paths, selects the
release `version` and `channel`, downloads and publishes the CLI, and returns
the resolved `home_dir`, `install_dir`, `binary_path`, and `alias_path`. The
role's variables map directly to the module arguments:

- `coderabbit_cli_home_dir` and `coderabbit_cli_install_dir` select the user
  home and installation directory.
- `coderabbit_cli_download_url`, `coderabbit_cli_version`, and
  `coderabbit_cli_channel` select the release.
- `coderabbit_cli_download_retries` and `coderabbit_cli_download_timeout`
  bound downloads and must be positive.

An existing executable is preserved as already installed. Check mode reports
the planned installation without downloading or writing files. Normal mode
keeps installation and authentication as separate operations; only the
authentication task handles the vaulted API key and remains secret-redacted.

## Who is affected

- Hosts that set `coderabbit_cli_installer_src`: remove that variable; it is no
  longer read by the role.
- Hosts that inspect or retain copied installer files under the managed user's
  `.cache`: those files are no longer part of the role's installation path.
- Hosts that override the home or installation directory: use the module's
  resolved result paths for follow-up tasks rather than rebuilding default
  paths.

## Operator actions

Remove obsolete `coderabbit_cli_installer_src` overrides from inventory and
`group_vars`. Keep the supported role variables for release selection, download
retry and timeout policy, and path selection. The role reads only
`coderabbit_cli_api_key`; the site fills it from the host-keyed
`coderabbit_api_keys` mapping, so the role no longer reads that mapping itself.
Authentication remains separate from installation and the secret is still
expected to come from Ansible Vault.

If a repair is needed, use the registered `coderabbit_cli_install` result:
`home_dir` identifies the authentication directory, while `binary_path` and
`alias_path` identify the managed executable and alias. This also covers
overridden `coderabbit_cli_home_dir` and `coderabbit_cli_install_dir` values.

## Verifying the migration

Run a check first when reviewing an existing host:

```bash
make check
```

Then converge the host and verify that the module result contains absolute
`home_dir`, `install_dir`, `binary_path`, and `alias_path` values, that the
`coderabbit` binary is executable, and that `cr` points to that binary. When
authentication is configured, verify the auth file below the returned
`home_dir` and keep its permissions private. A subsequent unchanged run should
report the module as not changed.

## Further reading

- [Users' guide](users-guide.md), section "CodeRabbit CLI Role".
- [Developers' guide](developers-guide.md), section "CodeRabbit CLI Role".
