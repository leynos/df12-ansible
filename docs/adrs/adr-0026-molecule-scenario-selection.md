# ADR 0026: Select Molecule scenarios from a generated dependency graph

## Status

Accepted on 2026-12-09. This records the decision behind the `select` job in
`.github/workflows/molecule.yml`. It builds on
[ADR 0019](adr-0019-bounded-molecule-scenario-scheduling.md), which bounds how
the selected scenarios run.

## Context

Every pull request ran all of the Molecule scenarios, so a documentation change
paid for the same Ubicloud minutes as a role change. A handwritten table of
which role feeds which scenario would drift from the repository and fail
silently: a stale entry skips a test, and nobody notices until a defect reaches
`main`.

## Decision

Run only the scenarios a change can affect, and derive that set from the
repository itself.

- **Generated graph.** `scripts/molecule_selection_graph.py` reads the
  scenario list and recipes from the `Makefile`, then follows the roles,
  modules, filter plugins, `module_utils`, paths and tests that each scenario's
  files name. Nothing is listed by hand, and a new role or module is found by
  scanning.
- **Merge-base diff.** The selector compares the pull request's head with the
  merge base it shares with its base branch, never with the previous push. A
  documentation push after a role change still selects the role's scenarios,
  and cancelling an older run cannot leave a role change untested.
- **Run-everything fallbacks.** Anything the graph cannot account for runs the
  whole suite: shared infrastructure, a path nobody recognizes, a path inside a
  role under test that no scenario claims (a deleted directory leaves no prefix
  behind), and any failure to read the graph, the diff, a file the graph
  depends on, or the `Makefile` comparison. The reason names the file or
  command at fault. A failed selection must never become a skipped test. Pushes
  to `main` and manual dispatches always run the full suite, which is what
  catches a graph miss.
- **`Makefile` dry-run refinement.** A changed `Makefile` counts as shared
  infrastructure only if `make -n` of `test-podman` and every scenario and
  cleanup target, with the instance suffix pinned, differs between the merge
  base and the head. Editing a lint list therefore selects nothing.
- **No scheduled trigger.** A weekly full run is deliberately absent. The
  profiling contract forbids a scheduled Molecule trigger, and every merge to
  `main` already runs the suite, so a schedule would spend minutes to catch
  what the merge run catches first.
- **Skipped gate at count zero.** When no scenario is selected, the gate job
  is skipped. A skipped job reports success, which is wanted here and only
  here. The job condition is
  `needs.select.outputs.mode == 'all' || needs.select.outputs.count != '0'`: a
  fallback to the whole suite reports `mode=all` with no listed targets, and it
  must run. The workflow contract test pins that condition verbatim.

## Consequences

- Positive: pull requests that touch documentation, tests of the scripts or
  unreached roles spend no Molecule minutes, and role changes spend only the
  scenarios that reach the role.
- Positive: the graph cannot drift from the repository, and the contract test
  `test_every_real_scenario_target_is_in_the_graph` fails when a scenario is
  missing from it.
- Negative: the selector needs PyYAML and Python 3.12, so the `select` job
  installs them with `uv run --no-project`.
- Negative: a module reached only through a templated name is invisible to the
  graph. Add a literal use or a recipe test if a scenario depends on one.
- Negative: an unreadable tracked file in a scenario's tree runs the whole
  suite until it is fixed or removed, which costs minutes but never coverage.
