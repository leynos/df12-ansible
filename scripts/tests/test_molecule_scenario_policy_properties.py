"""Generated run identities that assert the scenario suffix policy.

The example tests pin what a handful of identities produce; this module pins
what every identity must produce. A scenario suffix names a container, so it has
to stay safe, bounded, and unique. Uniqueness carries the most weight: two
distinct top-level identities must never collapse onto the same suffix, because
cleanup destroys exactly the instance its own scenario created, so a collision
destroys another scenario's container.

The ordinal is a scenario position within one run, bounded by the number of
scheduled targets. The generator explores far past any realistic inventory so
the truncation and digest branches are exercised alongside the plain one, and
the length cap is asserted across all of them.
"""

import re

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from molecule_scenario_adapters import (
    RESERVED_SUFFIXES,
    SAFE_SUFFIX_PATTERN,
    SCENARIO_SUFFIX_VARIABLE,
    scenario_argv,
)
from molecule_scenario_policy import (
    MAX_SUFFIX_LENGTH,
    ORDINAL_ERROR,
    SAFE_NAME_PATTERN,
    ScenarioCommand,
    scenario_suffix,
)

SUFFIX_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
# Short identities exercise the plain path; the explicitly long branch forces
# the truncation and digest path, which a uniform text strategy reaches far too
# rarely to detect an unbounded implementation.
RUN_IDENTITIES = st.one_of(
    st.text(max_size=MAX_SUFFIX_LENGTH),
    st.text(min_size=MAX_SUFFIX_LENGTH + 1, max_size=200),
)
SCENARIO_ORDINALS = st.integers(min_value=0, max_value=10**9)
# Derived from the policy's own pattern rather than a repeated character class,
# so the strategy cannot drift from the identities the policy calls faithful.
# ``fullmatch`` is what makes the length bound real: without it Hypothesis
# searches for a match anywhere in a longer string, so it generated identities
# past the cap and the "unclipped" property below failed on its own generator.
FAITHFUL_IDENTITIES = st.from_regex(r"[A-Za-z0-9_.-]{1,20}", fullmatch=True).filter(
    lambda identity: SAFE_NAME_PATTERN.sub("-", identity).strip("-") == identity
)


def scenario_token(ordinal: int) -> str:
    """Return the token a scenario's position contributes to its suffix.

    Returns
    -------
    str
        One-based scenario token, zero-padded to two digits.
    """
    return f"-s{ordinal + 1:02d}"


@given(run_suffix=RUN_IDENTITIES, ordinal=SCENARIO_ORDINALS)
@settings(max_examples=100)
def test_scenario_suffix_is_safe_and_bounded(run_suffix: str, ordinal: int) -> None:
    """Every generated suffix is container-safe, capped, and position-tagged."""
    suffix = scenario_suffix(run_suffix, ordinal)

    assert SUFFIX_PATTERN.match(suffix), f"{suffix!r} carries unsafe characters"
    assert len(suffix) <= MAX_SUFFIX_LENGTH, f"{suffix!r} exceeds the length cap"
    assert suffix.endswith(scenario_token(ordinal)), (
        f"{suffix!r} must end with its own scenario token"
    )


@given(
    run_suffix=RUN_IDENTITIES,
    ordinals=st.lists(SCENARIO_ORDINALS, min_size=2, max_size=6, unique=True),
)
@settings(max_examples=100)
def test_distinct_ordinals_yield_distinct_suffixes(
    run_suffix: str,
    ordinals: list[int],
) -> None:
    """One run never assigns the same suffix to two of its own scenarios."""
    suffixes = [scenario_suffix(run_suffix, ordinal) for ordinal in ordinals]

    assert len(set(suffixes)) == len(ordinals), (
        f"{run_suffix!r} reused a suffix across {ordinals}"
    )


@given(first=RUN_IDENTITIES, second=RUN_IDENTITIES)
@settings(max_examples=100)
def test_distinct_identities_never_share_a_suffix(first: str, second: str) -> None:
    """Two distinct run identities never collapse onto one scenario suffix.

    This is the guarantee that keeps cleanup exact. Sanitising is lossy, so
    identities such as ``a/b`` and ``a-b`` reach the same safe form, and only
    the digest appended for an unfaithful identity separates them.
    """
    assume(first != second)

    assert scenario_suffix(first, 0) != scenario_suffix(second, 0), (
        f"{first!r} and {second!r} collapsed onto the same suffix"
    )


@given(run_suffix=FAITHFUL_IDENTITIES, ordinal=SCENARIO_ORDINALS)
@settings(max_examples=100)
def test_faithful_identities_survive_unchanged(run_suffix: str, ordinal: int) -> None:
    """An already-safe, unclipped identity is carried through without a digest."""
    suffix = scenario_suffix(run_suffix, ordinal)

    assert suffix == f"{run_suffix}{scenario_token(ordinal)}", (
        f"{run_suffix!r} needs no digest but was rewritten to {suffix!r}"
    )


@given(run_suffix=RUN_IDENTITIES, ordinal=st.integers(max_value=-1))
@settings(max_examples=50)
def test_negative_ordinals_are_rejected(run_suffix: str, ordinal: int) -> None:
    """A position before the first scenario has no suffix to name."""
    with pytest.raises(ValueError, match=ORDINAL_ERROR):
        scenario_suffix(run_suffix, ordinal)


# ``scenario_argv`` is the last seam before a suffix becomes a Make assignment,
# so the generated values cover every string rather than a table. The unseeded
# text strategy reaches control characters, whitespace, punctuation and the
# reserved components on its own; the examples below pin those anyway.
HAND_BUILT_SUFFIXES = st.one_of(
    st.text(),
    # Uniform text almost never lands on the boundary values, so bias the
    # generator towards the shortest strings built from the permitted
    # punctuation and name the reserved components outright.
    st.text(alphabet="._-", max_size=3),
    st.sampled_from([".", "..", "...", "", "run", "run-run"]),
)


@given(suffix=HAND_BUILT_SUFFIXES)
@settings(max_examples=200)
def test_scenario_argv_accepts_exactly_the_safe_identities(suffix: str) -> None:
    """A hand-built command is accepted exactly when Make could carry it.

    Acceptance has to match the Makefile's rule: every character in
    ``[A-Za-z0-9_.-]`` and the value is not the bare component ``.`` or
    ``..``. Two copies of the rule could drift, so this property pins the
    Python seam that the scheduler actually calls.
    """
    command = ScenarioCommand(
        program="make",
        target="molecule-scenario-packages-rocky10",
        suffix=suffix,
    )
    is_safe = (
        SAFE_SUFFIX_PATTERN.fullmatch(suffix) is not None
        and suffix not in RESERVED_SUFFIXES
    )

    if not is_safe:
        # Both refusals name the target and the variable they refused.
        with pytest.raises(
            ValueError, match=r"refusing to run .*MOLECULE_INSTANCE_SUFFIX="
        ):
            scenario_argv(command)
        return

    argv = scenario_argv(command)
    assignments = [
        argument
        for argument in argv
        if argument.startswith(f"{SCENARIO_SUFFIX_VARIABLE}=")
    ]

    assert assignments == [f"{SCENARIO_SUFFIX_VARIABLE}={suffix}"], (
        f"the safe identity {suffix!r} was not passed to Make intact: {argv}"
    )
