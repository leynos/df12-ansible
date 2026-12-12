# Role Harness Fixture Collection

`dev_env_rocky_tests.role_harness` is a test-only collection for exercising the
pytest role harness. It must stay outside production playbooks and published
collection artefacts.

The collection currently contains one role,
`dev_env_rocky_tests.role_harness.example_marker`, whose only purpose is to
write a marker file under a test-provided temporary directory.
