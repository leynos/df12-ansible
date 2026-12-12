"""The retained transcripts the profile-parser suites are written against.

The module also holds the helpers that build the small logs the suites assert
on. The recorded samples were captured from real Molecule runs of the
disposable fixture scenario, so they carry the shapes a real run takes rather
than the shape a test imagined. Two environments are represented: the coloured,
bordered shape a developer's terminal produces, and the plain one a CI job
retains. Paths that name a host -- the worktree, the run's temporary root, the
developer's home -- were rewritten to stand-ins when the samples were captured;
nothing else was altered.
"""

from __future__ import annotations

import re
import typing as typ
from pathlib import Path

if typ.TYPE_CHECKING:
    from molecule_profile_parser import ScenarioProfile

__all__ = [
    "ANSI_ESCAPE",
    "BORDER",
    "CASES_ROOT",
    "COLOURED_BORDER",
    "COLOURED_CASE",
    "COLOURED_CONTINUATION",
    "COLOURED_PAYLOAD_BORDER",
    "COMPLETE_ACTION",
    "CONTINUATION",
    "FAILURE_CASE",
    "INCOMPLETE_CASE",
    "NARROW_NAME_ROWS",
    "RECORDED_CASES",
    "SUCCESS_CASE",
    "WIDE_NAME_ROWS",
    "boxed",
    "log",
    "recorded",
    "task_rows",
    "timestamp",
]

# Two summary rows copied byte for byte from the retained logs of CI run
# 38287375166. Each task name is wider than the width the callback pads a name
# to, so the dashes that separate the name from the duration are consumed and
# only the single separator dash survives. They are held verbatim rather than
# rebuilt, because a row written to look like them would have to reproduce the
# callback's own field widths to be the same case -- and the two rows here are
# the slowest tasks that run measured, which is precisely what a reader that
# dropped them would misreport.
WIDE_NAME_ROWS: typ.Final[tuple[str, ...]] = (
    (
        "/home/runner/work/dev-env-rocky/dev-env-rocky/ansible/roles/packages : "
        "Install system packages (RPM) - 390.35s"
    ),
    (
        "df12.agent_configs.deepseek_tui : Ensure DeepSeek-TUI module Python "
        "package installer is available - 769.38s"
    ),
)

# The ordinary narrow shape the same run produced, for contrast: a name well
# inside its field, so the dashes are all that sits between the two.
NARROW_NAME_ROWS: typ.Final[tuple[str, ...]] = (
    "Install the baseline packages " + "-" * 26 + " 2.00s",
)

CASES_ROOT: typ.Final[Path] = (
    Path(__file__).resolve().parents[2]
    / "tests"
    / "fixtures"
    / "molecule_profiling"
    / "cases"
)
RECORDED_CASES: typ.Final[tuple[str, ...]] = tuple(
    path.name for path in sorted(CASES_ROOT.glob("*.stdout"))
)

SUCCESS_CASE: typ.Final[str] = "ordinary.success.stdout"
COLOURED_CASE: typ.Final[str] = "ordinary.coloured.stdout"
FAILURE_CASE: typ.Final[str] = "ordinary.failure.stdout"
INCOMPLETE_CASE: typ.Final[str] = "ordinary.incomplete.stdout"

# Molecule's border prefix, and the two further spaces it indents a wrapped
# continuation by.
BORDER = "  │ "
CONTINUATION = "  │   "

# Colour, as a writer emits it. Named here rather than imported from the
# parser: a test that stripped colour with the parser's own expression could
# not tell a reader that removes too much from one that removes the right
# amount.
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def recorded(case: str) -> str:
    """Return one recorded transcript.

    Returns
    -------
    str
        The transcript exactly as it was captured.
    """
    return (CASES_ROOT / case).read_text(encoding="utf-8")


def timestamp(previous: str, elapsed: str, *, second: int = 2) -> str:
    """Return one callback timestamp line.

    Returns
    -------
    str
        The line, padded the way the callback's ``filled()`` pads it.
    """
    return (
        f"Monday 12 October 2026  10:46:{second:02d} +0200 "
        f"({previous})        {elapsed}"
    )


def log(*lines: str) -> str:
    """Return the lines as one log.

    Returns
    -------
    str
        The log text.
    """
    return "\n".join(lines) + "\n"


def boxed(text: str) -> str:
    """Return *text* as Molecule's bordered output.

    Returns
    -------
    str
        One bordered line per input line.
    """
    return "\n".join(f"{BORDER}{line}" for line in text.splitlines()) + "\n"


def task_rows(profile: ScenarioProfile, ordinal: int) -> list[tuple[typ.Any, ...]]:
    """Return one action's tasks in the shape the snapshots record.

    Returns
    -------
    list[tuple[typ.Any, ...]]
        Each task's ordinal, name, handler flag and duration.
    """
    return [
        (task.ordinal, task.name, task.is_handler, task.seconds)
        for task in profile.actions[ordinal].tasks
    ]


# A two-task converge action run to completion: two banners, then the closing
# timestamp line and the summary the callback prints from
# ``v2_playbook_on_stats``. The durations are chosen so that a positional
# reading of the summary, which is sorted slowest first, disagrees with the
# correct one.
COMPLETE_ACTION = log(
    "INFO     [demo > converge] Executing",
    "TASK [First task] *******************************",
    timestamp("0:00:01.000", "0:00:01.000"),
    "changed: [demo]",
    "TASK [Second task] ******************************",
    timestamp("0:00:02.000", "0:00:03.000"),
    "ok: [demo]",
    "PLAY RECAP *************************************",
    "demo : ok=2 changed=1",
    "TASKS RECAP ************************************",
    timestamp("0:00:04.000", "0:00:07.000"),
    "================================================",
    "Second task ------------------------------------------ 4.00s",
    "First task ------------------------------------------- 2.00s",
    "INFO     [demo > converge] Executed: Successful",
)


# Molecule draws its border in dim colour and lets a coloured payload open its
# own colour straight after the vertical, so a run that rendered colour writes
# the escapes on both sides of the box glyph. The plain shape has neither.
COLOURED_BORDER = "\x1b[2m│\x1b[0m "
COLOURED_CONTINUATION = "\x1b[2m│\x1b[0m   "
COLOURED_PAYLOAD_BORDER = "\x1b[2m\x1b[36m│\x1b[0m "
