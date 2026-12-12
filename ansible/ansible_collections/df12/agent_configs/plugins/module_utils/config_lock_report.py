"""The report describing how one configuration transaction used its lock.

:class:`LockReport` carries the outcome and whole-millisecond durations of one
transaction. It lives apart from :mod:`config_lock` so that module stays inside
the module-size ceiling; :mod:`config_lock` re-exports it for its callers.

Scope is cooperative same-host processes only: NFS-shared files and
non-cooperating writers are not covered. See ADR 005 and the 0.2.0 migration
note for the full contract.
"""

from __future__ import annotations

import dataclasses


@dataclasses.dataclass(slots=True)
class LockReport:
    """Describe how one configuration transaction used its sibling lock.

    Attributes
    ----------
    outcome : str
        ``"acquired"``, ``"contended"``, or ``"unlocked"`` (check mode with no
        lock file, or an absent parent).
    wait_ms : int
        Whole milliseconds spent waiting for the exclusive lock.
    total_ms : int
        Whole milliseconds from opening the lock until release completed.
    """

    outcome: str
    wait_ms: int
    total_ms: int = 0
