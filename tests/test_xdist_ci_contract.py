"""Contract test for how the full-suite CI job runs ``make test`` under xdist.

The serial test step no longer fitted within the lint-test job's ceiling, so
the step sets ``PYTEST_XDIST`` and the ``test`` recipe forwards it to every
pytest session. Losing either half silently returns the step to serial, which
no other gate reports until the job is cancelled. The processor count is logged
first, because it says what ``-n auto`` chose.
"""

from ci_workflow_jobs import StepRecord, job_by_coordinate
from ci_workflow_reader import repository_documents
from makefile_report import makefile_report, recipe_tokens, target_rules

TEST_STEP = "Run unit and role-contract tests"
COUNT_STEP = "Record the runner's processor count"


def _sole_step(name: str) -> StepRecord:
    """Return the lint-test job's only step called ``name``."""
    job = job_by_coordinate("lint-test.yml", "lint-test", repository_documents())
    matches = [step for step in job.steps if step.name == name]
    assert len(matches) == 1, f"lint-test must declare {name!r} exactly once"
    return matches[0]


def test_ci_test_step_runs_make_test_under_xdist() -> None:
    """Verify the CI test step asks for one worker per runner core."""
    step = _sole_step(TEST_STEP)
    assert step.env_values.get("PYTEST_XDIST") == "-n auto", (
        f"{TEST_STEP!r} must set PYTEST_XDIST to '-n auto'"
    )
    assert step.run == "make test", f"{TEST_STEP!r} must run exactly 'make test'"


def test_every_make_test_session_forwards_the_xdist_option() -> None:
    """Verify each pytest session of ``make test`` receives ``PYTEST_XDIST``."""
    (rule,) = target_rules(makefile_report(), "test")
    sessions = [tokens for tokens in recipe_tokens(rule) if "pytest" in tokens]
    assert sessions, "make test must run at least one pytest session"
    serial = [
        tokens
        for tokens in sessions
        if "$(PYTEST_XDIST)" not in tokens[tokens.index("pytest") :]
    ]
    assert not serial, f"make test sessions must pass $(PYTEST_XDIST): {serial}"


def test_processor_count_is_logged_before_the_test_step() -> None:
    """Verify the log records the core count before ``-n auto`` uses it."""
    count = _sole_step(COUNT_STEP)
    assert count.run == "nproc", f"{COUNT_STEP!r} must run exactly 'nproc'"
    assert count.index < _sole_step(TEST_STEP).index, (
        f"{COUNT_STEP!r} must run before {TEST_STEP!r}"
    )
