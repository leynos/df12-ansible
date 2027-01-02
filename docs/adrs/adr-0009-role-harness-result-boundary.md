# ADR-009: Role-harness result boundary

- **Status:** Accepted
- **Date:** 2026-09-09

## Context

The pytest role harness in `tests/role_harness/` executes collection roles
through `ansible-runner`. The harness writes isolated runner inputs and
constrains the Ansible environment, then converts runner output into results
for test assertions. Behaviour tests use it to exercise fixture collection
roles without Molecule or a live managed host.

Before this decision, callers saw runner-shaped results: return codes, status
labels, and raw event dictionaries, plus an `is_harness_error` flag. The public
result exposed `rc`, `status`, `events`, and `is_harness_error` directly. Tests
therefore asserted on ansible-runner process metadata and on the exact shape of
runner events, so a runner change could break role tests for reasons unrelated
to the role under test. Each caller also had to derive success or failure from
the same runner fields.

## Decision

`RoleHarness` retains ansible-runner process metadata, statistics, environment
mappings, and raw events privately. Callers receive typed domain results
instead: `SuccessfulRoleResult` or `FailedRoleResult`, both subclasses of
`RoleResult`.

`RoleHarness.converge`, `RoleHarness.check`, `RoleHarness.idempotence`, and
`RoleHarness.expect_arg_spec_error` all return this result type. The private
adapter is the only place that consumes runner output and constructs these
results.

Both variants carry `changed_count`, `ok_count`, `failed_count`, and
`argument_errors`. The failed variant additionally carries `failure_reasons`, a
tuple of `RoleFailure` values classified by `RoleFailureKind`:
`incomplete_result`, `execution`, or `task_failures`.

`RoleResult.is_successful()` and `RoleResult.has_failures()` are the supported
way to branch on the outcome. The concrete variants keep the outcome
unambiguous: a successful result cannot report failed tasks, and a failed
result must carry at least one failure reason.

The public API is the `role_harness` package root. `role_harness.runner` and
`role_harness.runner_support` are private adapter infrastructure internal to
the test suite and are not part of that API.

## Consequences

- Positive: callers assert domain outcomes without coupling to ansible-runner
  internals, so role tests describe role behaviour rather than runner behaviour.
- Positive: failure classification is stable and typed, so assertions can name
  `RoleFailureKind` values and `ArgumentError` categories instead of parsing
  runner output.
- Positive: the concrete variants make contradictory outcomes unrepresentable,
  so a test cannot pass on an ambiguous success or an unexplained failure.
- Negative: runner-level diagnostics that are not mapped into `RoleFailure` or
  `ArgumentError` are not visible to callers, so new runner shapes must be
  classified in the adapter before tests can assert on them.
- Neutral: the boundary applies to the test harness, not to production
  collection code.
- Neutral: the harness still invokes ansible-runner under the hood, so runner
  availability and invocation errors are unchanged.

## Addendum — 2027-01-02

A run can stop without a failed task, and no classification then says why. A
failed result therefore also carries `RunDiagnostics`, part of the public API:
the exit status, the runner's state, the last task started with its action,
file and line, and at most 30 lines and 4,000 characters from the end of each
output stream, read from the last 64 KiB of it. It is for a person to read,
takes no part in equality, and tests do not branch on it. The decision to keep
process metadata and raw events private is unchanged for every other purpose.

- A task's name is shown, as the last task and in the tails, only when a result
  of that task shows it is not `no_log`. Otherwise it is replaced. A value that
  reaches the output by another route is not removed.
- The harness runs ansible-runner in its `subprocess` mode, so that standard
  error is a stream of its own and a process stopped by a signal has the
  negative signal number as its exit status. ansible-runner offers no argument
  for this on a playbook run, so the harness sets the mode on the runner before
  it starts. A command that cannot be run at all reports 254 and a traceback.

## Related documents

- [0.2.0 migration notes](../migration-0.2.0-role-harness-result-boundary.md)
  for test authors adopting the typed result boundary.
