"""Adapt the file lock to the Ansible module boundary.

:mod:`config_lock` owns the advisory lock itself. This module adds the two
things a configuration *module* needs on top of it: translating a lock failure
into the structured I/O error response ``fail_with_io_error`` produces, and
recording bounded lock telemetry through the module's log. Keeping the adapter
apart from :mod:`config_io` leaves that module focused on file and document
I/O.

Each locked transaction is one ``configuration-lock`` span identified by a
correlation id: a ``start`` event opens it, a ``wait-started`` event marks the
moment a contended acquisition begins blocking, a ``span`` event records the
bounded outcome with its durations, and a ``finish`` event closes the span with
a one-unit increment of the matching ``lock_<outcome>`` counter. Outcomes are
limited to the closed set in :data:`LOCK_OUTCOMES`, and the path and raw error
text stay in the structured ``file_lock_failed`` log, so every span field
remains bounded. :class:`LockTelemetry` owns that event schema;
:func:`module_file_lock` owns entering the lock and translating its failures.
Its clock, correlation-id source and observer arrive in a :class:`LockRuntime`,
so a test can replace each one; ADR 005 records the contract and its limits.
"""

from __future__ import annotations

import time
import typing as typ
import uuid
from contextlib import contextmanager
from pathlib import Path

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from .config_types import ConfigModule

from .config_io import fail_with_io_error, log_operation
from .config_lock import FileLockError, LockReport, file_lock
from .config_paths import expand_path

LOCK_SPAN = "configuration-lock"

# The closed set of finish outcomes. Counters and the span record use the same
# labels, so a dashboard never has to interpret free-form text.
LOCK_OUTCOMES = (
    "acquired",
    "contended",
    "unlocked",
    "open-failed",
    "acquire-failed",
    "release-failed",
    "aborted",
)


def _new_correlation_id() -> str:
    """Return a fresh hex UUID4 for one lock transaction.

    Returns
    -------
    str
        A 32-character hexadecimal identifier unique to this transaction.
    """
    return uuid.uuid4().hex


def parent_missing_for_absent(
    path: str, *, state: str, has_global_options: bool = False
) -> bool:
    """Report whether an absent-state transaction has no parent to write into.

    An absent-state transaction whose parent directory is missing cannot have a
    configuration file to change, so it must report no change without reading
    or writing. Deciding that before the lock is taken closes the window in
    which a cooperative writer could create the parent between the check and
    the read, leaving this transaction to write without the lock.

    The check reads the filesystem, so it is named for that read. It stats the
    parent rather than calling ``Path.exists()``, which reports a symbolic-link
    loop as missing: only ``FileNotFoundError`` and ``NotADirectoryError`` prove
    absence. Any other ``OSError`` propagates and is described here rather than
    in ``Raises``; module callers use :func:`absent_state_skips_transaction`.

    Parameters
    ----------
    path : str
        Configuration-file path the transaction would manage.
    state : str
        Requested state; only ``"absent"`` can skip the transaction.
    has_global_options : bool, default=False
        Whether the transaction also writes explicit global options, which
        makes it a write even in the absent state.

    Returns
    -------
    bool
        ``True`` when the transaction must report no change without locking.
    """
    if state != "absent" or has_global_options:
        return False
    parent = Path(expand_path(path)).parent
    try:
        parent.stat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    return False


def absent_state_skips_transaction(
    module: ConfigModule,
    path: str,
    *,
    state: str,
    has_global_options: bool = False,
) -> bool:
    """Report whether an absent-state transaction has nothing to change.

    This is the module-boundary form of :func:`parent_missing_for_absent`. A
    parent whose existence cannot be decided fails the module through
    ``fail_with_io_error`` instead of being reported as present or absent by
    guesswork, so the operator sees the path and the underlying error.

    Parameters
    ----------
    module : ConfigModule
        Module boundary that receives the failure.
    path : str
        Configuration-file path the transaction would manage.
    state : str
        Requested state; only ``"absent"`` can skip the transaction.
    has_global_options : bool, default=False
        Whether the transaction also writes explicit global options, which
        makes it a write even in the absent state.

    Returns
    -------
    bool
        ``True`` when the transaction must report no change without locking.

    Raises
    ------
    OSError
        If the parent's existence cannot be decided. The module has already
        reported the failure by the time it propagates.

    Notes
    -----
    ``fail_with_io_error`` ends the module through ``fail_json``, which raises
    ``SystemExit``. The ``raise`` here only matters for a caller whose module
    double returns from ``fail_json``; it keeps the undecidable case an error
    instead of letting it fall through as "nothing to change".

    Examples
    --------
    Skip the locked transaction when an absent entry has no parent::

        if absent_state_skips_transaction(module, path, state=state):
            module.exit_json(changed=False)
    """
    try:
        return parent_missing_for_absent(
            path, state=state, has_global_options=has_global_options
        )
    except OSError as exc:
        fail_with_io_error(module, "absent_state", path, exc)
        raise


def _report_timings(report: LockReport | None) -> dict[str, int]:
    """Return the timing fields a lock report can contribute to an event.

    Returns
    -------
    dict[str, int]
        ``wait_ms`` and ``total_ms``; empty before the lock opened.
    """
    if report is None:
        return {}
    return {"wait_ms": report.wait_ms, "total_ms": report.total_ms}


def _counter_fields(outcome: str) -> dict[str, dict[str, int]]:
    """Return the bounded counter increment recorded for one lock outcome.

    Returns
    -------
    dict[str, dict[str, int]]
        A one-unit increment for the fixed counter label. An unrecognised
        outcome counts as ``aborted``, keeping the label set closed.
    """
    label = outcome if outcome in LOCK_OUTCOMES else "aborted"
    return {"counters": {f"lock_{label.replace('-', '_')}": 1}}


def _span_fields(
    report: LockReport | None, *, outcome: str, correlation_id: str
) -> dict[str, object]:
    """Return the bounded identity and timings of a lock's storage span.

    Returns
    -------
    dict[str, object]
        The span label, correlation id, outcome and ``duration_ms``, plus
        ``wait_ms`` and ``total_ms`` when a report exists; a transaction that
        failed before the lock opened reports ``duration_ms`` as ``0``.
    """
    timings = _report_timings(report)
    return {
        "span": LOCK_SPAN,
        "correlation_id": correlation_id,
        "outcome": outcome,
        "duration_ms": timings.get("total_ms", 0),
        **timings,
    }


class LockObserver(typ.Protocol):
    """Receive the bounded events of one locked transaction."""

    def started(self) -> None:
        """Record that the transaction opened its span."""

    def wait_started(self) -> None:
        """Record that a contended acquisition has started blocking."""

    def closed(self, report: LockReport | None, *, outcome: str) -> None:
        """Record the span and finish events that close the transaction."""


class LockTelemetry:
    """Record one transaction's events through the module's structured log.

    The sink is the module log: a module is a short-lived process without a
    metrics endpoint, so a downstream aggregator derives the counters and the
    latency from these bounded events rather than the collection owning an
    exporter.
    """

    def __init__(self, module: ConfigModule, correlation_id: str) -> None:
        """Bind the sink and the id that ties the transaction's events together."""
        self._module = module
        self._correlation_id = correlation_id
        self._span = {"span": LOCK_SPAN, "correlation_id": correlation_id}

    def started(self) -> None:
        """Record the bounded start event that opens the span."""
        log_operation(
            self._module,
            "file_lock",
            phase="start",
            check_mode=self._module.check_mode,
            **self._span,
        )

    def wait_started(self) -> None:
        """Record that a contended acquisition has started blocking."""
        log_operation(self._module, "file_lock", phase="wait-started", **self._span)

    def closed(self, report: LockReport | None, *, outcome: str) -> None:
        """Record the span and finish events that close the transaction."""
        log_operation(
            self._module,
            "file_lock",
            phase="span",
            **_span_fields(
                report, outcome=outcome, correlation_id=self._correlation_id
            ),
        )
        log_operation(
            self._module,
            "file_lock",
            phase="finish",
            check_mode=self._module.check_mode,
            outcome=outcome,
            span=LOCK_SPAN,
            correlation_id=self._correlation_id,
            **_report_timings(report),
            **_counter_fields(outcome),
        )


class LockRuntime(typ.NamedTuple):
    """Injection points for one locked transaction."""

    monotonic: cabc.Callable[[], float] = time.monotonic
    new_id: cabc.Callable[[], str] = _new_correlation_id
    observer_factory: cabc.Callable[[ConfigModule, str], LockObserver] = LockTelemetry


_DEFAULT_LOCK_RUNTIME = LockRuntime()


def _failure_outcome(exc: BaseException, report: LockReport | None) -> str:
    """Return the bounded finish outcome for a transaction that raised.

    Returns
    -------
    str
        The failing lock stage, the completed outcome for a module exit, or
        ``aborted`` for an interrupted transaction.
    """
    match exc:
        case FileLockError():
            return f"{exc.stage}-failed"
        case SystemExit() if report is not None:
            # ``exit_json`` and ``fail_json`` end the run by raising
            # ``SystemExit``; that is a completed transaction, not an aborted
            # one.
            return report.outcome
        case _:
            return "aborted"


def _should_report_as_lock_failure(exc: Exception, report: LockReport | None) -> bool:
    """Return whether the module boundary must report a lock failure.

    ``module_file_lock`` assigns the report before it runs the protected
    transaction, so a missing report proves the failure came from entering the
    lock. That covers both a :class:`FileLockError` and a fault in the injected
    clock, and either one must leave through the module failure boundary.

    Returns
    -------
    bool
        ``True`` when the module boundary must report the failure.
    """
    return report is None or isinstance(exc, FileLockError)


@contextmanager
def module_file_lock(
    module: ConfigModule,
    path: str,
    *,
    runtime: LockRuntime = _DEFAULT_LOCK_RUNTIME,
) -> cabc.Iterator[LockReport]:
    """Hold a file lock and report failures through the Ansible module boundary.

    Parameters
    ----------
    module : ConfigModule
        Module boundary providing check mode, logging, and structured failure
        reporting.
    path : str
        Configuration-file path protected by the sibling advisory lock.
    runtime : LockRuntime, default=LockRuntime()
        The clock used for the reported durations, the source of the
        transaction's correlation id, and the observer that records the
        transaction's events. Production callers keep the defaults; tests
        replace any of them.

    Yields
    ------
    LockReport
        How the transaction used its sibling lock. ``total_ms`` is filled in
        when the transaction ends, so read it after the ``with`` block.

    Notes
    -----
    Each transaction is one ``configuration-lock`` span; the module docstring
    describes the events that make it up. A failure before a report exists,
    such as ``open-failed`` or ``acquire-failed``, has no durations and reports
    ``duration_ms`` as ``0``: acquisition can fail after the lock file is
    opened but before the report is created.

    A transaction body that ends the run through ``exit_json`` or
    ``fail_json`` raises ``SystemExit``; the closing events are logged before
    it propagates. That exception is documented here rather than in a
    ``Raises`` section because ruff's ``DOC502`` only recognises exceptions
    raised directly in the function body.

    Examples
    --------
    Report lock failures through the module's normal I/O error response::

        with module_file_lock(module, "~/.codex/config.toml"):
            update_configuration(module)
    """
    observer = runtime.observer_factory(module, runtime.new_id())
    observer.started()
    report: LockReport | None = None
    outcome = "aborted"
    try:
        with file_lock(
            path,
            check_mode=module.check_mode,
            monotonic=runtime.monotonic,
            on_wait=observer.wait_started,
        ) as active_report:
            report = active_report
            yield active_report
        outcome = active_report.outcome
    except BaseException as exc:
        # An acquisition failure has no report yet; a release failure does, so
        # its durations still reach the span and finish events.
        outcome = _failure_outcome(exc, report)
        if isinstance(exc, Exception) and _should_report_as_lock_failure(exc, report):
            fail_with_io_error(module, "file_lock", path, exc)
        raise
    finally:
        observer.closed(report, outcome=outcome)
