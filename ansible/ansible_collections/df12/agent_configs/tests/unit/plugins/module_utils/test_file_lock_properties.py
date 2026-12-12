"""Hypothesis properties for the advisory configuration lock.

The example-based tests pin specific messages and descriptor transitions.
These properties cover the invariants that must hold for every path, worker
count, and transaction outcome: cooperative transactions never overlap, check
mode and absent-state transactions never create lock state, and a body error
always propagates unchanged.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import threading
import time
import unittest.mock as mock  # ruff: ignore[manual-from-import] - module alias required by .rules/python-typing.md.
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as common,
)
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    config_lock,
)
from ansible_collections.df12.agent_configs.tests.unit.plugins.module_utils.test_support import (
    RecordingModule,
)
from hypothesis import given, settings
from hypothesis import strategies as st

# A conservative filename space: the lock path is derived from the name, so
# the property exercises separators, extensions, and lengths without leaving
# the temporary directory.
_CONFIG_NAMES = st.from_regex(r"[a-z][a-z0-9_]{0,8}\.(json|toml)", fullmatch=True)


@given(
    workers=st.integers(min_value=2, max_value=4),
    delay=st.floats(min_value=0, max_value=0.01),
)
@settings(max_examples=10, deadline=None)
def test_file_lock_serializes_cooperative_transactions(
    workers: int, delay: float
) -> None:
    """No two cooperative transactions may hold the same lock at once."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.json"
        guard = threading.Lock()
        active = 0
        max_active = 0

        def transaction() -> None:
            """Enter the lock, record overlap, and hold it briefly."""
            nonlocal active, max_active
            with common.file_lock(str(path)):
                with guard:
                    active += 1
                    max_active = max(max_active, active)
                time.sleep(delay)
                with guard:
                    active -= 1

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(transaction) for _ in range(workers)]
            for future in futures:
                future.result(timeout=10)

        assert max_active == 1, (
            f"{workers} cooperative transactions overlapped {max_active} deep"
        )


@given(name=_CONFIG_NAMES)
@settings(max_examples=20, deadline=None)
def test_check_mode_never_creates_lock_state(name: str) -> None:
    """Check mode leaves a missing parent and sibling lock absent."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "nested" / name

        with common.file_lock(str(path), check_mode=True) as report:
            assert report.outcome == "unlocked", (
                "check mode without a lock file should run unlocked"
            )

        assert not path.parent.exists(), "check mode must not create the parent"
        assert not path.with_name(f"{name}.lock").exists(), (
            "check mode must not create a sibling lock"
        )


@given(
    name=_CONFIG_NAMES,
    state=st.sampled_from(["present", "absent"]),
    has_global_options=st.booleans(),
    parent_exists=st.booleans(),
)
@settings(max_examples=20, deadline=None)
def test_absent_state_skips_only_a_missing_parent(
    name: str, state: str, has_global_options: bool, parent_exists: bool
) -> None:
    """Only an absent-state write with no parent may skip the transaction."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "nested" / name
        if parent_exists:
            path.parent.mkdir()

        skipped = common.parent_missing_for_absent(
            str(path), state=state, has_global_options=has_global_options
        )

        expected = state == "absent" and not has_global_options and not parent_exists
        assert skipped is expected, (
            f"skip decision for state={state}, global={has_global_options}, "
            f"parent={parent_exists} should be {expected}"
        )


@given(error_type=st.sampled_from([RuntimeError, ValueError, KeyError]))
@settings(max_examples=5, deadline=None)
def test_body_errors_propagate_unchanged(error_type: type[Exception]) -> None:
    """A transaction error is never replaced by lock cleanup."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.json"
        body_error = error_type("transaction failed")

        with pytest.raises(error_type) as raised:
            with common.file_lock(str(path)):
                raise body_error

        assert raised.value is body_error, (
            "the transaction error should propagate unchanged"
        )


@given(
    error_type=st.sampled_from([RuntimeError, ValueError, KeyError]),
    cleanup_failure=st.sampled_from(["unlock", "close"]),
    check_mode=st.booleans(),
)
@settings(max_examples=12, deadline=None)
def test_body_error_stays_primary_when_cleanup_fails(
    error_type: type[Exception],
    cleanup_failure: str,
    check_mode: bool,
) -> None:
    """A cleanup failure during abort never replaces the transaction error."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.json"
        # Pre-create the sibling lock so check mode holds it too; otherwise
        # check mode takes the unlocked path and never exercises cleanup.
        path.with_name(f"{path.name}.lock").write_text("")
        body_error = error_type("transaction failed")
        cleanup_ran = False

        def failing_release(fd: int) -> None:
            """Close the descriptor, then fail the requested cleanup step."""
            nonlocal cleanup_ran
            cleanup_ran = True
            if cleanup_failure == "unlock":
                # Closing releases the lock, so no descriptor leaks even
                # though the failing step simulates an unlock error.
                os.close(fd)
                unlock_error = "unlock failed"
                raise OSError(unlock_error)
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
            close_error = "close failed"
            raise OSError(close_error)

        with mock.patch.object(
            config_lock, "_release_lock_descriptor", failing_release
        ):
            with pytest.raises(error_type) as raised:
                with common.file_lock(str(path), check_mode=check_mode):
                    raise body_error

        assert cleanup_ran, "the property must exercise a failing cleanup step"
        assert raised.value is body_error, (
            "the transaction error should stay primary when cleanup also fails"
        )


@given(
    name=_CONFIG_NAMES,
    check_mode=st.booleans(),
    precreate_lock=st.booleans(),
)
@settings(max_examples=12, deadline=None)
def test_module_wrapper_reports_a_bounded_finish_event(
    name: str, check_mode: bool, precreate_lock: bool
) -> None:
    """Every module lock transaction logs a correlated start, span and finish."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / name
        lock_path = path.with_name(f"{name}.lock")
        if precreate_lock:
            lock_path.write_text("")
        module = RecordingModule(check_mode=check_mode)

        with common.module_file_lock(module, str(path)):
            pass

        events = [json.loads(line) for line in module.logs]
        assert [event["phase"] for event in events] == ["start", "span", "finish"], (
            "a transaction should log one start, one span and one finish event"
        )
        finish = events[-1]
        held = precreate_lock or not check_mode
        expected = "acquired" if held else "unlocked"
        assert {event["correlation_id"] for event in events} == {
            events[0]["correlation_id"]
        }, "every event should share the transaction's correlation id"
        assert events[1]["outcome"] == expected, "the span should name the outcome"
        assert finish["counters"] == {f"lock_{expected}": 1}, (
            "the finish event should increment the outcome's bounded counter"
        )
        assert finish["outcome"] == expected, (
            f"check_mode={check_mode} with precreate_lock={precreate_lock} should "
            f"report {expected!r}: {finish!r}"
        )
        assert lock_path.exists() is held, (
            "a transaction that acquires the lock must leave its lock file "
            "present; check mode without one must leave it absent"
        )
        assert finish["check_mode"] is check_mode, (
            "the finish event should report the module's check mode"
        )
        assert isinstance(finish["wait_ms"], int), (
            "the finish event should time the wait"
        )
        assert isinstance(finish["total_ms"], int), (
            "the finish event should time the lock"
        )
