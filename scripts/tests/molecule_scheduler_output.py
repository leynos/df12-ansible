"""Render a simulated scheduler run as stable, comparable output.

Durations, instance suffixes, absolute log paths, elapsed milliseconds, and
process ids vary between runs and between poll intervals, so they are replaced
with placeholders before anything is compared. What remains is the structure an
operator sees: the summary rows in scheduled order, the forwarded signals, and
the telemetry stream.

Replacing the volatile values is what makes a snapshot of a run meaningful: it
pins the structure without pinning the host layout or the wall-clock timing.
"""

import collections.abc as cabc
import re

from molecule_scheduler_simulation import LOG_DIRECTORY, Simulation

DURATION_PATTERN = re.compile(r"\b\d+\.\d+s\b")
SUFFIX_PATTERN = re.compile(r"[\w-]*?-s\d{2}\b")
ELAPSED_PATTERN = re.compile(r'"elapsed_ms": \d+')
PID_PATTERN = re.compile(r"\bpid=\d+")


def normalise_output(lines: cabc.Sequence[str]) -> list[str]:
    """Replace volatile values with stable placeholders.

    Parameters
    ----------
    lines:
        Rendered output lines.

    Returns
    -------
    list[str]
        Lines with durations, suffixes, paths, and elapsed milliseconds
        replaced by placeholders.
    """
    normalised = []
    for line in lines:
        text = DURATION_PATTERN.sub("<DURATION>", line)
        text = SUFFIX_PATTERN.sub("<SUFFIX>", text)
        text = text.replace(str(LOG_DIRECTORY), "<LOG_DIRECTORY>")
        text = ELAPSED_PATTERN.sub('"elapsed_ms": <MILLISECONDS>', text)
        normalised.append(PID_PATTERN.sub("pid=<PID>", text))
    return normalised


def summary_rows(simulation: Simulation) -> dict[str, str]:
    """Return the reported status for each target, keyed by target.

    The summary must also list every target in the order it was scheduled, so
    this asserts the stable-order contract for every run it inspects.

    Returns
    -------
    dict[str, str]
        Status shown for each target.
    """
    lines = simulation.report.lines
    start = lines.index("\nMolecule scenario summary") + 1
    rows = [line.split() for line in lines[start : start + len(simulation.targets)]]
    assert [row[1] for row in rows] == list(simulation.targets), (  # ruff: ignore[assert] - test helper assertion
        "the summary must stay in scheduled order"
    )
    return {row[1]: row[0] for row in rows}


def rendered(simulation: Simulation, status: int) -> list[str]:
    """Return the run's output with volatile values replaced.

    Durations, instance suffixes, log paths, and process ids vary between runs,
    so they are replaced with placeholders before the snapshot is compared.

    Returns
    -------
    list[str]
        Operator output, forwarded signals, and telemetry, normalised.
    """
    return normalise_output([
        f"exit={status}",
        *simulation.report.lines,
        "== forwarded signals ==",
        *[f"pid={pid} signal={signum}" for pid, signum in simulation.forwards],
        "== telemetry ==",
        *[event.render() for event in simulation.telemetry.events],
    ])
