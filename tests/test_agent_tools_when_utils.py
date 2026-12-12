"""Shared assertions for agent_tools task when clauses."""

import collections.abc as cabc


def has_when_flag(task: cabc.Mapping[str, object], flag: str) -> bool:
    """Return True if *flag* appears in the task's when: clause."""
    match task.get("when", []):
        case str() as when:
            return flag in when
        case [*clauses] | (*clauses,):
            return any(flag in str(clause) for clause in clauses)
        case _:
            return False
