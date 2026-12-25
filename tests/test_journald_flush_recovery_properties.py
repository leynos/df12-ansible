"""Property tests for the journald flush recovery's decision and size parser.

The example tests in ``test_journald_flush_recovery`` are the readable contract.
These state the invariants over generated sizes, free space and ages: when a
flush may be decided, how the room needed moves, when the back-off holds, and
what the size grammar accepts and rejects.
"""

from __future__ import annotations

import typing as typ

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st
from journald_flush_recovery_support import GIB, load_script

SCRIPT = load_script()
# The script is loaded by path, so its dataclasses have no static type here.
type Scripted = typ.Any
SIZES = st.integers(min_value=0, max_value=1024 * GIB)
UNIT_FACTORS = {"": 1, "B": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
GRAMMAR = frozenset("0123456789. \t\n\rBKMGTPE")


@st.composite
def observations(draw: st.DrawFn) -> object:
    """Draw an observation of a host, in or out of the memory-only state.

    Returns
    -------
    object
        An ``Observation``.
    """
    return SCRIPT.Observation(
        storage=draw(st.sampled_from(["persistent", "auto", "volatile", "none"])),
        journal_dir_exists=draw(st.booleans()),
        flushed=draw(st.booleans()),
        runtime_bytes=draw(SIZES),
        free=draw(SIZES),
        keep_free=draw(SIZES),
        file_size=draw(SIZES),
        boot_flush=draw(
            st.sampled_from(["active", "failed", "activating", "inactive"])
        ),
        failure_age=draw(st.none() | st.floats(min_value=0, max_value=1e6)),
        waiting_noted=draw(st.booleans()),
        unsheddable_bytes=draw(SIZES),
        room_age=draw(st.none() | st.floats(min_value=0, max_value=1e4)),
    )


@st.composite
def policies(draw: st.DrawFn) -> object:
    """Draw a policy.

    Returns
    -------
    object
        A ``Policy``.
    """
    return SCRIPT.Policy(
        max_runtime=draw(SIZES),
        oversize=draw(st.sampled_from(["refuse", "shed"])),
        backoff=draw(st.floats(min_value=60, max_value=86400)),
    )


@given(observations(), policies())
def test_a_flush_is_decided_only_with_the_room_it_needs(
    observation: Scripted, policy: Scripted
) -> None:
    """Every flush, shed or not, has the reserve, the data and a file of room."""
    decision = SCRIPT.decide(observation, policy)

    if decision.action.name in {"FLUSH", "SHED"}:
        assert observation.free >= decision.required_free, "not enough room to act"
        assert (
            decision.required_free >= observation.keep_free + observation.file_size
        ), "the room needed always includes the reserve and one new file"


@given(observations(), policies())
def test_nothing_is_flushed_or_shed_before_the_room_has_settled(
    observation: Scripted, policy: Scripted
) -> None:
    """FLUSH and SHED need room seen for at least journald's 31-second window."""
    if SCRIPT.decide(observation, policy).action.name in {"FLUSH", "SHED"}:
        assert observation.room_age is not None, "no record of when room appeared"
        assert observation.room_age >= SCRIPT.SETTLE_SECONDS, "room not settled"


@given(observations(), policies())
def test_only_an_oversize_journal_is_shed_or_refused(
    observation: Scripted, policy: Scripted
) -> None:
    """SHED and REFUSE need a runtime journal over the limit; a flush never has one."""
    decision = SCRIPT.decide(observation, policy)

    if decision.action.name in {"SHED", "REFUSE"}:
        assert observation.runtime_bytes > policy.max_runtime, "not oversize"
    if decision.action.name == "FLUSH":
        assert observation.runtime_bytes <= policy.max_runtime, "flushed oversize"
    if decision.action.name == "SHED":
        assert observation.unsheddable_bytes <= policy.max_runtime, (
            "shedding cannot bring this under the limit"
        )
        assert policy.oversize == "shed", "shedding was not chosen"


@given(observations(), policies())
def test_a_host_not_in_the_memory_only_state_is_left_idle(
    observation: Scripted, policy: Scripted
) -> None:
    """Without persistent storage, a missing flag and a runtime journal, do nothing."""
    persistent = observation.storage == "persistent" or (
        observation.storage == "auto" and observation.journal_dir_exists
    )
    stuck = (
        persistent
        and not observation.flushed
        and observation.runtime_bytes > 0
        and observation.boot_flush in {"active", "failed"}
    )

    action = SCRIPT.decide(observation, policy).action.name

    assert (action == "IDLE") == (not stuck), f"{action} for stuck={stuck}"


@given(observations(), policies())
def test_the_back_off_holds_exactly_while_the_failure_is_recent(
    observation: Scripted, policy: Scripted
) -> None:
    """A stuck host backs off if and only if its last failure is within the window."""
    action = SCRIPT.decide(observation, policy).action.name
    if action == "IDLE":
        return

    recent = (
        observation.failure_age is not None and observation.failure_age < policy.backoff
    )
    assert (action == "BACKOFF") == recent, (
        f"{action} with age {observation.failure_age}"
    )


@settings(max_examples=200)
@given(observations(), policies(), SIZES, SIZES)
def test_the_room_needed_never_falls_as_the_data_or_the_file_grows(
    observation: Scripted, policy: Scripted, more_data: int, more_file: int
) -> None:
    """Bigger journals and bigger files need at least as much room."""
    import dataclasses

    larger = dataclasses.replace(
        observation,
        runtime_bytes=observation.runtime_bytes + more_data,
        file_size=observation.file_size + more_file,
        failure_age=None,
        waiting_noted=False,
    )
    base = dataclasses.replace(observation, failure_age=None, waiting_noted=False)
    first = SCRIPT.decide(base, policy)
    second = SCRIPT.decide(larger, policy)

    if first.required_free and second.required_free:
        assert second.required_free >= first.required_free, "the threshold fell"


@given(
    st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=10**6),
            st.sampled_from(sorted(UNIT_FACTORS)),
        ),
        min_size=1,
        max_size=4,
    ),
    st.sampled_from(["", " ", "  "]),
)
def test_a_size_made_of_terms_parses_to_their_sum(
    terms: list[tuple[int, str]], separator: str
) -> None:
    """Whole-number terms with binary suffixes add up, however they are spaced."""
    text = separator.join(f"{number}{unit}" for number, unit in terms)
    # Bare numbers run together with no separator are one number, not terms.
    assume(separator or all(unit for _, unit in terms[:-1]))
    expected = sum(number * UNIT_FACTORS[unit] for number, unit in terms)

    assert SCRIPT.parse_size(text) == expected, f"{text!r}"


@given(st.integers(min_value=0, max_value=1000), st.integers(min_value=0, max_value=9))
def test_a_fraction_is_truncated_to_whole_bytes(whole: int, tenths: int) -> None:
    """``N.tG`` is N gibibytes and t tenths of one, truncated."""
    assert (
        SCRIPT.parse_size(f"{whole}.{tenths}G") == (whole * 10 + tenths) * GIB // 10
    ), "fractions follow systemd's parser"


@given(st.text(min_size=1, max_size=12).filter(lambda t: not set(t) <= GRAMMAR))
@example(text="0\x1f")
@example(text="0\x0b")
@example(text="0\x0c")
@example(text="0\x1c")
@example(text="0\xa0")
def test_text_outside_the_grammar_is_rejected(text: str) -> None:
    """A character that is not a digit, point, suffix or space is an error."""
    with pytest.raises(SCRIPT.SizeError):
        SCRIPT.parse_size(text)


@given(st.integers(min_value=0, max_value=2**50))
def test_the_default_reserve_never_exceeds_the_cap(filesystem_bytes: int) -> None:
    """Journald's default reserve is 15% of the file system, at most 4G."""
    reserve = SCRIPT.effective_settings("[Journal]\n", filesystem_bytes).keep_free

    assert reserve <= 4 * GIB, "the default reserve is capped"
    assert reserve <= filesystem_bytes, "and never exceeds the file system"
