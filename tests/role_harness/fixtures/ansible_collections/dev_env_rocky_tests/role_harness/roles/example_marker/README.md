# example_marker

`dev_env_rocky_tests.role_harness.example_marker` is a permanent fixture role
for the pytest role harness. It writes one marker file to a caller-provided
path and has no production purpose.

## Variables

- `example_marker_install` controls whether the role writes the marker file.
  It defaults to `true`.
- `example_marker_path` is required. Harness tests must point it at a
  per-test temporary directory.
- `example_marker_content` controls the marker file content. It defaults to
  `managed by role_harness.example_marker`.

## Trivial Role Rule

This role must remain trivial: exactly one task, no handlers, no privilege
escalation, no shell commands, and no network access. Contract tests enforce
that shape so the fixture stays focused on the harness.
