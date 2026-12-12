"""The generated logs the profile-parser properties are written against.

The properties are only as good as the logs drawn for them. A generated log is
built the way ``ansible.posix.profile_tasks`` writes one -- a task's banner,
then a timestamp line naming *the previous task's* duration and the playbook's
cumulative elapsed time, and one further timestamp line after the summary
banner to close the final task.

Two choices carry weight. Durations are unique within a log, so a reader that
shifted the sequence by one task could not match the sequence it shifted. And
the summary rows are emitted sorted slowest first, which is what the callback
does, so a reader that keyed a duration to a task by position would read a
different task's time.

The reshaping helpers beside the generator build the bordered, coloured and
wrapped forms a real run leaves behind, so a property can assert that none of
them changes a reading.
"""

from __future__ import annotations

import typing as typ

import pytest
from hypothesis import strategies as st

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "ACTION_NAMES",
    "BORDER",
    "COLOURED_BORDER",
    "COLOURED_PAYLOAD_BORDER",
    "CONTINUATION",
    "DURATIONS",
    "PLAY_NAMES",
    "RULE_WIDTHS",
    "STATUS",
    "SUMMARY_ROW",
    "TASK_NAMES",
    "TOLERANCE",
    "WIDE_NAMES",
    "action_logs",
    "boxed_text",
    "coloured_text",
    "interrupted",
    "seconds",
    "wrap_line",
]

# Durations are compared with an absolute tolerance rather than exactly: the
# parser sums a duration out of its components, and the generator scales one,
# so the two agree on the time but not on the last bit of the float. A
# tolerance far smaller than the millisecond the durations are drawn from keeps
# two distinct durations distinguishable.
TOLERANCE = 1e-6


def seconds(values: cabc.Iterable[float | None]) -> object:
    """Return *values* for comparison at the precision they are reported to.

    A ``None`` is not a duration: it is the parser saying the callback never
    closed that task. Accepting it here would let a comparison fail with an
    opaque mismatch, so it is rejected by position instead.

    Returns
    -------
    object
        The matcher from pytest's public ``approx`` factory, accepting the
        parser's own arithmetic without depending on a private matcher type.
    """
    reported = list(values)
    unmeasured = [index for index, value in enumerate(reported) if value is None]
    assert not unmeasured, (  # ruff: ignore[assert] - test helper assertion
        f"the parser left the values at {unmeasured} unmeasured; this log "
        "closes every task it reports"
    )
    return pytest.approx(
        [value for value in reported if value is not None], rel=0, abs=TOLERANCE
    )


# Molecule's border prefix, and the two further spaces it indents a wrapped
# continuation by.
BORDER = "  │ "
CONTINUATION = "  │   "

# The border as a run that rendered colour writes it: the draw colour opens
# before the box glyph and is closed before the space, and a payload that
# colours itself opens its colour after the border on the same line. Both are
# what a real retained log contains, and neither may change a reading.
COLOURED_BORDER = "\x1b[2m│\x1b[0m "
COLOURED_PAYLOAD_BORDER = "\x1b[2m\x1b[36m│\x1b[0m "

# Task names a scenario can raise, including one that repeats: a scenario that
# applies the same role in two plays raises the same banner twice.
TASK_NAMES: typ.Final[tuple[str, ...]] = (
    "Apply the role",
    "Render the marker file",
    "Inspect the marker file",
    "Render the marker file",
    "Note the marker was rendered",
)
PLAY_NAMES: typ.Final[tuple[str, ...]] = (
    "Converge the role",
    "Confirm the role",
)
ACTION_NAMES: typ.Final[tuple[str, ...]] = (
    "converge",
    "verify",
    "idempotence",
)

# Durations are whole milliseconds and unique within a generated log, so a
# reading that shifted the sequence by one task could not match the sequence
# it shifted.
DURATIONS = st.integers(min_value=1, max_value=600_000)
STATUS = st.sampled_from(("changed: [demo]", "ok: [demo]", "skipping: [demo]"))
# The callback ends a task's summary row with its duration in seconds and the
# dashes it pads the name with, which is what tells a row from any other line.
SUMMARY_ROW = "{name} {rule} {seconds:.02f}s"

# The dashes in a row are padding, not a delimiter, so a wide enough name or a
# long enough duration can consume them: the callback fills a name field and
# right-aligns the duration in a fixed field beside it, and either can reach the
# boundary between the two. A generated log that always wrote a run of dashes
# could not reach that shape, which is how a reader that required one went
# unnoticed. The shortest rule here is the separator dash alone, which is what
# the longest task names in a real run leave.
RULE_WIDTHS = st.integers(min_value=0, max_value=48)

# Names long enough to reach the callback's name-field boundary, so a generated
# log can contain a row whose dashes the name has eaten. They are drawn beside
# the short ones rather than instead of them, because the ordinary narrow row is
# the shape most readings see.
WIDE_NAMES: typ.Final[tuple[str, ...]] = (
    "Ensure the module's Python package installer is available to the playbook",
    "Install the system packages the role declares as required dependencies",
    "Install system packages (RPM)",
)


def _millis(milliseconds: int) -> str:
    """Return a callback duration in the callback's own form.

    Returns
    -------
    str
        The duration as ``h:mm:ss.mmm``, exactly as the callback renders it.
    """
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    return f"{hours}:{minutes:02d}:{remainder // 1000:02d}.{remainder % 1000:03d}"


def _summary_rows(
    names: list[str], durations: list[int], rules: list[int]
) -> list[str]:
    """Return the callback's summary rows, sorted slowest first.

    Sorting means a reader cannot key a row to a task by position.

    Returns
    -------
    list[str]
        One formatted row per task.
    """
    rows = sorted(zip(names, durations, rules, strict=True), key=lambda row: -row[1])
    return [
        SUMMARY_ROW.format(name=name, rule="-" * rule, seconds=duration / 1000)
        for name, duration, rule in rows
    ]


@st.composite
def action_logs(
    draw: st.DrawFn, action_names: tuple[str, ...] = ACTION_NAMES
) -> tuple[str, list[float]]:
    """Return one retained log of a complete scenario action.

    The log is built the way the callback writes one: a task's banner, then a
    timestamp line naming the previous task's duration and the playbook's
    cumulative elapsed time, and one further timestamp line after the summary
    banner to close the final task.

    Parameters
    ----------
    draw
        Hypothesis's draw function, which :func:`~hypothesis.strategies.composite`
        supplies.
    action_names
        The actions the log may report running.

    Returns
    -------
    tuple[str, list[float]]
        The log, and the durations the callback reported, in task order.
    """
    task_count = draw(st.integers(min_value=1, max_value=len(TASK_NAMES)))
    # The callback prints one timestamp line before any task closes, so there
    # is one more duration than there are tasks.
    widths = draw(
        st.lists(
            DURATIONS,
            min_size=task_count + 1,
            max_size=task_count + 1,
            unique=True,
        )
    )
    names = draw(
        st.lists(
            st.one_of(st.sampled_from(TASK_NAMES), st.sampled_from(WIDE_NAMES)),
            min_size=task_count,
            max_size=task_count,
        )
    )
    action = draw(st.sampled_from(action_names))
    lines = [
        f"INFO     [demo > {action}] Executing",
        f"PLAY [{draw(st.sampled_from(PLAY_NAMES))}] ***",
    ]
    for index, name in enumerate(names):
        lines.extend((
            f"TASK [{name}] ***",
            (
                f"Monday 12 October 2026  10:46:02 +0200 "
                f"({_millis(widths[index])})        "
                f"{_millis(sum(widths[: index + 1]))}"
            ),
            draw(STATUS),
        ))
    lines.extend((
        "TASKS RECAP ***",
        (
            f"Monday 12 October 2026  10:46:03 +0200 "
            f"({_millis(widths[task_count])})        {_millis(sum(widths))}"
        ),
        "=" * 48,
    ))
    rules = draw(st.lists(RULE_WIDTHS, min_size=task_count, max_size=task_count))
    lines.extend(_summary_rows(names, widths[1:], rules))
    lines.append(f"INFO     [demo > {action}] Executed: Successful")
    return "\n".join(lines) + "\n", [width / 1000 for width in widths[1:]]


def interrupted(log: str) -> str:
    """Return *log* as it was left when the action was interrupted.

    The callback's summary banner is printed from ``v2_playbook_on_stats``,
    which the action never reached, so the log ends at the point the last task
    was still running.

    Returns
    -------
    str
        The log up to, but not including, the summary banner.
    """
    lines = log.splitlines()
    end = next(index for index, line in enumerate(lines) if "TASKS RECAP" in line)
    return "\n".join(lines[:end]) + "\n"


def boxed_text(log: str, *, width: int = 120) -> str:
    """Return *log* as Molecule's bordered, wrapped output.

    Molecule writes its border for every line of a command's output, and
    hard-wraps any line wider than the terminal it is rendering for at a space,
    indenting the continuation by two further spaces.

    Returns
    -------
    str
        One bordered line per input line, wrapped to *width*.
    """
    bordered = [f"{BORDER}{line}" for line in log.splitlines()]
    return "\n".join(wrap_line(line, width=width) for line in bordered) + "\n"


def coloured_text(log: str) -> str:
    """Return *log* as Molecule's bordered, coloured output.

    The border is drawn dim, so the escapes sit on both sides of the box glyph
    rather than before the line; a payload with a colour of its own opens it
    after the border on the same line. Wrapping is left to
    :func:`test_the_boxed_shape_reads_as_the_plain_one`, which already pairs
    the border with a continuation, so this shape varies colour alone.

    Returns
    -------
    str
        One coloured, bordered line per input line.
    """
    lines: list[str] = []
    for line in log.splitlines():
        border = COLOURED_PAYLOAD_BORDER if _paints_itself(line) else COLOURED_BORDER
        lines.append(f"{border}{line}\x1b[0m")
    return "\n".join(lines) + "\n"


def _paints_itself(line: str) -> bool:
    """Whether Molecule colours this line's payload after the border.

    Returns
    -------
    bool
        Whether the line is one Ansible colours by outcome.
    """
    return line.startswith(("TASK [", "RUNNING HANDLER [", "PLAY ["))


def wrap_line(line: str, *, width: int) -> str:
    """Return *line* wrapped the way Molecule's border wraps it.

    Returns
    -------
    str
        The line, with any overflow moved onto an indented continuation.
    """
    remainder = line
    pieces: list[str] = []
    while len(remainder) > width:
        split = remainder.rfind(" ", 0, width)
        if split <= len(BORDER):
            break
        pieces.append(remainder[:split])
        remainder = f"{CONTINUATION}{remainder[split + 1 :]}"
    return "\n".join([*pieces, remainder])
