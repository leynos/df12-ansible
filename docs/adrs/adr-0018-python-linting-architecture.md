# ADR-0018: Python linting architecture

Renumbered from 0008 on 2026-11-23 (duplicate number).

## Status

Accepted

Amended by ADR-0030 (2026-12-31): see [Amendments](#amendments).

## Context

The repository already combines fast style checks, focused semantic analysis,
and the DF12 Pylint policy in `make lint`. That architecture does not identify
production code with no reachable caller, especially at framework boundaries
that ordinary import and call analysis cannot observe.

## Decision

`make lint` has four Python lint tiers:

1. Ruff for fast style, correctness, and documentation checks.
2. PyPy-backed Pylint for focused semantic analysis.
3. DF12 Pylint for the project-specific policy tier.
4. Skylos for strict production dead-code detection.

Skylos runs under Python 3.14, independently of the repository's source
baseline, because it parses source through its runtime AST. The scan targets
production modules and excludes tests. Typed Skylos entry-point rules document
verified implicit runtime callers. A documented whitelist is a last resort and
may contain only verified false positives.

## Update — 2026-11-14

Skylos now runs as the installed `df12-skylos` command from df12-python-lints
(pinned by `DF12_GATES_SHA`), and in CI through the shared-actions
`df12-skylos` action. The production roots live in `[tool.df12_skylos]` and the
exclusion in `[tool.skylos] exclude`; the `SKYLOS_*` Makefile variables, the
`flock` helper and the Makefile contract tests were removed, and the command
fixes the hash seed that Skylos's module naming depends on.

## Addendum — 2026-08-27

The initial Skylos adoption pins version `4.33.2`, uses the same Python 3.14
runtime in local and CI gates, and makes the strict gate blocking.
`make skylos-allow` requires non-whitespace `SYMBOL` and `REASON` values,
rather than `NAME`, because WSL can inject `NAME` with the host name. The
helper locks its repository-local ignored lock file while it updates the
documented whitelist.

## Addendum — 2026-09-11

A typed entry-point rule alone does not reliably clear a symbol. Configured as
an entry point and nothing else, the `rust_cleanup` protocol boundaries were
still reported on four of six consecutive runs of the identical command; adding
the same names to the documented whitelist made six of six runs clean. Pinning
`PYTHONHASHSEED=0` made every run report them, so the outcome depends on symbol
iteration order rather than on the rule.

A protocol-dispatched boundary is therefore listed in both places: the
entry-point rule records the intended runtime edge, and the documented
whitelist makes the gate agree. Removing either half reintroduces a blocking
gate that fails intermittently, which is harder to diagnose than one that
always fails.

## Addendum — 2026-09-25

The PyPy tier no longer runs through `pylint-pypy-shim`. PyPy 8 implements
Python 3.12, uv provides it as a managed interpreter, and Pylint runs on it
without the shim's object-build patch. The Makefile runs a pinned
`pylint==$(PYLINT_VERSION)` with
`uv tool run --managed-python --python pypy@3.12`; naming the minor version
stops a new PyPy release changing the parsed grammar silently.

`pylintrc.toml` no longer disables `syntax-error`. That disable let every
module the older PyPy 3.11 could not parse pass with no messages, so nine
modules were never linted. A parse failure now fails the lint, and contract
tests in `tests/test_makefile_ansible_lint.py` hold both decisions.

## Addendum — 2026-09-30

CI no longer builds `makeutil` from source. It was the repository's one
documented source-build exception, pinned to a commit that no `makeutil` branch
carried and so could be garbage-collected. The `lint-test` job now installs a
prebuilt release through the shared `install-makeutil` action, pinned by commit
and taking its default version, which checks a pinned digest and the release's
own `.sha256` file and owns its cache. A `Verify makeutil` step follows it: the
binary's version must equal the version the action reports and
`makeutil parse Makefile` must be a complete parse. The job's cache
observations record the action's `result` output (`installed` or `cached`). The
contracts assert that no `cargo install` remains anywhere in CI, including one
with no crate name such as `--path .`.

## Addendum — 2026-10-20 — Module-line ceiling

The Pylint `max-module-lines` ceiling is 400 for every Python file in the lint
scope, including Ansible collection modules, module utilities, and tests. Both
Pylint tiers explicitly enable `too-many-lines` (`C0302`), and neither may
disable it. The measurement includes documentation, comments, and blank lines;
mandatory Ansible `DOCUMENTATION`, `EXAMPLES`, and `RETURN` blocks do not
receive a higher limit.

Keep a module under the ceiling by extracting a cohesive implementation into
`plugins/module_utils/` or splitting a test suite along responsibility
boundaries. Do not raise the threshold or mechanically split unrelated code.
Any temporary suppression must link to a tracked issue with a removal plan, as
required by `AGENTS.md`.

The issue #281 scope audit found neither `mcp_common.py` nor
`test_bun_present_planning.py` in the collections. Neither file was introduced
as part of the ceiling change. The agentic and packaging production
`bun_global.py` modules were 201 and 211 lines, respectively, and already
complied. Issue #129 owns their deduplication, so the ceiling change leaves
these compliant production modules intact.

Static configuration assertions and real 400/401-line probes keep both Pylint
tiers honest. The default `make lint` scope must include the complete
collection tree so the CI gate measures the same files as this policy.

## Consequences

The lint gate now removes confirmed dead code before it accumulates. Runtime
framework boundaries are explicit and reviewable in `pyproject.toml`, while new
exceptions require a conscious contract-test update. Contributors need the
pinned Makeutil bootstrap before running the full pytest suite.

## Amendments

### 2026-12-31: CI route

Amended by [ADR-0030](adr-0030-run-the-gates-in-ci-through-make-lint.md).

CI no longer calls the shared-actions `df12-skylos` action. The job already runs
`make lint`, which runs the gate, so the separate step only repeated it. This
replaces the CI route named earlier in this record; the rest stands.
