"""Judge which designated admission nodes ran, from outcomes and the trace.

The evidence plugin asks two questions of a run: did each designated node reach
a passing call phase, and did the trace record a completed execution for it.
Both answers are pure functions of their inputs, so they live apart from the
plugin's hooks.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc


def _completed_node(example: object) -> str | None:
    """Return the node a trace record completed, or ``None`` when it is not one.

    Parameters
    ----------
    example
        One entry of the trace's ``examples`` list.

    Returns
    -------
    str | None
        The node id when ``kind`` is ``node`` and ``completed`` is exactly
        ``True``; ``None`` for every other record.
    """
    if not isinstance(example, dict):
        return None
    if example.get("kind") != "node" or example.get("completed") is not True:
        return None
    node = example.get("node")
    return node if isinstance(node, str) else None


def missing_node_evidence(
    trace: cabc.Mapping[str, object], required: cabc.Sequence[str]
) -> list[str]:
    """Return required nodes with no completion record.

    Parameters
    ----------
    trace
        Parsed trace.
    required
        Node ids the suite must run.

    Returns
    -------
    list[str]
        Problems naming each missing node. Only a record whose ``kind`` is
        ``node`` and whose ``completed`` is exactly ``True`` counts.
    """
    examples = trace.get("examples", [])
    records = examples if isinstance(examples, list) else []
    recorded = {node for example in records if (node := _completed_node(example))}
    return [
        f"{node}: no execution evidence" for node in required if node not in recorded
    ]


def node_problems(
    required: cabc.Sequence[str], outcomes: cabc.Mapping[str, cabc.Mapping[str, str]]
) -> list[str]:
    """Describe every designated node that did not run and pass.

    Parameters
    ----------
    required
        Node ids the suite must run.
    outcomes
        Each node's phase outcomes, keyed by ``setup``, ``call`` and
        ``teardown``.

    Returns
    -------
    list[str]
        Named problems, empty when every designation passed.
    """
    problems: list[str] = []
    for node in required:
        phases = outcomes.get(node, {})
        if not phases:
            problems.append(f"{node}: never collected")
            continue
        if phases.get("call") != "passed":
            problems.append(f"{node}: call was {phases.get('call', 'missing')}")
        problems.extend(
            f"{node}: {phase} failed"
            for phase in ("setup", "teardown")
            if phases.get(phase) == "failed"
        )
    return problems
