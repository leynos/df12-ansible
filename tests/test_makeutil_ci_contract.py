"""Contract test for how the full-suite CI job provisions the Makefile parser.

The ``test`` target requires the ``makeutil`` binary, and the lint-test
workflow installs it through the shared action, verifies it, records the
install's result in the job summary, and does all of that before the full
pytest suite runs. The assertions on each step live in
:mod:`makeutil_contract`.
"""

import typing as typ

import makeutil_contract
import yaml
from makefile_report import (
    REPO_ROOT,
    items,
    makefile_report,
    target_rules,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

WORKFLOW_PATH = REPO_ROOT / ".github/workflows/lint-test.yml"


def _workflow() -> "cabc.Mapping[str, object]":
    """Load the lint-and-test workflow as a mapping."""
    parsed = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict), "lint-test workflow must parse as a YAML mapping"
    return typ.cast("cabc.Mapping[str, object]", parsed)


def test_makeutil_is_required_and_bootstrapped_in_full_suite_ci() -> None:
    """Verify full-suite tests require and independently provision Makeutil."""
    report = makefile_report()
    test_rules = target_rules(report, "test")
    assert len(test_rules) == 1, "test must have exactly one parsed rule"
    prerequisites = tuple(items(test_rules[0], "prerequisites"))
    assert "makeutil" in prerequisites, "test must require the makeutil binary"
    workflow = _workflow()
    jobs = workflow.get("jobs")
    assert isinstance(jobs, dict), "lint-test workflow must define jobs"
    lint_test = jobs.get("lint-test")
    assert isinstance(lint_test, dict), (
        "lint-test workflow must define the full pytest job"
    )
    environment = lint_test.get("env")
    assert isinstance(environment, dict), "lint-test workflow must declare job env"
    for key in ("MAKEUTIL_REVISION", "MAKEUTIL_TOOLCHAIN"):
        assert key not in environment, f"lint-test must not carry the from-source {key}"
    steps = lint_test.get("steps")
    assert isinstance(steps, list), "lint-test workflow must define job steps"
    makeutil_indexes = [
        index
        for index, step in enumerate(steps)
        if step.get("name") == "Install makeutil"
    ]
    assert len(makeutil_indexes) == 1, "lint-test must install Makeutil exactly once"
    verify_indexes = [
        index
        for index, step in enumerate(steps)
        if step.get("name") == "Verify makeutil"
    ]
    assert len(verify_indexes) == 1, "lint-test must verify Makeutil exactly once"
    install_step = steps[makeutil_indexes[0]]
    contract = "lint-test Makeutil"
    makeutil_contract.assert_installation(install_step, contract=contract)
    makeutil_contract.assert_verification(
        install_step, steps[verify_indexes[0]], contract=contract
    )
    makeutil_contract.assert_verification_follows_install(steps, contract=contract)
    observation_indexes = [
        index
        for index, step in enumerate(steps)
        if step.get("name") == "Record cache observations"
    ]
    assert len(observation_indexes) == 1, (
        "lint-test must record cache observations once"
    )
    makeutil_contract.assert_result_observed(
        steps[observation_indexes[0]], contract=contract
    )
    assert makeutil_indexes[0] < observation_indexes[0], (
        "lint-test must record cache observations after installing makeutil, "
        "or the summary reads an output nothing has produced yet"
    )
    pytest_indexes = [
        index
        for index, step in enumerate(steps)
        if step.get("name") == "Run unit and role-contract tests"
    ]
    assert len(pytest_indexes) == 1, (
        "lint-test must run the full pytest suite exactly once"
    )
    assert makeutil_indexes[0] < pytest_indexes[0], (
        "Makeutil must be installed before the full pytest suite runs"
    )
