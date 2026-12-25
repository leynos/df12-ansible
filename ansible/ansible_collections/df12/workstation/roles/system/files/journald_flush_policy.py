"""Decide whether journald needs a flush, and how much room it takes.

This is the pure half of the journald flush recovery: sizes in journald's
grammar, the settings journald runs with, what a host looks like, and the
choice of action. It touches no file and runs no command, so every branch is
testable without a host. ``journald_flush_recovery`` gathers the observation
and acts on the decision.
"""

from __future__ import annotations

import dataclasses
import decimal
import enum
import re

KIB = 1024
MIB = 1024 * KIB
GIB = 1024 * MIB
# systemd's WHITESPACE. Python's str.strip() and \s take off more, and \d takes
# digits of every script, so none of them is used on journald's text.
WHITESPACE = " \t\n\r"
SIZE_TERM = re.compile(r"[ \t\n\r]*([0-9]+(?:\.[0-9]*)?)[ \t\n\r]*([BKMGTPE]?)")
# The line ends of systemd's configuration reader.
LINE_END = re.compile(r"[\n\r\0]")
UNITS = {
    "": 1,
    "B": 1,
    "K": KIB,
    "M": MIB,
    "G": GIB,
    "T": 1024 * GIB,
    "P": 1024**5,
    "E": 1024**6,
}
DEFAULT_MAX_FILE_SIZE = 128 * MIB
DEFAULT_KEEP_FREE_CAP = 4 * GIB
# journald caches the file system's free space for 30 seconds, and a flush
# vacuums archived persistent files down to the limit that cache implies. A
# flush inside that window of space being freed can use the old, small limit.
SETTLE_SECONDS = 31.0
SETTLED_BOOT_FLUSH_STATES = frozenset({"active", "failed"})


class SizeError(ValueError):
    """A size, or a setting that holds one, is not in journald's grammar."""


def parse_size(text: str) -> int:
    """Convert a journald size such as ``100G`` or ``1.5G`` to bytes.

    journald reads its sizes with systemd's ``parse_size``, which takes one or
    more terms, each a number (with an optional fraction) and an optional
    binary suffix, and adds them: ``1G 512M`` is one and a half gibibytes.
    Fractions are truncated to whole bytes.

    Parameters
    ----------
    text : str
        Terms of digits, an optional ``.`` with any digits after it, and an optional
        ``B``, ``K``, ``M``, ``G``, ``T``, ``P`` or ``E`` suffix. A bare number
        is bytes. Spaces, tabs, newlines and carriage returns may separate terms.

    Returns
    -------
    int
        The size in bytes.

    Raises
    ------
    SizeError
        If *text* is not in that grammar.
    """
    position = 0
    total = decimal.Decimal(0)
    terms = 0
    while position < len(text) and text[position:].strip(WHITESPACE):
        match = SIZE_TERM.match(text, position)
        if match is None:
            message = f"invalid size {text!r}"
            raise SizeError(message)
        total += decimal.Decimal(match.group(1)) * UNITS[match.group(2)]
        position = match.end()
        terms += 1
    if terms == 0:
        message = f"invalid size {text!r}"
        raise SizeError(message)
    return int(total)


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
    for raw in LINE_END.split(text):
        line = raw.strip(WHITESPACE)
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            in_journal = line == "[Journal]"
        elif in_journal and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip(WHITESPACE)] = value.strip(WHITESPACE)
    return values


def _directive_size(values: dict[str, str], name: str) -> int | None:
    """Read the size a directive sets, or None when it is unset or empty.

    Returns
    -------
    int | None
        The size in bytes, or None.

    Raises
    ------
    SizeError
        If the value is not a size; the message names the directive.
    """
    value = values.get(name) or ""
    if not value:
        return None
    try:
        return parse_size(value)
    except SizeError as error:
        message = f"{name}={value} is not a size journald accepts ({error})"
        raise SizeError(message) from error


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
    keep_free = _directive_size(values, "SystemKeepFree")
    file_size = _directive_size(values, "SystemMaxFileSize")
    return Settings(
        storage=(values.get("Storage") or "auto").lower(),
        keep_free=(
            min(filesystem_bytes * 15 // 100, DEFAULT_KEEP_FREE_CAP)
            if keep_free is None
            else keep_free
        ),
        file_size=DEFAULT_MAX_FILE_SIZE if file_size is None else file_size,
    )


class Action(enum.Enum):
    """What the script should do about what it observed."""

    IDLE = "nothing: journald is not in the memory-only state"
    BACKOFF = "nothing: an earlier attempt failed recently"
    WAIT = "wait for room, already noted"
    NOTE_WAIT = "wait for room, and say so once"
    START_SETTLE = "room has appeared: record when, and wait for journald's cache"
    SETTLING = "room is there, but not for longer than journald's cache yet"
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
    unsheddable_bytes: int = 0
    room_age: float | None = None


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


def _after_room(observation: Observation, *, shed: bool) -> Action:
    """Choose the action once there is room and nothing is refused.

    Returns
    -------
    Action
        Wait for journald's free-space cache to expire, or flush, or shed first.
    """
    if observation.room_age is None:
        return Action.START_SETTLE
    if observation.room_age < SETTLE_SECONDS:
        return Action.SETTLING
    return Action.SHED if shed else Action.FLUSH


def decide(observation: Observation, policy: Policy) -> Decision:
    """Choose an action.

    A flush, and a shed before it, wait until the room has been seen for longer
    than journald's 30-second free-space cache (``SETTLE_SECONDS``).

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
    sheds = shedding and observation.unsheddable_bytes <= policy.max_runtime
    oversize = observation.runtime_bytes > policy.max_runtime
    if oversize and not sheds:
        # Shedding deletes archived files only. If the files in use alone are
        # over the limit it cannot get under it, so it deletes nothing. A
        # refusal changes nothing, so it need not wait for journald's cache.
        return Decision(Action.REFUSE, required)
    return Decision(_after_room(observation, shed=oversize), required)
