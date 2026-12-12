"""Focused tests for the Make variable continuation parser.

`make molecule` schedules every scenario through the Makefile variable that
lists them, and that list is spread over backslash-continued lines. The parser
therefore decides what actually belongs to the value, so these tests pin its
contract directly: what a continuation joins, where it stops, what trailing
whitespace after a backslash means, and what a terminal backslash does when no
line follows. A scenario that silently dropped out of the parsed value would
stop being scheduled without any other test failing, which is why the edge
cases below are named individually rather than sampled.
"""

from molecule_makefile_test_utils import _continued_words, _make_variable_words


def test_a_value_without_a_backslash_is_split_in_place() -> None:
    """A single-line value needs no continuation line at all."""
    assert _continued_words([], 0, "alpha beta") == ("alpha", "beta"), (
        "a value with no continuation must still split into words"
    )


def test_a_trailing_backslash_joins_the_next_line() -> None:
    """A trailing backslash continues the value onto the following line."""
    lines = ["beta \\", "gamma"]

    assert _continued_words(lines, 0, "alpha \\") == ("alpha", "beta", "gamma"), (
        "a trailing backslash must join the following line to the value"
    )


def test_the_value_ends_at_the_first_line_without_a_backslash() -> None:
    """The first line without a backslash still contributes its words."""
    lines = ["beta \\", "gamma", "delta"]

    assert _continued_words(lines, 0, "alpha \\") == ("alpha", "beta", "gamma"), (
        "the value must end after the first line without a backslash"
    )


def test_an_uncontinued_value_does_not_consume_following_lines() -> None:
    """A value ending on its own line must not read the lines after it."""
    assert _continued_words(["OTHER = beta"], 0, "alpha") == ("alpha",), (
        "a complete value must not read the lines that follow it"
    )


def test_a_terminal_backslash_stops_without_reading_past_the_file() -> None:
    """A value continued past the last line must not invent or lose words."""
    assert _continued_words(["beta \\"], 1, "alpha \\") == ("alpha",), (
        "a continuation with no line left must stop at the words parsed"
    )


def test_a_blank_line_ends_the_value_without_contributing_words() -> None:
    """A continued blank line contributes nothing and stops the parse."""
    assert _continued_words(["", "gamma"], 0, "alpha \\") == ("alpha",), (
        "a continued blank line must end the value without adding words"
    )


def test_an_empty_continued_segment_contributes_no_words() -> None:
    """A segment holding only a backslash joins nothing, and parsing goes on."""
    assert _continued_words(["\\", "gamma"], 0, "alpha \\") == ("alpha", "gamma"), (
        "a segment holding only a backslash must add no word"
    )


def test_whitespace_after_a_backslash_still_continues() -> None:
    """Trailing spaces after a backslash must not end the continuation."""
    assert _continued_words(["beta"], 0, "alpha \\  ") == ("alpha", "beta"), (
        "trailing whitespace after a backslash must still continue the value"
    )


def test_words_split_on_any_whitespace() -> None:
    """Tabs and runs of spaces separate words exactly as single spaces do."""
    assert _continued_words([], 0, "alpha\tbeta   gamma") == (
        "alpha",
        "beta",
        "gamma",
    ), "tabs and runs of spaces must separate words as one space does"


def test_a_makefile_list_spread_over_continuations_parses_whole() -> None:
    """The scheduled-target list parses across every backslash continuation."""
    makefile = "TARGETS = \\\n\talpha \\\n\tbeta\n\nrun:\n\t@echo done\n"

    assert _make_variable_words(makefile, "TARGETS") == ("alpha", "beta"), (
        "the scheduled-target list must survive every continuation"
    )
