"""Apply and validate the fixture-gate exclusion register.

Every default gate must receive every discovered CodeGraph daemon fixture
unless a reviewed exception names the gates it skips and explains why. This
module owns that register and the per-gate coverage report, so the contract
tests can distinguish a genuine omission from a deliberate one.

Public API
----------
gated_inventory(inventory, exclusions)
    Return the paths not excused from every gate.
literal_oracle_gaps(discovered, inventory, typecheck_oracle, exclusions)
    Return missing typecheck enrolments and stale literal entries.
evaluate_gates(inventory, recordings, exclusions)
    Return one report per gate after applying the exclusion register.
render_reports(reports)
    Render a report as an assertion message.
validate_exclusions(inventory, exclusions)
    Reject an exclusion that is empty, stale or names an unknown gate.

Private helpers
---------------
_excluded_for(gate, exclusions)
    Return the paths an exclusion excuses from this gate.
_excused_from_every_gate(path, exclusions)
    Return whether an exclusion waives every gate for this path.
_exclusion_problem(path, exclusion, inventory)
    Return why an exclusion entry cannot be honoured, if it cannot.
_validate_exclusion(path, exclusion, inventory)
    Raise for one exclusion entry that cannot be honoured.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from codegraph_fixture_gate_contract import (
    GATE_NAMES,
    GATES,
    Gate,
    Recordings,
    _gate_subjects,
    path_is_covered,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc


@dc.dataclass(frozen=True, slots=True)
class Exclusion:
    """The gates one fixture path is deliberately excused from."""

    gates: tuple[str, ...]
    reason: str


@dc.dataclass(frozen=True, slots=True)
class GateReport:
    """The fixture paths one gate failed to receive."""

    name: str
    missing: tuple[str, ...]


# Paths are excused only with the gate names they skip and a written reason.
# The register is deliberately empty: an omission needs review evidence, not a
# default acceptance of every future fixture.
INTENTIONAL_EXCLUSIONS: typ.Final[dict[str, Exclusion]] = {}


class ExclusionError(ValueError):
    """Report an exclusion register entry that cannot be honoured."""


def _excluded_for(gate: Gate, exclusions: dict[str, Exclusion]) -> frozenset[str]:
    """Return the paths an exclusion excuses from this gate."""
    return frozenset(
        path for path, exclusion in exclusions.items() if gate.name in exclusion.gates
    )


def evaluate_gates(
    inventory: tuple[str, ...],
    recordings: Recordings,
    exclusions: dict[str, Exclusion],
) -> tuple[GateReport, ...]:
    """Report each gate's missing fixture paths after applying exclusions.

    Parameters
    ----------
    inventory : tuple[str, ...]
        Repository-relative fixture paths discovered on disk.
    recordings : Recordings
        Recorded invocations keyed by the Makefile target that produced them.
    exclusions : dict[str, Exclusion]
        Reviewed exceptions keyed by fixture path.

    Returns
    -------
    tuple[GateReport, ...]
        One report per gate, with missing paths sorted for stable messages.
    """
    reports = []
    for gate in GATES:
        subjects = _gate_subjects(gate, recordings[gate.target])
        excluded = _excluded_for(gate, exclusions)
        missing = tuple(
            sorted(
                path
                for path in inventory
                if path not in excluded and not path_is_covered(path, subjects)
            )
        )
        reports.append(GateReport(gate.name, missing))
    return tuple(reports)


def _excused_from_every_gate(
    path: str, exclusions: cabc.Mapping[str, Exclusion]
) -> bool:
    """Return whether an exclusion waives every gate for this path."""
    exclusion = exclusions.get(path)
    return exclusion is not None and set(GATE_NAMES) <= set(exclusion.gates)


def gated_inventory(
    inventory: tuple[str, ...], exclusions: cabc.Mapping[str, Exclusion]
) -> tuple[str, ...]:
    """Return the fixture paths that at least one gate must still receive.

    Parameters
    ----------
    inventory : tuple[str, ...]
        Repository-relative fixture paths discovered on disk.
    exclusions : collections.abc.Mapping[str, Exclusion]
        Reviewed exceptions keyed by fixture path.

    Returns
    -------
    tuple[str, ...]
        The inventory minus paths excused from every named gate.
    """
    return tuple(
        path for path in inventory if not _excused_from_every_gate(path, exclusions)
    )


def literal_oracle_gaps(
    discovered: tuple[str, ...],
    inventory: tuple[str, ...],
    typecheck_oracle: frozenset[str],
    exclusions: cabc.Mapping[str, Exclusion],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return missing typecheck enrolments and stale literal entries.

    Parameters
    ----------
    discovered : tuple[str, ...]
        Repository-relative fixture paths discovered on disk.
    inventory : tuple[str, ...]
        Discovered paths that at least one gate must still receive.
    typecheck_oracle : frozenset[str]
        The literal paths the typecheck contract expects.
    exclusions : collections.abc.Mapping[str, Exclusion]
        Reviewed exceptions keyed by fixture path.

    Returns
    -------
    tuple[tuple[str, ...], tuple[str, ...]]
        The ``files/`` fixtures that need a literal entry, excluding those
        excused from the typecheck gate, and the literal entries whose files
        no longer exist.
    """
    typecheck_excluded = frozenset(
        path
        for path, exclusion in exclusions.items()
        if "typecheck-collection" in exclusion.gates
    )
    files_inventory = tuple(
        path
        for path in inventory
        if "/files/" in path and path not in typecheck_excluded
    )
    missing = tuple(path for path in files_inventory if path not in typecheck_oracle)
    stale = tuple(sorted(typecheck_oracle - set(discovered)))
    return missing, stale


def render_reports(reports: tuple[GateReport, ...]) -> str:
    """Render the missing paths per gate for an assertion message.

    Parameters
    ----------
    reports : tuple[GateReport, ...]
        The gate reports to render.

    Returns
    -------
    str
        A semicolon-separated list of gates with missing paths, or a positive
        statement when every gate received every fixture.
    """
    rendered = [
        f"{report.name}: {list(report.missing)!r}"
        for report in reports
        if report.missing
    ]
    return "; ".join(rendered) or "every gate receives every fixture"


def _exclusion_problem(
    path: str, exclusion: Exclusion, inventory: tuple[str, ...]
) -> str | None:
    """Return why an exclusion entry cannot be honoured, if it cannot."""
    if path not in inventory:
        return f"exclusion names a path outside the fixture inventory: {path}"
    if not exclusion.reason.strip():
        return f"exclusion for {path} needs a written reason"
    if not exclusion.gates:
        return f"exclusion for {path} must name at least one gate"
    unknown = tuple(name for name in exclusion.gates if name not in GATE_NAMES)
    if unknown:
        return f"exclusion for {path} names unknown gates: {unknown!r}"
    return None


def _validate_exclusion(
    path: str, exclusion: Exclusion, inventory: tuple[str, ...]
) -> None:
    """Reject one exclusion entry that cannot be honoured.

    Raises
    ------
    ExclusionError
        If :func:`_exclusion_problem` names a problem with the entry.
    """
    problem = _exclusion_problem(path, exclusion, inventory)
    if problem is not None:
        raise ExclusionError(problem)


def validate_exclusions(
    inventory: tuple[str, ...], exclusions: cabc.Mapping[str, Exclusion]
) -> None:
    """Reject an exclusion that is empty, stale or names an unknown gate.

    Parameters
    ----------
    inventory : tuple[str, ...]
        Repository-relative fixture paths discovered on disk.
    exclusions : collections.abc.Mapping[str, Exclusion]
        The register to validate, keyed by fixture path.

    Raises
    ------
    ExclusionError
        If the path is not in the inventory, the reason has no non-whitespace
        character, no gate is named, or a gate name is unknown.
    """
    for path, exclusion in exclusions.items():
        _validate_exclusion(path, exclusion, inventory)
