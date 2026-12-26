# df12.scaleway

Modules for the Scaleway services that `community.general` does not cover. Use
`community.general` for instances, addresses and security groups.

## Modules

### `df12.scaleway.block_volume`

Creates a block storage volume and attaches it to an instance. It calls the
Scaleway API from the host that runs the task, usually the controller.

```yaml
- name: Provide the data volume
  df12.scaleway.block_volume:
    api_token: "{{ scaleway_token }}"
    zone: fr-par-1
    project_id: "{{ scaleway_project }}"
    name: example-data
    size_gb: 10
    server_id: "{{ instance.msg.id }}"
  delegate_to: localhost
  register: data_volume

- name: Create the file system on first use
  community.general.filesystem:
    dev: "{{ data_volume.device }}"
    fstype: xfs

- name: Mount the data volume
  ansible.posix.mount:
    src: "{{ data_volume.device }}"
    path: /srv/data
    fstype: xfs
    state: mounted
```

The volume is identified by its exact name within one project and zone. The
module never deletes, detaches or resizes a volume. It fails when:

- several volumes have the name;
- the existing volume has another size;
- the volume is attached to another instance; or
- the volume or its attachment has failed.

It succeeds only once the attachment is complete. A run after a timeout waits
for the unfinished attachment and reports no change.

Two runs at the same time can each create the volume, because Scaleway's API
has no conditional creation. Later runs then fail on the duplicate name.

The API token is read from `SCW_SECRET_KEY` when `api_token` is not given.
