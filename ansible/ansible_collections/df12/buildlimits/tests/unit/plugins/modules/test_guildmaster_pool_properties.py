"""Property tests for the guildmaster pool's observation helpers.

The example tests pin documented regressions; these properties cover the open
input spaces the helpers claim to handle: journal text built from accepted and
near-miss lines, property text built from signs, digits and whitespace, and any
sequence of invocation IDs across an observation.
"""

from __future__ import annotations

import re

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_pool,
    systemd_show,
)
from hypothesis import given, settings
from hypothesis import strategies as st

CAPACITY_PREFIX = "token pool capacity "

# The accepted grammar, written independently of the helper's own pattern: the
# phrase, a space, decimal digits, then only whitespace to the line's end.
ACCEPTED_CAPACITY = re.compile(r"token pool capacity (\d+)\s*$")
ACCEPTED_INTEGER = re.compile(r"-?\d+")

_DIGITS = st.integers(min_value=0, max_value=10**9)


def _matching_lines() -> st.SearchStrategy[str]:
    """Return lines the accepted grammar accepts.

    Returns
    -------
    hypothesis.SearchStrategy[str]
        Capacity lines with optional trailing whitespace.
    """
    return st.builds(
        lambda value, pad: f"{CAPACITY_PREFIX}{value}{' ' * pad}",
        _DIGITS,
        st.integers(0, 3),
    )


def _near_miss_lines() -> st.SearchStrategy[str]:
    """Return lines that resemble a capacity message but are rejected.

    Returns
    -------
    hypothesis.SearchStrategy[str]
        Lines with a doubled sign of spacing, a suffix, or no phrase.
    """
    return st.builds(
        lambda template, value: template.format(value),
        st.sampled_from([
            "token pool capacity {0} (stale)",
            "token pool capacity  {0}",
            "token  pool capacity {0}",
            "capacity {0}",
            "token pool capacity -{0}",
        ]),
        _DIGITS,
    )


def _inert_lines() -> st.SearchStrategy[str]:
    """Return single-line text with no capacity phrase anywhere.

    Returns
    -------
    hypothesis.SearchStrategy[str]
        Arbitrary text that can never be read as a capacity message.
    """
    return st.text(max_size=30).filter(
        lambda text: "capacity" not in text and len(text.splitlines()) <= 1
    )


@given(st.lists(st.one_of(_matching_lines(), _near_miss_lines(), _inert_lines())))
def test_logged_capacity_is_the_last_matching_line(lines: list[str]) -> None:
    """The last accepted capacity line wins; a near miss never counts."""
    expected = None
    for line in lines:
        match = ACCEPTED_CAPACITY.search(line)
        if match:
            expected = int(match.group(1))
    assert guildmaster_pool.logged_capacity("\n".join(lines)) == expected, lines


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2", 2),
        (" 1 ", 1),
        ("-1", -1),
        ("--1", None),
        ("-+1", None),
        ("+1", None),
        ("-", None),
        ("1 2", None),
        ("²", None),
        (None, None),
    ],
    ids=[
        "plain",
        "surrounding-space",
        "negative",
        "doubled-sign",
        "mixed-signs",
        "plus-sign",
        "sign-only",
        "two-numbers",
        "superscript",
        "absent",
    ],
)
def test_optional_int_accepts_only_one_optional_sign(
    text: str | None, expected: int | None
) -> None:
    """Malformed signs and non-decimal digits denote no integer."""
    assert systemd_show.optional_int(text) == expected, text


@given(st.integers(min_value=-(10**18), max_value=10**18))
def test_optional_int_reads_rendered_integers(value: int) -> None:
    """Every rendered integer round-trips through the property parser."""
    assert systemd_show.optional_int(str(value)) == value, value


@given(
    st.one_of(
        st.none(),
        st.tuples(
            st.sampled_from(["", "-", "--", "+", "-+"]), _DIGITS, st.text(max_size=4)
        ).map(lambda parts: f"{parts[0]}{parts[1]}{parts[2]}"),
        st.text(max_size=20),
    )
)
def test_optional_int_is_total(text: str | None) -> None:
    """Any property text either denotes no integer or the integer it names."""
    result = systemd_show.optional_int(text)
    if result is None:
        return
    assert text is not None, "only text can denote an integer"
    assert ACCEPTED_INTEGER.fullmatch(text.strip()), (text, result)
    assert int(text.strip()) == result, (text, result)


@pytest.mark.parametrize(
    "line",
    [
        "token pool capacity 3",
        "token pool capacity 3   ",
        "client 4 token pool capacity 3",
    ],
    ids=["exact", "trailing-space", "prefixed"],
)
def test_logged_capacity_accepts_the_documented_forms(line: str) -> None:
    """A capacity line is accepted with trailing whitespace or a prefix."""
    assert guildmaster_pool.logged_capacity(f"{line}\n") == 3, line


@pytest.mark.parametrize(
    "line",
    [
        "token pool capacity 3 (stale)",
        "token pool capacity  3",
        "token  pool capacity 3",
        "capacity 3",
        "token pool capacity -3",
        "token pool capacity",
    ],
    ids=[
        "suffix",
        "doubled-space",
        "doubled-prefix-space",
        "no-phrase",
        "negative",
        "no-value",
    ],
)
def test_logged_capacity_rejects_near_miss_lines(line: str) -> None:
    """A near miss must never be read as a capacity."""
    assert guildmaster_pool.logged_capacity(f"{line}\n") is None, line


# No deadline: each example does file work, so its time tracks machine load.
@settings(deadline=None)
@given(
    first=st.text(alphabet="0123456789abcdef", max_size=8),
    final=st.text(alphabet="0123456789abcdef", max_size=8),
    capacity=st.one_of(st.none(), _DIGITS),
)
def test_read_pool_binds_capacity_to_the_unchanged_invocation(
    first: str, final: str, capacity: int | None
) -> None:
    """Capacity is reported only for an invocation observed unchanged."""
    invocations = iter((first, final))

    def run(argv: list[str]) -> tuple[int, str, str]:
        """Answer the unit and journal queries from the generated values.

        Returns
        -------
        tuple[int, str, str]
            A successful return code, the scripted output and empty stderr.
        """
        if argv[0] == "journalctl":
            text = "" if capacity is None else f"{CAPACITY_PREFIX}{capacity}\n"
            return 0, text, ""
        invocation = next(invocations)
        return 0, f"ActiveState=active\nInvocationID={invocation}\n", ""

    calls: list[list[str]] = []

    def recording_run(argv: list[str]) -> tuple[int, str, str]:
        """Record the command, then answer it.

        Returns
        -------
        tuple[int, str, str]
            The scripted answer for the recorded command.
        """
        calls.append(argv)
        return run(argv)

    observation = guildmaster_pool.read_pool(recording_run, "guildmaster.service")
    if not first:
        assert [call[0] for call in calls] == ["systemctl"], calls
        assert observation.capacity is None, observation
        assert observation.invocation_changed is False, observation
        assert not observation.properties["InvocationID"], observation
        return
    assert [call[0] for call in calls] == [
        "systemctl",
        "journalctl",
        "systemctl",
    ], calls
    assert calls[1][-1] == f"_SYSTEMD_INVOCATION_ID={first}", calls
    assert "--system" in calls[1], calls
    assert observation.invocation_changed == (final != first), observation
    assert observation.properties["InvocationID"] == final, observation
    if final == first:
        assert observation.capacity == capacity, observation
    else:
        assert observation.capacity is None, observation
