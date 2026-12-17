"""Decide whether journald needs a flush, and how much room it takes.

This is the pure half of the journald flush recovery: sizes in journald's
grammar, the settings journald runs with, what a host looks like, and the
choice of action. It touches no file and runs no command, so every branch is
testable without a host. ``journald_flush_recovery`` gathers the observation
and acts on the decision.
"""

from __future__ import annotations

import dataclasses
import enum
import re

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB
SIZE_PATTERN = re.compile(r"\A\s*(\d+)([KMGTPE]?)\s*\Z")
UNITS = {
    "": 1,
    "K": KIB,
    "M": MIB,
    "G": GIB,
    "T": 1024 * GIB,
    "P": 1024**5,
    "E": 1024**6,
}
DEFAULT_MAX_FILE_SIZE = 128 * MIB
DEFAULT_KEEP_FREE_CAP = 4 * GIB
SETTLED_BOOT_FLUSH_STATES = frozenset({"active", "failed"})


def parse_size(text: str) -> int:
    """Convert a journald size such as ``100G`` to bytes.

    Parameters
    ----------
    text : str
        Digits with an optional ``K``, ``M``, ``G``, ``T``, ``P`` or ``E``
        binary suffix. A bare number is bytes.

    Returns
    -------
    int
        The size in bytes.

    Raises
    ------
    ValueError
        If *text* is not in that grammar.
    """
    match = SIZE_PATTERN.match(text)
    if match is None:
        message = f"invalid size {text!r}"
        raise ValueError(message)
    return int(match.group(1)) * UNITS[match.group(2)]


def format_size(size: int) -> str:
    """Return *size* in the largest binary unit that keeps it above one.

    Parameters
    ----------
    size : int
        A size in bytes.

    Returns
    -------
    str
        For example ``1.5 GiB``.
    """
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < KIB:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= KIB
    return f"{value:.1f} TiB"


@dataclasses.dataclass(frozen=True, slots=True)
class Settings:
    """The effective journald settings the decision depends on."""

    storage: str
    keep_free: int
    file_size: int


def _journal_assignments(text: str) -> dict[str, str]:
    """Return the last ``[Journal]`` assignment of each key.

    Returns
    -------
    dict[str, str]
        Each key with its last value.
    """
    values: dict[str, str] = {}
    in_journal = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            in_journal = line == "[Journal]"
        elif in_journal and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def effective_settings(text: str, filesystem_bytes: int) -> Settings:
    """Work out the settings journald runs with from ``cat-config`` output.

    Parameters
    ----------
    text : str
        The output of ``systemd-analyze cat-config systemd/journald.conf``,
        in which a later assignment overrides an earlier one.
    filesystem_bytes : int
        The size of the journal's file system, for journald's default reserve
        of 15%, at most 4G.

    Returns
    -------
    Settings
        Storage mode, reserve and file size, with journald's defaults for any
        that are unset or empty.
    """
    values = _journal_assignments(text)
    keep_free = values.get("SystemKeepFree") or ""
    file_size = values.get("SystemMaxFileSize") or ""
    return Settings(
        storage=(values.get("Storage") or "auto").lower(),
        keep_free=(
            parse_size(keep_free)
            if keep_free
            else min(filesystem_bytes * 15 // 100, DEFAULT_KEEP_FREE_CAP)
        ),
        file_size=parse_size(file_size) if file_size else DEFAULT_MAX_FILE_SIZE,
    )


class Action(enum.Enum):
    """What the script should do about what it observed."""

    IDLE = "nothing: journald is not in the memory-only state"
    BACKOFF = "nothing: an earlier attempt failed recently"
    WAIT = "wait for room, already noted"
    NOTE_WAIT = "wait for room, and say so once"
    FLUSH = "flush"
    SHED = "shed the oldest archived runtime files, then flush"
    REFUSE = "refuse: the flush could outlast journald's watchdog"


@dataclasses.dataclass(frozen=True, slots=True)
class Observation:
    """Everything the decision depends on, gathered before deciding."""

    storage: str
    journal_dir_exists: bool
    flushed: bool
    runtime_bytes: int
    free: int
    keep_free: int
    file_size: int
    boot_flush: str
    failure_age: float | None
    waiting_noted: bool


@dataclasses.dataclass(frozen=True, slots=True)
class Policy:
    """The limits the operator chose."""

    max_runtime: int
    oversize: str
    backoff: float


@dataclasses.dataclass(frozen=True, slots=True)
class Decision:
    """An action and the free space it needs."""

    action: Action
    required_free: int = 0


def _is_memory_only(observation: Observation) -> bool:
    """Say whether journald is configured for disk but writing only to ``/run``.

    Returns
    -------
    bool
        True when a flush is the right remedy.
    """
    persistent = observation.storage == "persistent" or (
        observation.storage == "auto" and observation.journal_dir_exists
    )
    return (
        persistent
        and not observation.flushed
        and observation.runtime_bytes > 0
        # While the boot flush is pending, journald is meant to be in this
        # state, and that flush is the one to do it.
        and observation.boot_flush in SETTLED_BOOT_FLUSH_STATES
    )


def decide(observation: Observation, policy: Policy) -> Decision:
    """Choose an action.

    The room needed is the reserve, the runtime journal as it will be flushed
    and one new journal file. Resuming that high above the point where journald
    stopped (about one file) means a flush does not evict persistent logs and
    is not followed at once by another fall back.

    Parameters
    ----------
    observation : Observation
        The host's state.
    policy : Policy
        The operator's limits.

    Returns
    -------
    Decision
        The action, and the free space it needs.
    """
    if not _is_memory_only(observation):
        return Decision(Action.IDLE)
    if observation.failure_age is not None and observation.failure_age < policy.backoff:
        return Decision(Action.BACKOFF)
    shedding = policy.oversize == "shed"
    flushed_bytes = (
        min(observation.runtime_bytes, policy.max_runtime)
        if shedding
        else observation.runtime_bytes
    )
    required = observation.keep_free + flushed_bytes + observation.file_size
    if observation.free < required:
        waiting = Action.WAIT if observation.waiting_noted else Action.NOTE_WAIT
        return Decision(waiting, required)
    if observation.runtime_bytes > policy.max_runtime:
        return Decision(Action.SHED if shedding else Action.REFUSE, required)
    return Decision(Action.FLUSH, required)
