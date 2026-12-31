# Migrating to 0.2.0: The Scaleway block storage module

## What changed

The new `df12.scaleway` collection, starting at version 0.1.0, provides the
`block_volume` module. The module creates a Scaleway block storage volume,
attaches it to an instance and returns the volume's stable device path.

## Who is affected

No existing playbook needs a change. The collection adds no role and changes no
other collection.

Operators who create or attach such volumes by hand can move that step into a
playbook.

## Operator actions

### Adopt the module

Supply the secret of a Scaleway API key in the `SCW_SECRET_KEY` environment
variable or the `api_token` parameter, and pass `zone`, `project_id`, `name`,
`size_gb` and `server_id`. The
[collection README](../ansible/ansible_collections/df12/scaleway/README.md) has
an example.

The module adopts an existing volume that has the requested name and size. To
adopt one of another size, keep `name` and set `size_gb` to the volume's actual
size, because the module does not resize volumes.

Do not run two playbooks that create the same volume at the same time. Each can
create one, and later runs refuse the duplicate name until one volume is
renamed or deleted by hand.

### Roll back

Remove the task. The volume stays attached and keeps its data, because the
module never detaches or deletes a volume.

## Further reading

- [Users' guide](users-guide.md), section "Scaleway block storage".
- [ADR 0030](adrs/adr-0030-scaleway-collection.md).
