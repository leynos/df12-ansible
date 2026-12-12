"""The observations one admission transition exposed to the oracle.

The type lives apart from the harness so the oracle, the suite and the focused
contracts can name it without importing the runner lifecycle.
"""

from __future__ import annotations

import dataclasses
import typing as typ

if typ.TYPE_CHECKING:
    from admission_transition_state import HostState
    from role_harness import RoleResult


@dataclasses.dataclass(frozen=True, slots=True)
class TransitionSnapshot:
    """Everything one production run exposed to the test.

    Parameters
    ----------
    result
        Parsed role result.
    events
        Ordered, deep-copied Ansible Runner events.
    uv_events
        ``uv`` substitute events for this run.
    systemctl_events
        ``systemctl`` substitute events for this run.
    status_events
        Status-delegate events for this run.
    journal_events
        ``journalctl`` substitute events for this run.
    config_write_marker
        Marker presence when the configuration replacement reported a change.
    host
        Host state after the run.
    """

    result: RoleResult
    events: tuple[dict[str, object], ...]
    uv_events: tuple[dict[str, object], ...]
    systemctl_events: tuple[dict[str, object], ...]
    status_events: tuple[dict[str, object], ...]
    journal_events: tuple[dict[str, object], ...]
    config_write_marker: bool | None
    host: HostState
