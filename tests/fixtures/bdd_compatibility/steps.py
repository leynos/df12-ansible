"""Exercise the pytest-bdd fixture operations used by the live role checks.

The file is named explicitly by ``make test-bdd-compatibility`` rather than
ordinary pytest discovery, so the cheap compatibility probe runs once before
the container-backed scenario inventory.
"""

from pytest_bdd import given, parsers, scenarios, then, when

scenarios("fixture_injection.feature")


@given(parsers.parse("a recorded value of {value:d}"), target_fixture="recorded_value")
def record_starting_value(value: int) -> int:
    """Create the value the subsequent parsed step consumes.

    Parameters
    ----------
    value
        Integer parsed from the feature's Given step.

    Returns
    -------
    int
        The injected starting value.
    """
    return value


@when(
    parsers.parse("the recorded value is increased by {increment:d}"),
    target_fixture="resulting_value",
)
def increase_value(recorded_value: int, increment: int) -> int:
    """Inject a result calculated from the Given step's target fixture.

    Parameters
    ----------
    recorded_value
        Value injected by the Given step.
    increment
        Integer parsed from the feature's When step.

    Returns
    -------
    int
        The calculated result for the Then step to consume.
    """
    return recorded_value + increment


@then(parsers.parse("the resulting value is {expected:d}"))
def resulting_value_matches(resulting_value: int, expected: int) -> None:
    """Check that both target fixtures survived the step transitions.

    Parameters
    ----------
    resulting_value
        Value injected by the When step.
    expected
        Integer parsed from the feature's Then step.

    Raises
    ------
    AssertionError
        When an injected value is lost or changed between parsed steps.
    """
    if resulting_value != expected:
        message = "parsed steps must share injected fixtures"
        raise AssertionError(message)
