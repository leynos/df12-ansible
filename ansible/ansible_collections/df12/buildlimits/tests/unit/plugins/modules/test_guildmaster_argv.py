"""Tests for deriving a guildmaster pool's capacity from its argument vector.

The cases mirror the daemon's own acceptance checks in leynos/guildmaster-rpm
(`packaging/check-tokens-option.sh`): every value the daemon rejects with exit
status 2 must be refused here, and every accepted form must give its value.
"""

from __future__ import annotations

import pytest
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_argv,
)
from hypothesis import given
from hypothesis import strategies as st

PROGRAM = "/usr/bin/guildmaster"
LARGEST = 18446744073709551615


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["--tokens=4"], 4),
        (["--tokens", "4"], 4),
        (["--tokens=1"], 1),
        (["--tokens=007"], 7),
        (["--tokens=18446744073709551615"], LARGEST),
        (["-f", "--tokens", "4", "-s"], 4),
        (["--tokens=5", "--tokens", "6"], 6),
        (["--tokens", "6", "--tokens=5"], 5),
        # Only the last occurrence is parsed, so an earlier bad one is harmless.
        (["--tokens=0", "--tokens=2"], 2),
    ],
    ids=[
        "equals",
        "separate",
        "one",
        "leading-zeros",
        "largest",
        "other-options",
        "repeat-last-wins",
        "repeat-reversed",
        "bad-earlier-value",
    ],
)
def test_accepted_forms_give_the_last_value(options: list[str], expected: int) -> None:
    """Both documented forms are read, and a repeated option's last value wins."""
    actual = guildmaster_argv.capacity_from_argv([PROGRAM, *options])
    assert actual == expected, options


@pytest.mark.parametrize(
    "options",
    [
        ["--tokens=0"],
        ["--tokens", "0"],
        ["--tokens=-1"],
        ["--tokens=+2"],
        ["--tokens=2x"],
        ["--tokens= 2"],
        ["--tokens="],
        ["--tokens=0x2"],
        ["--tokens=2.5"],
        ["--tokens=18446744073709551616"],
        ["--tokens=99999999999999999999999"],
        ["--tokens=" + "9" * 5000],
        ["--tokens=٢"],
        ["--tokens=2", "--tokens=bad"],
    ],
)
def test_values_the_daemon_rejects_are_refused(options: list[str]) -> None:
    """Anything the patch rejects with status 2 cannot be a running pool's."""
    with pytest.raises(guildmaster_argv.ArgvError):
        guildmaster_argv.capacity_from_argv([PROGRAM, *options])


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ([], "no --tokens option"),
        (["-f", "-s"], "no --tokens option"),
        (["--tokens"], "no value"),
        (["-f", "--tokens"], "no value"),
        (["--tokensx"], "unrecognized"),
        (["--tokens3"], "unrecognized"),
        (["--", "--tokens=3"], "libfuse"),
        (["-o", "allow_other", "--tokens=3"], "libfuse"),
        # libfuse reads an attached `-o` group as options too, so this one
        # would override the earlier value in the daemon.
        (["--tokens=4", "-o--tokens=9"], "libfuse"),
    ],
)
def test_forms_without_a_modelled_capacity_fail_closed(
    options: list[str], reason: str
) -> None:
    """An absent, dangling, attached or unmodelled form is not guessed at."""
    with pytest.raises(guildmaster_argv.ArgvError, match=reason):
        guildmaster_argv.capacity_from_argv([PROGRAM, *options])


def test_the_program_name_is_never_an_option() -> None:
    """Only arguments after the program name are options."""
    with pytest.raises(guildmaster_argv.ArgvError):
        guildmaster_argv.capacity_from_argv(["--tokens=4"])


_NOISE = st.sampled_from(["-f", "-s", "-d", "--debug", "positional"])
_CAPACITY = st.integers(min_value=1, max_value=LARGEST)
_OPTION = st.builds(
    lambda value, is_joined: (
        [f"--tokens={value}"] if is_joined else ["--tokens", str(value)]
    ),
    _CAPACITY,
    st.booleans(),
)


@given(
    st.lists(
        st.one_of(_NOISE.map(lambda arg: [arg]), _OPTION),
        min_size=1,
    )
)
def test_the_last_option_always_decides(groups: list[list[str]]) -> None:
    """Whatever surrounds and repeats it, the last ``--tokens`` value wins."""
    argv = [PROGRAM, *(arg for group in groups for arg in group)]
    option_groups = [group for group in groups if group[0].startswith("--tokens")]
    if not option_groups:
        with pytest.raises(guildmaster_argv.ArgvError):
            guildmaster_argv.capacity_from_argv(argv)
        return
    last = option_groups[-1]
    expected = int(last[0].partition("=")[2] if "=" in last[0] else last[1])
    assert guildmaster_argv.capacity_from_argv(argv) == expected, argv


@given(st.text(max_size=30))
def test_a_value_is_accepted_only_when_it_is_a_plain_positive_integer(
    text: str,
) -> None:
    """The value grammar is ASCII digits, nonzero and within 64 bits, nothing else."""
    argv = [PROGRAM, f"--tokens={text}"]
    is_plain = text.isascii() and text.isdigit()
    if is_plain and 0 < int(text) <= LARGEST:
        assert guildmaster_argv.capacity_from_argv(argv) == int(text), text
    else:
        with pytest.raises(guildmaster_argv.ArgvError):
            guildmaster_argv.capacity_from_argv(argv)
