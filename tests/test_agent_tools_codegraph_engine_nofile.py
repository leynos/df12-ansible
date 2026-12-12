"""Contract and property tests for the CodeGraph engine descriptor cap.

``agent_tools_codegraph_daemon_nofile_limit`` renders ``LimitNOFILE=`` into the
resource-control drop-in. Linux limits inotify per user, so a leaking engine
can exhaust a host's instances; each instance is a descriptor, so the cap
bounds them. The property test evaluates the role's own validation expression
against an independent model of the accepted range, and the contract test pins
where the gate runs.
"""

import typing as typ

import pytest
from codegraph_daemon_expression_utils import daemon_tasks, evaluate
from hypothesis import given, settings
from hypothesis import strategies as st
from test_yaml_task_utils import find_yaml_task

MANAGED_CONDITION = "agent_tools_manage_codegraph_daemon | bool"
UNIT_TASK = "Install the CodeGraph engine system unit"
NOFILE_VARIABLE = "agent_tools_codegraph_daemon_nofile_limit"
NOFILE_TASK = "Verify CodeGraph engine file descriptor limit"
MIN_NOFILE = 64
MAX_NOFILE = 1048576


def _nofile_expression() -> str:
    """Return the role's descriptor-cap validation expression."""
    task = find_yaml_task(daemon_tasks(), NOFILE_TASK)
    args = typ.cast("dict[str, object]", task["ansible.builtin.assert"])
    return typ.cast("list[str]", args["that"])[0]


def _accepts_nofile(value: object) -> bool:
    """Return whether the role's descriptor-cap expression accepts *value*."""
    return evaluate(_nofile_expression(), **{NOFILE_VARIABLE: value})


def _model_accepts_nofile(value: object) -> bool:
    """Return whether *value* is unset or a cap the engine and systemd tolerate."""
    text = str(value)
    if not text:
        return True
    return (
        text.isascii()
        and text.isdigit()
        and text[0] != "0"
        and len(text) <= len(str(MAX_NOFILE))
        and MIN_NOFILE <= int(text) <= MAX_NOFILE
    )


def _nofile_candidates() -> st.SearchStrategy[object]:
    """Return cap inputs spanning valid, boundary, and malformed values."""
    return st.one_of(
        st.integers(min_value=-5, max_value=MIN_NOFILE + 5),
        st.integers(min_value=MAX_NOFILE - 5, max_value=MAX_NOFILE + 5),
        st.integers(min_value=0, max_value=5000),
        st.integers(min_value=10**9, max_value=10**30).map(str),
        # Beyond Python's integer-conversion digit limit, where Jinja's
        # ``int(0)`` silently returns 0 instead of the number.
        st.integers(min_value=4300, max_value=6000).map(lambda n: "9" * n),
        st.sampled_from(("", "256k", "64 ", "0", "010", "infinity", "%")),
        st.none(),
        st.text(max_size=8),
    )


@given(value=_nofile_candidates())
@settings(max_examples=300)
def test_nofile_validation_matches_supported_range(value: object) -> None:
    """The descriptor-cap gate must accept exactly 64-1048576 or empty.

    A cap below 64 would starve the engine of client sockets, and one above
    ``fs.nr_open`` cannot be applied by systemd. The property passes when the
    role's expression agrees with that model for every generated value.

    """
    assert _accepts_nofile(value) is _model_accepts_nofile(value), (
        f"descriptor cap validation disagrees with the supported range for {value!r}"
    )


def test_descriptor_cap_is_validated_before_the_unit_is_written() -> None:
    """Protect the ordering and ownership guard of the cap validation.

    The gate must run only while the role owns the engine and before the unit
    install, so an invalid cap fails before anything is written. The test
    passes when the gate precedes the unit task under the managed guard.

    """
    tasks = daemon_tasks()
    names = [task.get("name") for task in tasks]
    gate = find_yaml_task(tasks, NOFILE_TASK)

    assert names.index(NOFILE_TASK) < names.index(UNIT_TASK), (
        "the descriptor cap must be validated before the unit is written"
    )
    assert gate["when"] == MANAGED_CONDITION, (
        "the cap must be validated only while the role owns the engine"
    )


@pytest.mark.parametrize("digits", [4299, 4300, 5000], ids=lambda n: f"{n}-digits")
def test_nofile_validation_rejects_values_beyond_integer_conversion(
    digits: int,
) -> None:
    """Protect the gate against a cap too long to convert to an integer.

    Python refuses to convert a string of more than 4300 digits, and Jinja's
    ``int(0)`` then returns 0, which the empty-string branch would accept. The
    test passes when the role refuses such a cap.

    """
    assert not _accepts_nofile("9" * digits), (
        f"a {digits}-digit cap must be rejected, not read as zero"
    )
