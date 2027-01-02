"""The tail of a stream is its bounded end, read without reading it all."""

from __future__ import annotations

import io
import typing as typ

from ansible_runner.exceptions import AnsibleRunnerException
from hypothesis import example, given
from hypothesis import strategies as st
from role_harness import FailedRoleResult
from role_harness.run_report import StreamUnreadable
from role_harness.runner_diagnostics import (
    TAIL_CHARACTERS,
    TAIL_LINES,
    TERMINAL_CODES,
    tail_of,
)
from role_harness.runner_streams import TAIL_WINDOW_BYTES, read_windows, window_of
from role_harness.runner_support import _parse_role_result, _RunnerLike
from role_harness_stop_doubles import StoppedRunner, events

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


class _NoStreams(StoppedRunner):
    """A run whose output files are gone."""

    @property
    def stdout(self) -> io.TextIOWrapper:
        """Raise as ansible-runner does for a missing file."""
        msg = "stdout missing"
        raise AnsibleRunnerException(msg)

    @property
    def stderr(self) -> io.TextIOWrapper:
        """Raise as the file system does."""
        msg = "no such file"
        raise OSError(msg)


def test_a_stream_that_cannot_be_read_is_typed_and_said() -> None:
    """The failure is not passed off as output."""
    result = _parse_role_result(
        typ.cast("_RunnerLike", runner := _NoStreams(events=events())),
        read_windows(runner),
    )

    assert isinstance(result, FailedRoleResult), result
    found = result.diagnostics
    assert found is not None, result

    assert found.output_tail == StreamUnreadable("stdout", "stdout missing"), found
    assert found.error_tail == StreamUnreadable("stderr", "no such file"), found
    assert "stdout could not be read: stdout missing" in repr(found), found


def test_the_streams_read_are_left_whole_for_the_next_reader() -> None:
    """Each access is a new handle; the reader closes only its own."""
    handles: list[io.TextIOWrapper] = []

    class Recording(StoppedRunner):
        """A run whose every handle on the output is recorded."""

        @property
        def stdout(self) -> io.TextIOWrapper:
            """Open and record a new handle."""
            handles.append(io.TextIOWrapper(io.BytesIO(b"kept\n"), encoding="utf-8"))
            return handles[-1]

    runner = Recording(events=events())

    assert read_windows(runner) == read_windows(runner), "the same text twice"
    assert [handle.closed for handle in handles] == [True, True], handles
