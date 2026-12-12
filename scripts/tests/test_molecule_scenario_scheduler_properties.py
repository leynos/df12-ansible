"""Generated runs that assert the scheduler's contracts hold for any script.

The example tests pin what a run looks like; this module pins what every run
must satisfy. Hypothesised durations, exit statuses, worker limits, signal
ticks, and unstartable processes are replayed through the real scheduling
policy against the deterministic fakes, and the same
:func:`~molecule_scheduler_contract.assert_scheduler_invariants` specification
the examples assert is checked against each generated run.

*Unstartable* here means a scripted process the platform refuses to start, so
the scheduler has to report it rather than leak a half-started child.
"""

import dataclasses

from hypothesis import given, settings
from hypothesis import strategies as st
from molecule_scenario_policy import scenario_cleanup_target
from molecule_scenario_telemetry import Operation
from molecule_scheduler_contract import (
    assert_scheduler_invariants,
    cleanup_specs,
    scenario_targets,
)
from molecule_scheduler_fakes import ScenarioSpec
from molecule_scheduler_simulation import LOG_DIRECTORY, Simulation


@dataclasses.dataclass(frozen=True, slots=True)
class _Script:
    """One generated scheduler run for the property test.

    Parameters
    ----------
    targets:
        Scenario targets in scheduled order.
    specs:
        Scripted process per target.
    jobs:
        Configured worker limit.
    interrupts:
        Scheduler ticks at which an external signal arrives.
    cleanup_exit_code:
        Status every destroy target reports.
    unstartable_cleanups:
        Cleanup targets whose destroy process cannot be started.
    """

    targets: tuple[str, ...]
    specs: tuple[ScenarioSpec, ...]
    jobs: int
    interrupts: tuple[int, ...]
    cleanup_exit_code: int
    unstartable_cleanups: frozenset[str]


@st.composite
def _scenario_scripts(draw: st.DrawFn) -> _Script:
    """Generate one arbitrary but valid scheduler run.

    Returns
    -------
    _Script
        Generated run, including the failure and interruption positions.
    """
    specs = tuple(
        draw(
            st.lists(
                st.builds(
                    ScenarioSpec,
                    duration=st.integers(min_value=1, max_value=3),
                    exit_code=st.integers(min_value=0, max_value=9),
                    output_lines=st.integers(min_value=0, max_value=2),
                    survives_signal=st.booleans(),
                ),
                min_size=1,
                max_size=5,
            )
        )
    )
    targets = scenario_targets(len(specs))
    cleanup_targets = [scenario_cleanup_target(target) for target in targets]
    return _Script(
        targets=targets,
        specs=specs,
        jobs=draw(st.integers(min_value=1, max_value=3)),
        interrupts=tuple(
            draw(st.lists(st.integers(min_value=1, max_value=8), max_size=2))
        ),
        cleanup_exit_code=draw(st.integers(min_value=0, max_value=2)),
        unstartable_cleanups=frozenset(
            draw(st.sets(st.sampled_from(cleanup_targets), max_size=1))
        ),
    )


@settings(max_examples=100, deadline=None)
@given(script=_scenario_scripts())
def test_scheduler_invariants_hold_for_generated_runs(script: _Script) -> None:
    """The scheduler contracts hold for arbitrary target and failure scripts."""
    simulation = Simulation(
        script.targets,
        script.specs,
        interrupts=script.interrupts,
        cleanup_specs=cleanup_specs(script.targets, exit_code=script.cleanup_exit_code),
        start_failures=script.unstartable_cleanups,
        jobs=script.jobs,
    )

    status = simulation.run()

    assert_scheduler_invariants(simulation, status)
    assert simulation.telemetry.select(operation=Operation.SCENARIO), (
        "every run must report scenario telemetry"
    )
    identities = {*script.targets} | {
        scenario_cleanup_target(target) for target in script.targets
    }
    for event in simulation.telemetry.events:
        assert str(LOG_DIRECTORY) not in event.render(), (
            "telemetry must not leak the log directory"
        )
        assert event.scenario is None or event.scenario in identities, (
            "telemetry identities must stay bounded and attributable"
        )
