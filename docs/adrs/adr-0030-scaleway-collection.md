# ADR 0030: Provide Scaleway block storage from a collection

## Status

Accepted on 2026-12-23. This applies
[ADR 0002](adr-0002-collection-boundary.md) to cloud resources.

## Context

A playbook that provisions a Scaleway host needs a block storage volume that
outlives the instance. The `community.general` modules manage instances,
addresses and security groups. Their volume module uses the Instance API and
offers no way to create or attach a volume of the separate Block Storage API.
The `scaleway.scaleway` collection, at version 2.7.2, manages neither.

## Decision

Add the `df12.scaleway` collection for Scaleway services that
`community.general` does not cover. It holds one module, `block_volume`, which
creates a volume and attaches it to an instance.

- The module identifies a volume by exact name, project and zone, so a
  playbook needs no recorded identifier.
- It never deletes, detaches or resizes a volume, and refuses any volume whose
  size or owner differs from the request. A mistake in a playbook must not cost
  data.
- It uses Ansible's own URL helpers rather than the `community.general` client,
  which is licensed under the GPL while this collection is under the ISC
  licence.

## Consequences

- Playbooks use `community.general` for everything else. A module that
  duplicates it does not belong in this collection.
- Growing a volume remains a manual operation.
- Concurrent runs are not guarded. The API has no conditional creation, so two
  runs that both find no volume can each create one. Later runs refuse the
  ambiguous name, and removing the duplicate is a manual operation.
- The tests run the module against a fake API. They show the requests it sends
  and how it handles answers, not that Scaleway accepts them.
