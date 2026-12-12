# Migrating existing hosts to permanent inotify provisioning

## What changes

Provisioning now persists `fs.inotify.max_user_instances=512` in
`/etc/sysctl.d/90-dev-env-inotify.conf` through the `system` role. A normal
converge applies the allowance immediately and repairs runtime drift;
`systemd-sysctl` reloads the file on boot. A later sysctl configuration can
override it.

The CodeGraph daemon descriptor limit rises to 4096 by default. It bounds
descriptor use but no longer keeps the engine below the 512-instance allowance;
the dedicated `codegraph` UID keeps any instance leak out of the container
manager's per-user quota. It does not bound watches or repair an engine leak.
Provisioning leaves `fs.inotify.max_user_watches` unmanaged and accepts the
measured watch usage recorded in ADR-008.

`make site` and `make check` install the pinned `ansible/requirements.yml`
collections into `~/.ansible/collections` before invoking the playbook. The
playbook searches the repository's collections first, preserves additional
caller-supplied collection paths, then searches installed user and system
collections. A controller's configured collection-install directory cannot
redirect this preflight installation.

## Who is affected

- Existing development hosts provisioned through the site playbook gain the
  persistent allowance, including hosts without SSSD installed.
- Hosts using the previous runtime-only `sysctl` workaround gain persistence
  on their next converge. Changing the runtime value alone does not install the
  drop-in.
- Fresh controllers install the required collections automatically. Their
  owner account needs write access to `~/.ansible/collections` and access to
  the configured Galaxy server.

## Operator actions

Apply the updated site playbook with the normal inventory and privilege
configuration:

```bash
make site
```

Keep `system_inotify_apply: true`, its default, on managed hosts. Only rootless
test containers should set it to false: they share the host quota and cannot
write the host's `/proc/sys`. That override writes the persistent file without
applying the runtime value.

Verify the runtime allowance, persisted file, and managed daemon limit:

```bash
sysctl fs.inotify.max_user_instances
cat /etc/sysctl.d/90-dev-env-inotify.conf
systemctl --system show codegraph-engine.service -p LimitNOFILE
```

The first two checks should report 512. With the default daemon configuration,
the last reports `LimitNOFILE=4096`; a configured override can change it.
Repeat the runtime check after the next scheduled reboot and inspect later
sysctl files if the allowance differs.

No engine restart is required solely to raise the host allowance. The real
engine's behaviour at descriptor exhaustion remains unverified. Rootless
Molecule verifies persistence and idempotence, not host runtime application or
reboot persistence.

See the [users' guide](users-guide.md#codegraph-daemon-cpu-limits) for the
watch decision and daemon configuration, and the
[dated ADR-008 addendum](adrs/adr-0008-codegraph-resident-daemon.md#addendum-2026-10-09--persistent-host-inotify-allowance)
for the provisioning policy.
