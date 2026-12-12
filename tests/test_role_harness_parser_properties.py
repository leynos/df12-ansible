"""Property tests for role harness parser helper invariants.

The parser helpers translate ansible-runner stats and event dictionaries into
the domain values exposed on ``RoleResult``. These tests generate malformed and
varied runner-shaped inputs so the harness contract tests and example-role
behaviour tests can rely on stable classification and stat aggregation.
"""

import collections.abc as cabc
import dataclasses
import typing as typ

import pytest
from hypothesis import given
from hypothesis import strategies as st
from role_harness import (
    FailedRoleResult,
    RoleFailureKind,
    SuccessfulRoleResult,
)
from role_harness.runner_support import (
    _classify_argument_error,
    _collect_argument_errors,
    _extract_argument_errors_from_event,
    _parse_role_result,
    _RunnerLike,
    _sum_stat,
)

if typ.TYPE_CHECKING:
    from role_harness.runner_support import _RunnerEvent

HOST_STAT_VALUES = st.dictionaries(
    st.text(min_size=1),
    st.one_of(st.integers(), st.none(), st.text()),
    max_size=12,
)
ARGUMENT_NAMES = st.lists(
    st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"),
            whitelist_characters="_",
        ),
        min_size=1,
        max_size=16,
    ),
    min_size=1,
    max_size=8,
)


@dataclasses.dataclass(slots=True)
class _GeneratedRunner:
    """Runner-shaped input for generated parser classification tests."""

    rc: int
    status: str
    stats: object
    events: cabc.Iterable[object]


class TestClassifyArgumentError:
    """Exercise the classify argument error contract."""

    def test_classify_argument_error_type_branch(self) -> None:
        """Classify a type-mismatch message as a "type" error with its variable."""
        errors = list(
            _classify_argument_error("argument 'foo' is of type int; expected str")
        )
        assert len(errors) == 1, "Assertion condition failed"
        assert errors[0].variable == "foo", "Assertion condition failed"
        assert errors[0].kind == "type", "Assertion condition failed"

    def test_classify_argument_error_choices_branch(self) -> None:
        """Classify a disallowed choice as a "choices" error with its variable."""
        errors = list(_classify_argument_error("value of bar must be one of: a, b, c"))
        assert len(errors) == 1, "Assertion condition failed"
        assert errors[0].variable == "bar", "Assertion condition failed"
        assert errors[0].kind == "choices", "Assertion condition failed"

    def test_classify_argument_error_other_branch(self) -> None:
        """Classify an unrecognised message as an "other" error with no variable."""
        errors = list(_classify_argument_error("some unknown validation message"))
        assert len(errors) == 1, "Assertion condition failed"
        assert not errors[0].variable, "Assertion condition failed"
        assert errors[0].kind == "other", "Assertion condition failed"

    def test_classify_argument_error_missing_branch_multiple_variables(self) -> None:
        """Split a missing-arguments message into one "missing" error per variable."""
        errors = list(
            _classify_argument_error("missing required arguments: alpha, beta")
        )
        assert {e.variable for e in errors} == {"alpha", "beta"}, (
            "Assertion condition failed"
        )
        assert all(e.kind == "missing" for e in errors), "Assertion condition failed"


class TestSumStat:
    """Exercise the sum stat contract."""

    @pytest.mark.parametrize(
        ("stats", "key", "expected"),
        [
            pytest.param(None, "changed", 0, id="none-stats"),
            pytest.param("not a mapping", "changed", 0, id="non-dict-stats"),
            pytest.param({"ok": {"host1": 1}}, "changed", 0, id="missing-key"),
            pytest.param(
                {"changed": "not a mapping"}, "changed", 0, id="non-dict-bucket"
            ),
            pytest.param(
                {"changed": {"localhost": 2, "ignored": "1", "skipped": None}},
                "changed",
                2,
                id="non-int-values-ignored",
            ),
        ],
    )
    def test_sum_stat_handles_degenerate_runner_stats(
        self,
        stats: object,
        key: str,
        expected: int,
    ) -> None:
        """Return the integer host-stat total for a key.

        Parameters
        ----------
        stats
            Runner statistics value under test, deliberately degenerate in most
            cases.
        key
            Statistic bucket name to sum.
        expected
            Integer total the contract requires for that case.

        Notes
        -----
        Missing keys, non-mapping stats and non-mapping buckets contribute
        zero, and non-integer host values are ignored rather than coerced.
        """
        assert _sum_stat(stats, key) == expected, "Assertion condition failed"


class TestExtractArgumentErrorsFromEvent:
    """Exercise the extract argument errors from event contract."""

    def test_extract_argument_errors_from_event_non_dict_event_data(self) -> None:
        """Return no errors when the event's "event_data" is not a dictionary."""
        assert (
            _extract_argument_errors_from_event({"event_data": "not-a-dict"}) == []
        ), "Assertion condition failed"

    def test_extract_argument_errors_from_event_non_dict_res(self) -> None:
        """Return no errors when the event data's "res" value is not a dictionary."""
        assert _extract_argument_errors_from_event({"event_data": {"res": 42}}) == [], (
            "Assertion condition failed"
        )

    def test_extract_argument_errors_from_event_non_list_argument_errors(self) -> None:
        """Return no errors when "argument_errors" is not a list."""
        event: _RunnerEvent = {"event_data": {"res": {"argument_errors": "not-a-list"}}}
        assert _extract_argument_errors_from_event(event) == [], (
            "Assertion condition failed"
        )


def test_collect_argument_errors_skips_non_str_entries() -> None:
    """Skip non-string entries when collecting argument errors from events."""
    event: _RunnerEvent = {
        "event_data": {
            "res": {"argument_errors": [42, None, "missing required arguments: x"]}
        }
    }
    errors = list(_collect_argument_errors((event,)))
    assert len(errors) == 1, "Assertion condition failed"
    assert errors[0].variable == "x", "Assertion condition failed"


@given(HOST_STAT_VALUES, st.text(min_size=1))
def test_sum_stat_sums_only_generated_integer_host_values(
    host_values: dict[str, object],
    key: str,
) -> None:
    """Verify that stat aggregation ignores malformed generated host values."""
    expected = 0
    for value in host_values.values():
        if isinstance(value, int):
            expected += value

    assert _sum_stat({key: host_values}, key) == expected, "Assertion condition failed"


@given(st.text())
def test_classify_argument_error_preserves_generated_messages(message: str) -> None:
    """Verify that generated argument errors keep their raw source message."""
    errors = list(_classify_argument_error(message))

    assert errors, "Assertion condition failed"
    assert all(error.message == message for error in errors), (
        "Assertion condition failed"
    )


@given(ARGUMENT_NAMES)
def test_classify_argument_error_splits_generated_missing_names(
    variable_names: list[str],
) -> None:
    """Verify that generated missing-argument lists classify every variable."""
    errors = list(
        _classify_argument_error(
            f"missing required arguments: {', '.join(variable_names)}"
        )
    )

    assert [error.variable for error in errors] == variable_names, (
        "Assertion condition failed"
    )
    assert all(error.kind == "missing" for error in errors), (
        "Assertion condition failed"
    )


@given(st.lists(st.one_of(st.none(), st.integers(), st.text()), max_size=8))
def test_collect_argument_errors_classifies_generated_string_entries(
    entries: list[object],
) -> None:
    """Verify that generated event payloads classify only string entries."""
    event: _RunnerEvent = {"event_data": {"res": {"argument_errors": entries}}}

    errors = list(_collect_argument_errors((event,)))
    expected_count = sum(1 for entry in entries if isinstance(entry, str))

    assert len(errors) >= expected_count, "Assertion condition failed"
    assert all(error.message in entries for error in errors), (
        "Assertion condition failed"
    )


@given(
    rc=st.integers(),
    status=st.one_of(st.just("successful"), st.text()),
    failed_count=st.integers(min_value=0, max_value=16),
)
def test_parse_classifies_generated_completed_runner_outcomes(
    rc: int,
    status: str,
    failed_count: int,
) -> None:
    """Verify generated complete inputs map to the applicable domain outcome.

    Parameters
    ----------
    rc
        Generated runner return value consumed only by the private adapter.
    status
        Generated runner completion label consumed only by the private adapter.
    failed_count
        Generated number of failed tasks in otherwise complete statistics.

    Notes
    -----
    A result is successful exactly when the adapter sees a zero return value,
    the successful completion label and no failed tasks. Every other generated
    case must expose the applicable ordered domain failure kinds.
    """
    result = _parse_role_result(
        typ.cast(
            "_RunnerLike",
            _GeneratedRunner(
                rc=rc,
                status=status,
                stats={
                    "changed": {"localhost": 1},
                    "ok": {"localhost": 2},
                    "failures": {"localhost": failed_count},
                },
                events=({"event": "playbook_on_stats"},),
            ),
        )
    )
    expected_kinds = tuple(
        kind
        for condition, kind in (
            (rc != 0 or status != "successful", RoleFailureKind.EXECUTION),
            (failed_count > 0, RoleFailureKind.TASK_FAILURES),
        )
        if condition
    )

    if expected_kinds:
        assert isinstance(result, FailedRoleResult), "Assertion condition failed"
        assert (
            tuple(reason.kind for reason in result.failure_reasons) == expected_kinds
        ), "Assertion condition failed"
    else:
        assert isinstance(result, SuccessfulRoleResult), "Assertion condition failed"
