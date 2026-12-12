"""Report repository failures without exposing URL credential userinfo."""

from __future__ import annotations

import re
import typing as typ


class SkillRepositoryError(ValueError):
    """Report an invalid skill selection or ownership boundary safely."""


def reject(message: str) -> typ.NoReturn:
    """Reject a repository contract while stripping any credential userinfo.

    Parameters
    ----------
    message
        Validation category and source context safe to report to the operator.

    Raises
    ------
    SkillRepositoryError
        Always, with URL userinfo removed as a final reporting boundary.
    """
    safe_message = re.sub(
        r"(https?://|ssh://)[^/@\s]+@", r"\1", message, flags=re.IGNORECASE
    )
    raise SkillRepositoryError(safe_message)


def rollback_recovery_note(
    failures: list[tuple[str, OSError]],
    retained_backups: str | None,
    cleanup_path: str | None = None,
) -> str:
    """Format bounded recovery failures without nested exception messages.

    Parameters
    ----------
    failures : list of tuple of str and OSError
        Failed publication recovery operations labelled ``remove replacement``,
        ``restore backup``, or ``transaction cleanup``. Each category is reported
        separately with its first exception class and errno plus a failure count.
    retained_backups : str or None
        Backup directory known to remain because rollback could not restore it.
        Pass ``None`` when no backup data is known to be retained.
    cleanup_path : str or None
        Transaction directory whose cleanup raised an error. It is described as a
        cleanup target because a failed recursive removal may be partial.

    Returns
    -------
    str
        A bounded note containing operation categories, counts, and known paths.

    Examples
    --------
    >>> note = rollback_recovery_note(
    ...     [("restore backup", OSError(5, "private nested failure"))],
    ...     "/skills/.agent-skills-stage-example/backups",
    ... )
    >>> note.startswith("Skill pack rollback recovery incomplete:")
    True
    >>> "private nested failure" in note
    False
    >>> "Retained recovery data" in note
    True
    """
    operations = ("remove replacement", "restore backup", "transaction cleanup")
    details: list[str] = []
    for operation in operations:
        matching = [error for label, error in failures if label == operation]
        if not matching:
            continue
        first = matching[0]
        error_number = first.errno if isinstance(first.errno, int) else "unknown"
        details.append(
            f"{operation} failed (first failure: {type(first).__name__}, "
            f"errno={error_number}; {len(matching)} occurrence(s))"
        )
    cleanup_only = all(label == "transaction cleanup" for label, _ in failures)
    prefix = (
        "Skill pack transaction cleanup incomplete"
        if cleanup_only
        else "Skill pack rollback recovery incomplete"
    )
    note = f"{prefix}: {'; '.join(details)}."
    if retained_backups is not None:
        note += f" Retained recovery data: {retained_backups}."
    if cleanup_path is not None:
        note += f" Transaction cleanup target: {cleanup_path}."
    return note
