"""The case builder both summary suites are written against.

The two summary modules cover different questions -- what a complete run
renders, and what a run with a missing figure must say instead -- but both
build the same object to ask them. It lives here rather than in whichever
module happened to need it first.
"""

from __future__ import annotations

from molecule_profile_parser import parse_scenario_log
from molecule_profile_summary import ScenarioReading


def reading(
    target: str,
    text: str,
    *,
    outcome: str | None = "success",
    process_seconds: float | None = 30.0,
) -> ScenarioReading:
    """Return one scenario reading built from *text*.

    Returns
    -------
    ScenarioReading
        The reading, with the process duration and outcome the case needs.
    """
    return ScenarioReading(
        target=target,
        outcome=outcome,
        profile=parse_scenario_log(text, process_seconds=process_seconds),
    )
