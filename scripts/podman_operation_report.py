#!/usr/bin/env python3
"""Render a reduced Podman trace as the table a reviewer reads.

The reduction produces numbers; this module turns them into the two tables the
step summary and the retained report file carry. It is separate from the
reduction because writing a table is a different job from arriving at the
figures in it, and because a reader debugging a wrong number wants the
arithmetic readable without the layout in between.

The durations are reported per operation. A single combined figure cannot
answer the question the measurement exists for — how much the futile `mount`
probes cost against the `podman cp` fallback they precede — because the copies
dominate any total that includes them. The refused probes are listed separately
again, since those are the ones a decision would recover and the successful
ones are the outcome that means the fast path works.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

__all__ = [
    "as_json",
    "operation_rows",
    "scenario_rows",
    "table",
]


class Reduction(typ.Protocol):
    """The one attribute `asdict` requires of the value it is given.

    Every reduction is a dataclass, and the field declarations are what make it
    one. Naming only that member lets the reductions be annotated structurally,
    rather than by importing each reduction's own class into the renderer that
    is meant to know nothing about them.
    """

    __dataclass_fields__: typ.ClassVar[dict[str, dataclasses.Field[typ.Any]]]


def as_json(value: Reduction) -> dict[str, object]:
    """Render a reduction dataclass as the mapping the summary file carries.

    Each reduction dataclass stores its figures in a dataclass field, so the
    ready-to-serialize form is its field mapping. It lives here, beside the
    rendering that reads the same mapping, rather than on the dataclasses
    themselves: the field mapping is the published shape of every reduction,
    and a method per class would be the same line repeated for each one.

    Parameters
    ----------
    value
        The reduction dataclass instance to render. It must be a dataclass
        instance, since that is the shape every reduction is built from.

    Returns
    -------
    dict[str, object]
        One key per attribute, ready for :func:`json.dumps`.

    Examples
    --------
    >>> import dataclasses
    >>> @dataclasses.dataclass
    ... class Counted:
    ...     mounts_failed: int
    >>> as_json(Counted(mounts_failed=2))
    {'mounts_failed': 2}
    """
    return dataclasses.asdict(value)


def _duration_text(entry: cabc.Mapping[str, object]) -> str:
    """Render one operation's duration as a total and a median.

    Returns
    -------
    str
        The operation's total and median milliseconds, or ``not reported`` when
        no call in the group carried a readable time. The two read differently
        on purpose: a missing time is not a total of zero.
    """
    total = entry.get("total_ms")
    if total is None:
        return "not reported"
    return f"{total} ({entry.get('median_ms')} median)"


def operation_rows(total: cabc.Mapping[str, object]) -> list[str]:
    """Render each operation's costs, and the refused probes on their own.

    Parameters
    ----------
    total
        The run's total breakdown, as :func:`summarise` reports it.

    Returns
    -------
    list[str]
        A table naming every operation the trace distinguishes, plus the
        refused `mount` probes the materiality test weighs. Every operation is
        listed even when it made no call, so an absent operation reads as "none
        of these happened" rather than as an omission. Empty when the summary
        carries no per-operation breakdown, which keeps an older summary file
        readable.
    """
    groups = typ.cast("dict[str, dict[str, object]]", total.get("by_operation", {}))
    if not groups:
        return []
    lines = ["", "| operation | calls timed | duration ms |", "| --- | --- | --- |"]
    for operation, entry in groups.items():
        counted = typ.cast("int", entry.get("count", 0))
        calls = f"{counted}" if counted else "none"
        lines.append(f"| {operation} | {calls} | {_duration_text(entry)} |")
    failed = typ.cast("dict[str, object]", total.get("failed_mount", {}))
    if failed.get("count"):
        lines.append(
            f"| mount (refused) | {failed['count']} | {_duration_text(failed)} |"
        )
    return lines


def scenario_rows(scenarios: cabc.Mapping[str, cabc.Mapping[str, object]]) -> list[str]:
    """Render one row per scenario that made a recorded call.

    Parameters
    ----------
    scenarios
        The per-scenario groups, as :func:`summarise` reports them.

    Returns
    -------
    list[str]
        The header, the separator, and one row per scenario, led by a blank
        line so the block separates from the table above it. Empty when no
        scenario made a call, because a section with nothing under it reads as
        a scenario that ran and did nothing.
    """
    if not scenarios:
        return []
    return [
        "",
        "| scenario | mount fail/ok | cp in/out | exec |",
        "| --- | --- | --- | --- |",
        *[
            f"| {scenario} | {group['mounts_failed']}/{group['mounts_succeeded']}"
            f" | {group['copies_to_container']}/{group['copies_from_container']}"
            f" | {group['executions']} |"
            for scenario, group in scenarios.items()
        ],
    ]


def table(summary: cabc.Mapping[str, object]) -> str:
    """Render the summary as the short table a reviewer reads.

    Parameters
    ----------
    summary
        The reduced summary, as :func:`summarise` reports it.

    Returns
    -------
    str
        A GitHub-flavoured Markdown table: the totals first, then the
        per-operation durations, then one row per scenario that made a
        recorded call.
    """
    total = typ.cast("dict[str, object]", summary["total"])
    lines = [
        "| metric | value |",
        "| --- | --- |",
        f"| mounts failed | {total['mounts_failed']} |",
        f"| mounts succeeded | {total['mounts_succeeded']} |",
        f"| copies into containers | {total['copies_to_container']} |",
        f"| copies out of containers | {total['copies_from_container']} |",
        f"| exec calls | {total['executions']} |",
        f"| other calls | {total['other']} |",
        f"| total operation ms | {total['total_duration_ms']} |",
        f"| median operation ms | {total['median_duration_ms']} |",
        f"| resource samples | {summary['resource_samples']} |",
        f"| gate span s | {summary['gate_span_seconds']} |",
    ]
    lines += operation_rows(total)
    scenarios = typ.cast("dict[str, dict[str, object]]", summary["scenarios"])
    lines += scenario_rows(scenarios)
    return "\n".join(lines)
