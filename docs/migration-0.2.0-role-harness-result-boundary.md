# Migrating to 0.2.0: Role-harness result boundary

## What changed

The pytest role harness in `tests/role_harness/` now returns typed domain
results instead of ansible-runner process metadata. `RoleHarness.converge`,
`RoleHarness.check`, `RoleHarness.idempotence`, and
`RoleHarness.expect_arg_spec_error` all return a `RoleResult` whose concrete
type is either a `SuccessfulRoleResult` or a `FailedRoleResult`.

Before this change, callers read runner-shaped members from the result: `rc`,
`status`, `events`, and an `is_harness_error` flag. Those members no longer
exist. Runner return codes, status labels, statistics, raw event dictionaries,
environment mappings, and runner paths are now private adapter infrastructure
that `RoleHarness` retains for its own use.

The public API is the `role_harness` package root. The `role_harness.runner` and
`role_harness.runner_support` modules are private adapter infrastructure and
are not part of that API.

Before 0.2.0, a test that asserted on the run read runner-shaped members:

```python
import pathlib

from role_harness import RoleHarness


def test_example_role_reports_its_changes(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    role_vars = {"example_marker_path": str(tmp_path / "marker")}
    # Reads ansible-runner process metadata.
    result = role_harness.converge(role_vars)
    if result.is_harness_error or result.rc != 0:
        raise AssertionError(result.events)
```

From 0.2.0, the same check reads the domain result:

```python
import pathlib

from role_harness import RoleHarness


def test_example_role_reports_its_changes(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    role_vars = {"example_marker_path": str(tmp_path / "marker")}
    # Reads the typed domain result.
    result = role_harness.converge(role_vars)
    assert result.is_successful(), result
    assert result.changed_count >= 1, result
```

## Who is affected

- Collection-role tests that assert on `RoleResult.rc`, `RoleResult.status`,
  `RoleResult.events`, or `is_harness_error`.
- Tests that derived success or failure from runner fields instead of
  `is_successful()` or `has_failures()`.
- Tests that import `role_harness.runner` or
  `role_harness.runner_support`, or that read runner statistics, environment
  mappings, or runner paths.

Production collection code and playbook runs are unaffected: the boundary
applies to the test harness only.

## Test author actions

### Branch on the result variant

`RoleResult.is_successful()` returns `True` only for a `SuccessfulRoleResult`,
and `RoleResult.has_failures()` returns `True` only for a `FailedRoleResult`.
These methods are the supported way to branch on the outcome. The concrete
variants keep the outcome unambiguous: a successful result cannot report failed
tasks, and a failed result must carry at least one failure reason.

### Read counts and argument errors

Both variants carry `changed_count`, `ok_count`, `failed_count`, and
`argument_errors`. Each `ArgumentError` has the affected `variable`, a
normalized `ArgumentErrorKind` (`missing`, `type`, `choices`, or `other`), and
the original validation message.

### Inspect failure reasons

A `FailedRoleResult` carries `failure_reasons`, a tuple of `RoleFailure`
values. Each reason has a stable `RoleFailureKind` of `incomplete_result`,
`execution`, or `task_failures`, plus a domain-level message that does not
expose runner details. Narrow the result type before reading the reasons:

```python
import pathlib

from role_harness import FailedRoleResult, RoleFailureKind, RoleHarness


def test_example_role_reports_task_failures(
    role_harness: RoleHarness,
    tmp_path: pathlib.Path,
) -> None:
    role_vars = {"example_marker_path": str(tmp_path / "marker")}
    result = role_harness.converge(role_vars)
    assert isinstance(result, FailedRoleResult), result
    assert any(
        reason.kind is RoleFailureKind.TASK_FAILURES
        for reason in result.failure_reasons
    ), result
```

### Import from the package root

Import `RoleHarness`, `RoleHarnessConfig`, `DEFAULT_COLLECTIONS_PATH`,
`RoleResult`, `SuccessfulRoleResult`, `FailedRoleResult`, `RoleFailure`,
`RoleFailureKind`, `ArgumentError`, and `ArgumentErrorKind` from the
`role_harness` package root rather than from `role_harness.runner` or
`role_harness.runner_support`.

### Keep Molecule for managed-host effects

The harness runs against `localhost`, so it remains a fast inner-loop gate
rather than a Molecule replacement. It does not prove privilege escalation,
SELinux behaviour, DNF transactions, systemd-user services, or other
managed-host effects that require a real Rocky container. Keep using
`make test-podman` or `make molecule` for those cases.

## Verifying the migration

`make test` runs the harness against the
`dev_env_rocky_tests.role_harness.example_marker` fixture role and includes the
harness contract tests. A caller that still reads `rc`, `status`, `events`, or
`is_harness_error` now fails with an `AttributeError`, so a clean run is the
quickest confirmation that the migration is complete:

```bash
make test
```

## Further reading

- [Users' guide](users-guide.md), section "Role Test Harness".
- [ADR-009](adrs/adr-0009-role-harness-result-boundary.md), the design rationale
  for the typed result boundary.
