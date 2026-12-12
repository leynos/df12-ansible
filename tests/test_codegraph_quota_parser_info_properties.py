"""Property tests for the parser observation module's request validation.

``validate_cases`` accepts exactly the requests a probe unit can carry: a case
identity matching ``[a-z0-9][a-z0-9-]{0,63}``, and directive values of one to
256 characters without control characters, surrounding whitespace or a
trailing backslash, which would add or join a unit-file line. The named
examples in ``test_codegraph_quota_parser_info.py`` pin the table rows; these
properties state the same bounds over generated inputs, so an off-by-one at
either limit or a widened character class cannot pass unnoticed.

The bounds are restated here rather than imported from the module: an
expectation derived from the code it checks would compare the module with
itself.
"""

from __future__ import annotations

import re
import types

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from systemd_parser_probe import BINARY, ProbeRecorder, load_parser_module

CASE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
CASE_ID_LIMIT = 64
VALUE_LIMIT = 256
IDENTITIES = st.from_regex(CASE_ID.pattern, fullmatch=True)


def _case(case_id: object, value: str = "400%") -> dict[str, object]:
    """Build one raw case in the shape a playbook submits it."""
    return {"id": case_id, "directives": [{"name": "CPUQuota", "value": value}]}


def _accepts(
    parser: types.ModuleType, error: type[BaseException], case: dict[str, object]
) -> bool:
    """Return whether ``validate_cases`` accepts one raw case."""
    try:
        parser.validate_cases([case])
    except error:
        return False
    return True


def _value_fits(value: str) -> bool:
    """Return whether one string fits a single directive value."""
    if not 1 <= len(value) <= VALUE_LIMIT:
        return False
    if CONTROL.search(value) is not None:
        return False
    if value != value.strip():
        return False
    return not value.endswith("\\")


@given(st.text(max_size=CASE_ID_LIMIT + 6))
@settings(max_examples=200)
def test_an_identity_is_accepted_exactly_when_it_names_a_safe_unit(value: str) -> None:
    """Accept a case identity if and only if it can name a probe unit."""
    parser = load_parser_module()

    accepted = _accepts(parser, parser.ProbeError, _case(value))

    assert accepted is (CASE_ID.fullmatch(value) is not None), value


@given(st.text(max_size=VALUE_LIMIT + 8))
@settings(max_examples=200)
@example("")
@example("v" * VALUE_LIMIT)
@example("v" * (VALUE_LIMIT + 1))
@example("1%\nX=1")
@example(" 400%")
@example("400% ")
@example("400%\\")
def test_a_value_is_accepted_exactly_when_it_fits_one_directive(value: str) -> None:
    """Accept a value if and only if it is bounded and control-free."""
    parser = load_parser_module()

    accepted = _accepts(parser, parser.ProbeError, _case("ok", value))

    assert accepted is _value_fits(value), repr(value)


@given(st.lists(IDENTITIES, min_size=1, max_size=5, unique=True))
# The property writes and reclaims a real probe directory per example, so
# it is bound by I/O on a shared host rather than by the default deadline.
@settings(max_examples=25, deadline=None)
def test_every_requested_case_is_observed_once_in_request_order(ids: list[str]) -> None:
    """Return one correlated observation per case and reclaim the probes."""
    parser = load_parser_module()
    cases = parser.validate_cases([_case(case_id) for case_id in ids])

    observations, directory = parser._observe_cases(ProbeRecorder(), BINARY, cases)

    assert [observation["id"] for observation in observations] == ids, observations
    assert not directory.exists(), "the probe directory must be reclaimed"


@pytest.mark.parametrize(
    ("case_id", "accepted"),
    [
        pytest.param("a" * CASE_ID_LIMIT, True, id="identity-at-limit"),
        pytest.param("a" * (CASE_ID_LIMIT + 1), False, id="identity-over-limit"),
    ],
)
def test_the_identity_bound_is_exact(case_id: str, accepted: bool) -> None:
    """Accept a 64-character identity and reject one character more."""
    parser = load_parser_module()

    expected = f"{case_id!r} must be accepted={accepted}"
    assert _accepts(parser, parser.ProbeError, _case(case_id)) is accepted, expected


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        pytest.param("v" * VALUE_LIMIT, True, id="value-at-limit"),
        pytest.param("v" * (VALUE_LIMIT + 1), False, id="value-over-limit"),
    ],
)
def test_the_value_bound_is_exact(value: str, accepted: bool) -> None:
    """Accept a 256-character value and reject one character more."""
    parser = load_parser_module()

    expected = f"a {len(value)}-character value must be accepted={accepted}"
    assert _accepts(parser, parser.ProbeError, _case("ok", value)) is accepted, expected
