"""Turn the engine's journal records into monotonic lifecycle counters.

Two kinds of entry feed the counters. systemd's own job records for the engine
unit (identified by ``MESSAGE_ID`` and trusted only from PID 1) say that the
unit started, stopped, failed or was scheduled for an automatic restart.
CodeGraph telemetry records say why: the liveness check announces the restart
it is about to issue, and provisioning announces its own. The cause is
attributed to the next start within :data:`CAUSE_WINDOW_SECONDS`; a start with
no recent cause counts as ``other``, which includes host boot and operator
action.

Everything here is a pure function of the entries and the persisted state, so
the attribution is tested without systemd.
"""

from __future__ import annotations

import enum
import typing as typ

from codegraph_telemetry import decode, schema

from . import launcher_records
from .state import Pending

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .state import State

CAUSE_WINDOW_SECONDS = 120.0


class MessageId(enum.StrEnum):
    """systemd's catalogue message IDs for job records (``sd-messages.h``)."""

    STARTED = "39f53479d3a045ac8e11786248231fbf"
    STOPPED = "9d1aaa27d60140bd96365438aad20286"
    RESTART_SCHEDULED = "5eb03494b6584870a536b337290809b3"
    FAILURE_RESULT = "d9b373ed55a64feb8242e02dbe79a49c"


SYSTEMD_MESSAGE_IDS = frozenset(message.value for message in MessageId)

TRANSITIONS = ("started", "stopped", "failed", "restart_scheduled")
RESTART_REASONS = ("liveness_check", "automatic", "provisioning", "other")
FAILURE_RESULTS = (
    "exit_code",
    "signal",
    "core_dump",
    "timeout",
    "watchdog",
    "oom_kill",
    "resources",
    "start_limit_hit",
    "protocol",
    "other",
)
_FAILURE_TOKENS = {name.replace("_", "-"): name for name in FAILURE_RESULTS}
PROBE_OUTCOMES = tuple(sorted(schema.FIELDS["OUTCOME"].tokens))
PROBE_FAILURES = tuple(sorted(schema.FIELDS["PROBE_FAILURE"].tokens))
PROBE_SKIPS = tuple(sorted(schema.FIELDS["SKIP_REASON"].tokens))

REJECTED_INVALID = "invalid"
REJECTED_UNTRUSTED = "untrusted"
REJECTIONS = (REJECTED_INVALID, REJECTED_UNTRUSTED)


class Trust(typ.NamedTuple):
    """Who may speak, as journald (not the record's own fields) attests."""

    engine_unit: str
    liveness_unit: str
    owner_uid: str | None = None


def _timestamp(entry: cabc.Mapping[str, object]) -> float | None:
    """Return the entry's journal time in seconds.

    Returns
    -------
    float | None
        ``__REALTIME_TIMESTAMP`` as seconds, or ``None`` if absent or malformed.
    """
    text = entry.get("__REALTIME_TIMESTAMP")
    is_digits = isinstance(text, str) and text.isascii() and text.isdigit()
    return int(text) / 1_000_000 if is_digits else None


def _consume_cause(state: State, at: float) -> str:
    """Take the pending cause if it is fresh, else report ``other``.

    Returns
    -------
    str
        The reason the start that happened at ``at`` is attributed to.
    """
    pending, state.pending = state.pending, None
    if pending is not None and 0 <= at - pending.at <= CAUSE_WINDOW_SECONDS:
        return pending.reason
    return "other"


def _apply_systemd(state: State, entry: cabc.Mapping[str, object], at: float) -> None:
    """Count one systemd job record for the engine unit."""
    match entry["MESSAGE_ID"]:
        case MessageId.STARTED:
            state.increment("transitions", "started")
            state.increment("starts")
            state.increment("restarts", _consume_cause(state, at))
        case MessageId.STOPPED:
            state.increment("transitions", "stopped")
        case MessageId.RESTART_SCHEDULED:
            state.increment("transitions", "restart_scheduled")
            state.pending = Pending("automatic", at)
        case _:  # MessageId.FAILURE_RESULT, the only other ID admitted
            result = entry.get("UNIT_RESULT")
            state.increment("transitions", "failed")
            token = (
                _FAILURE_TOKENS.get(result, "other")
                if isinstance(result, str)
                else "other"
            )
            state.increment("failures", token)


def _is_trusted(
    record: decode.Record, entry: cabc.Mapping[str, object], trust: Trust
) -> bool:
    """Decide whether journald attests the record's claimed source.

    ``liveness`` records must come from the liveness unit, ``provisioning``
    records from root and ``launcher`` records from the owner's UID; each
    attribution uses fields only journald can set. A launcher record is still
    self-reported: the owner's own session may emit anything the schema allows.

    Returns
    -------
    bool
        Whether the sender is who the record says it is.
    """
    if record.source == "launcher":
        return trust.owner_uid is not None and entry.get("_UID") == trust.owner_uid
    if entry.get("_UID") != "0":
        return False
    if record.source == "liveness":
        return entry.get("_SYSTEMD_UNIT") == trust.liveness_unit
    return record.source == "provisioning"


def _apply_probe(
    state: State, fields: cabc.Mapping[str, str | int | float], at: float
) -> bool:
    """Count one liveness ``engine_probe`` record.

    Returns
    -------
    bool
        ``False`` when the record has no recognised outcome and so counted
        nothing.
    """
    outcome = str(fields.get("outcome", ""))
    if outcome not in PROBE_OUTCOMES:
        return False
    state.increment("probe_runs", outcome)
    state.stamps["last_probe_run"] = at
    if outcome == "healthy":
        state.stamps["last_healthy"] = at
    if "probe_failure" in fields:
        state.increment("probe_failures", str(fields["probe_failure"]))
    if "skip_reason" in fields:
        state.increment("probe_skips", str(fields["skip_reason"]))
    return True


def _apply_record(state: State, record: decode.Record, at: float) -> bool:
    """Apply one trusted telemetry record.

    Returns
    -------
    bool
        ``False`` when the record carried nothing the sampler could use.
    """
    match record.event:
        case "engine_probe":
            return _apply_probe(state, record.fields, at)
        case "engine_restart":
            reason = record.fields.get("restart_reason")
            if isinstance(reason, str):
                state.pending = Pending(reason, at)
                return True
        case "launcher_run":
            return launcher_records.apply_run(state, record.fields)
        case "launcher_disconnect":
            state.increment("disconnects")
            return True
        case "storage_phase":
            return launcher_records.apply_storage_phase(state, record.fields)
    return False


def apply_entry(
    state: State, entry: cabc.Mapping[str, object], trust: Trust
) -> str | None:
    """Apply one journal entry to ``state``.

    Parameters
    ----------
    state : State
        The persisted counters, updated in place.
    entry : mapping[str, object]
        One ``journalctl --output=json`` entry.
    trust : Trust
        The units whose records are believed.

    Returns
    -------
    str | None
        ``None`` when the entry changed the counters, else the reason it was rejected:
        :data:`REJECTED_INVALID` or :data:`REJECTED_UNTRUSTED`.
    """
    at = _timestamp(entry)
    if at is None:
        return REJECTED_INVALID
    message_id = entry.get("MESSAGE_ID")
    # A repeated field arrives as a list, which is unhashable: refuse it here
    # rather than let a forged record abort every later run.
    if isinstance(message_id, str) and message_id in SYSTEMD_MESSAGE_IDS:
        if entry.get("_PID") != "1" or entry.get("UNIT") != trust.engine_unit:
            return REJECTED_UNTRUSTED
        _apply_systemd(state, entry, at)
        return None
    record = decode.decode_entry(entry)
    if record is None:
        return REJECTED_INVALID
    if not _is_trusted(record, entry, trust):
        return REJECTED_UNTRUSTED
    return None if _apply_record(state, record, at) else REJECTED_INVALID
