"""The words the script logs: the one place that names the role's settings.

The decision and the actions deal in sizes and outcomes. What an operator reads
in the journal, including the names of the Ansible variables that change the
outcome, is built here.
"""

from __future__ import annotations

import typing as typ

from journald_flush_policy import SETTLE_SECONDS, format_size

if typ.TYPE_CHECKING:
    from journald_flush_apply import FlushResult
    from journald_flush_policy import Decision, Observation, Policy

RAISE_OR_SHED = (
    "Raise system_journald_flush_max_runtime_size or set "
    "system_journald_flush_oversize to shed"
)


def refusal(observation: Observation, policy: Policy) -> str:
    """Explain why an oversize runtime journal is not flushed.

    Parameters
    ----------
    observation : Observation
        The host's state.
    policy : Policy
        The operator's limits.

    Returns
    -------
    str
        The failure text.
    """
    size = format_size(observation.runtime_bytes)
    limit = format_size(policy.max_runtime)
    if policy.oversize == "shed":
        return (
            f"the runtime journal is {size}, and the files journald is writing to "
            f"are {format_size(observation.unsheddable_bytes)} of it, which "
            f"exceeds the limit of {limit}; shedding removes archived files only, "
            "so it would not get under the limit, and nothing was deleted. "
            "Flushing it could outlast journald's watchdog and get journald "
            "killed. Raise system_journald_flush_max_runtime_size"
        )
    return (
        f"the runtime journal is {size}, which exceeds the limit of {limit}; "
        "flushing it could outlast journald's watchdog and get journald killed. "
        f"{RAISE_OR_SHED}"
    )


def shed_notice(lost: int, after: int, policy: Policy) -> str:
    """Report what shedding deleted and what it left.

    Parameters
    ----------
    lost : int
        The bytes deleted.
    after : int
        The runtime journal's size afterwards.
    policy : Policy
        The operator's limits.

    Returns
    -------
    str
        The notice, which claims the limit was met only when it was.
    """
    outcome = (
        f"leaving {format_size(after)}, within the limit of "
        f"{format_size(policy.max_runtime)}"
        if after <= policy.max_runtime
        else f"leaving {format_size(after)}, still over the limit of "
        f"{format_size(policy.max_runtime)}"
    )
    return (
        f"discarded {format_size(lost)} of the oldest archived runtime journal "
        f"files; {outcome}"
    )


def still_oversize(after: int, policy: Policy) -> str:
    """Explain why a flush was not attempted after shedding.

    Parameters
    ----------
    after : int
        The runtime journal's size after shedding.
    policy : Policy
        The operator's limits.

    Returns
    -------
    str
        The failure text.
    """
    return (
        f"shedding left the runtime journal at {format_size(after)}, over the "
        f"limit of {format_size(policy.max_runtime)}, so it was not flushed: "
        "flushing it could outlast journald's watchdog and get journald killed. "
        f"{RAISE_OR_SHED}"
    )


def waiting(observation: Observation, decision: Decision, directory: object) -> str:
    """Say what the script is waiting for.

    Parameters
    ----------
    observation : Observation
        The host's state.
    decision : Decision
        The decision, for the room needed.
    directory : object
        The persistent journal directory.

    Returns
    -------
    str
        The notice.
    """
    return (
        "journald is logging to memory only and persistent storage is "
        f"configured; waiting for {format_size(decision.required_free)} free on "
        f"{directory}, have {format_size(observation.free)} "
        f"(SystemKeepFree {format_size(observation.keep_free)} + runtime "
        f"journal {format_size(observation.runtime_bytes)} + one journal file "
        f"{format_size(observation.file_size)})"
    )


def settling(required: int) -> str:
    """Say that room has appeared and the script is waiting out journald's cache.

    Parameters
    ----------
    required : int
        The free space the flush needs.

    Returns
    -------
    str
        The notice.
    """
    return (
        f"{format_size(required)} is now free, enough to flush; waiting "
        f"{SETTLE_SECONDS:.0f} seconds before acting, because journald caches "
        "the free space for 30 seconds and a flush on the old figure can delete "
        "older persistent journal files"
    )


def flush_failed(problem: str, observation: Observation) -> str:
    """Describe a failed flush.

    Parameters
    ----------
    problem : str
        What the flush's outcome check found.
    observation : Observation
        The state the flush acted on.

    Returns
    -------
    str
        The failure text.
    """
    return f"{problem} (runtime journal was {format_size(observation.runtime_bytes)})"


def flushed(
    observation: Observation, result: FlushResult, where: tuple[object, int]
) -> str:
    """Describe a successful flush.

    Parameters
    ----------
    observation : Observation
        The state the flush acted on.
    result : FlushResult
        The flush's outcome.
    where : tuple[object, int]
        The persistent journal directory and the bytes free on its file system.

    Returns
    -------
    str
        The record line.
    """
    directory, free = where
    return (
        f"flushed {format_size(observation.runtime_bytes)} of runtime journal to "
        f"{directory} in {result.elapsed:.1f}s; journald had been logging to "
        f"memory only; {format_size(free)} free"
    )
