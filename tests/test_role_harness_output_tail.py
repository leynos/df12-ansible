"""The tail of a stream is its bounded end, read without reading it all."""

from __future__ import annotations

import io

from hypothesis import example, given
from hypothesis import strategies as st
from role_harness.runner_diagnostics import (
    TAIL_CHARACTERS,
    TAIL_LINES,
    TERMINAL_CODES,
    tail_of,
)
from role_harness.runner_streams import TAIL_WINDOW_BYTES, window_of

CHUNKS = st.sampled_from([
    "a",
    "é",
    "€",
    " ",
    "\n",
    "\r\n",
    "\x1b[31m",
    "\x1b[0m",
    "x" * 500,
])


def _bounded(text: str) -> str:
    """Return what the report should show of a stream read whole."""
    clean = TERMINAL_CODES.sub("", text.replace("\r\n", "\n")).rstrip()
    return "\n".join(clean.split("\n")[-TAIL_LINES:])[-TAIL_CHARACTERS:]


def _tail(text: str, window: int = TAIL_WINDOW_BYTES) -> str:
    """Read and bound a stream of the text."""
    return tail_of(window_of(io.BytesIO(text.encode()), window))


@given(chunks=st.lists(CHUNKS, max_size=100))
# More lines than are kept.
@example(chunks=["a\n"] * 100)
# One line longer than is kept, with no newline.
@example(chunks=["x" * 500] * 20)
def test_a_stream_read_whole_gives_exactly_its_end(chunks: list[str]) -> None:
    """The last thirty lines or four thousand characters, neither more nor less."""
    text = "".join(chunks)

    assert _tail(text) == _bounded(text), text


@given(
    chunks=st.lists(CHUNKS, max_size=300),
    window=st.integers(min_value=200, max_value=6000),
)
# The window opens in the middle of a two-byte character.
@example(chunks=["é"] * 300, window=233)
# The window is almost all terminal codes.
@example(chunks=["\x1b[31m"] * 300, window=200)
def test_a_cut_stream_still_ends_with_its_last_line(
    chunks: list[str], window: int
) -> None:
    """Whatever the cut opens on, the final text survives and is the end."""
    text = "".join(chunks) + "\nthe final error"

    tail = _tail(text, window)

    assert tail.endswith("the final error"), tail
    assert tail.count("\n") < TAIL_LINES, tail
    assert len(tail) <= TAIL_CHARACTERS, len(tail)
    assert _bounded(text).endswith(tail), tail


def test_a_window_of_codes_keeps_the_error_after_them() -> None:
    """Removing the codes first would leave less than the slack."""
    text = "\x1b[31m" * 100 + "the final error"

    assert _tail(text, 100) == "the final error", _tail(text, 100)


class _CountingStream(io.BytesIO):
    """A stream that counts the bytes it hands out."""

    handed_out = 0

    def read(self, size: int | None = -1, /) -> bytes:
        """Read, and count what was read.

        Returns
        -------
        bytes
            The bytes read.
        """
        data = super().read(size)
        self.handed_out += len(data)
        return data


def test_one_huge_line_is_not_read_whole() -> None:
    """Only the window is ever read."""
    stream = _CountingStream(b"x" * 20_000_000 + b"the end")

    tail = tail_of(window_of(stream))

    assert tail.endswith("the end"), tail[-20:]
    assert stream.handed_out <= TAIL_WINDOW_BYTES, stream.handed_out
