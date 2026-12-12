# Role Harness Fixtures

This directory contains test-only Ansible collections used by the pytest role
harness. They are not production collections and must not be added to
`ansible/site.yml`, `make site`, or any production `ANSIBLE_COLLECTIONS_PATH`.

Tests opt in by setting `ANSIBLE_COLLECTIONS_PATH` to
`tests/role_harness/fixtures/ansible_collections`, keeping fixture roles
separate from the real `df12.agent_configs` collection and from any user
collections installed under `~/.ansible`.
