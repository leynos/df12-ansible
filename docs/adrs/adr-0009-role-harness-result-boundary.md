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
- Neutral: a failed result also carries `RunDiagnostics`, a bounded report of
  the exit status, runner state, last task and end of the output. The last
  task's name is withheld unless a result shows it is not `no_log`; the output
  is Ansible's own and prints every name. A run can stop without a failed task,
  and no classification then says why. The report is for reading only and takes
  no part in equality.
- Neutral: the boundary applies to the test harness, not to production
  collection code.
- Neutral: the harness still invokes ansible-runner under the hood, so runner
  availability and invocation errors are unchanged.

## Related documents

- [0.2.0 migration notes](../migration-0.2.0-role-harness-result-boundary.md)
  for test authors adopting the typed result boundary.
