"""The tail of a stream is a bounded suffix, read without reading it all."""

from __future__ import annotations

import io

from hypothesis import example, given
from hypothesis import strategies as st
from role_harness.runner_diagnostics import (
    CODE_SLACK_BYTES,
    TAIL_WINDOW_BYTES,
    TERMINAL_CODES,
    tail_of,
)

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


def _clean(text: str) -> str:
    """Return the text as the report shows it, before any bound."""
    return TERMINAL_CODES.sub("", text.replace("\r\n", "\n")).rstrip()


@given(
    chunks=st.lists(CHUNKS, max_size=300),
    window=st.integers(min_value=0, max_value=6000),
)
# More lines than are kept.
@example(chunks=["a\n"] * 100, window=TAIL_WINDOW_BYTES)
# One line longer than is kept, with no newline.
@example(chunks=["x" * 500] * 20, window=TAIL_WINDOW_BYTES)
# The window opens in the middle of a two-byte character.
@example(chunks=["é"] * 100, window=33)
# The window opens in the middle of a terminal code.
@example(chunks=["a" * 500, "\x1b[31m", "é" * 20], window=10)
def test_the_tail_is_a_bounded_suffix(chunks: list[str], window: int) -> None:
    """At most thirty lines and four thousand characters of the end."""
    text = "".join(chunks)

    tail = tail_of(io.BytesIO(text.encode()), window)

    assert tail.count("\n") < 30, tail
    assert len(tail) <= 4000, len(tail)
    assert _clean(text).endswith(tail), tail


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
    """Only the window and its slack are ever read."""
    stream = _CountingStream(b"x" * 20_000_000 + b"the end")

    tail = tail_of(stream)

    assert tail.endswith("the end"), tail[-20:]
    assert stream.handed_out <= TAIL_WINDOW_BYTES + CODE_SLACK_BYTES, stream.handed_out
