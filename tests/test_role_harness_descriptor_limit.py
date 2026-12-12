"""Tests for the descriptor limit the role harness gives ansible-runner."""

from __future__ import annotations

import collections.abc as cabc
import pathlib
import resource

import pytest
from role_harness import RoleHarness, RoleHarnessConfig
from role_harness.conftest import EXAMPLE_MARKER_ROLE
from role_harness.runner_doubles import DegenerateRunner
from role_harness.runner_support import (
    RUNNER_DESCRIPTOR_SOFT_LIMIT,
    bounded_descriptor_limit,
)


@pytest.fixture
def restored_descriptor_limit() -> cabc.Iterator[tuple[int, int]]:
    """Restore the process descriptor limit after a test changes it."""
    original = resource.getrlimit(resource.RLIMIT_NOFILE)
    yield original
    resource.setrlimit(resource.RLIMIT_NOFILE, original)


def _soft_limit() -> int:
    """Return the current soft descriptor limit."""
    return resource.getrlimit(resource.RLIMIT_NOFILE)[0]


def test_a_high_soft_limit_is_lowered_then_restored(
    restored_descriptor_limit: tuple[int, int],
) -> None:
    """The limit drops inside the context and returns to its old value."""
    _, hard = restored_descriptor_limit
    raised = RUNNER_DESCRIPTOR_SOFT_LIMIT * 4
    if hard != resource.RLIM_INFINITY and hard < raised:
        pytest.skip("the hard descriptor limit is too low to raise the soft limit")
    resource.setrlimit(resource.RLIMIT_NOFILE, (raised, hard))

    with bounded_descriptor_limit():
        assert _soft_limit() == RUNNER_DESCRIPTOR_SOFT_LIMIT, (
            "the runner must start with the bounded soft limit"
        )

    assert _soft_limit() == raised, "the original soft limit must be restored"


def test_a_low_soft_limit_is_left_alone(
    restored_descriptor_limit: tuple[int, int],
) -> None:
    """A limit already below the bound is never raised."""
    _, hard = restored_descriptor_limit
    # Stay inside a finite hard limit: a soft limit above it is rejected.
    low = 256 if hard == resource.RLIM_INFINITY else min(256, hard)
    if low < 1:
        pytest.skip("the hard descriptor limit leaves no positive probe value")
    resource.setrlimit(resource.RLIMIT_NOFILE, (low, hard))

    with bounded_descriptor_limit():
        assert _soft_limit() == low, "a low limit must not be raised"

    assert _soft_limit() == low, "a low limit must survive the context"


def _fail() -> None:
    """Raise the error the context must survive."""
    message = "boom"
    raise RuntimeError(message)


def test_the_limit_is_restored_when_the_body_raises(
    restored_descriptor_limit: tuple[int, int],
) -> None:
    """An exception inside the context still restores the old limit."""
    _, hard = restored_descriptor_limit
    raised = RUNNER_DESCRIPTOR_SOFT_LIMIT * 2
    if hard != resource.RLIM_INFINITY and hard < raised:
        pytest.skip("the hard descriptor limit is too low to raise the soft limit")
    resource.setrlimit(resource.RLIMIT_NOFILE, (raised, hard))

    with pytest.raises(RuntimeError, match="boom"), bounded_descriptor_limit():
        _fail()

    assert _soft_limit() == raised, "the original soft limit must be restored"


def _set_soft(restored: tuple[int, int], soft: int) -> None:
    """Set the soft limit, skipping when the hard limit forbids it."""
    _, hard = restored
    unlimited = resource.RLIM_INFINITY
    if soft == unlimited and hard != unlimited:
        pytest.skip("an unlimited soft limit needs an unlimited hard limit")
    both_finite = unlimited not in {soft, hard}
    if both_finite and soft > hard:
        pytest.skip("the hard descriptor limit is too low for this partition")
    resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


@pytest.mark.parametrize(
    ("soft", "expected_inside"),
    [
        (RUNNER_DESCRIPTOR_SOFT_LIMIT // 2, RUNNER_DESCRIPTOR_SOFT_LIMIT // 2),
        (RUNNER_DESCRIPTOR_SOFT_LIMIT, RUNNER_DESCRIPTOR_SOFT_LIMIT),
        (RUNNER_DESCRIPTOR_SOFT_LIMIT * 2, RUNNER_DESCRIPTOR_SOFT_LIMIT),
        (resource.RLIM_INFINITY, RUNNER_DESCRIPTOR_SOFT_LIMIT),
    ],
    ids=["below", "equal", "above", "unlimited"],
)
def test_every_soft_limit_partition_is_bounded_and_restored(
    restored_descriptor_limit: tuple[int, int], soft: int, expected_inside: int
) -> None:
    """Below and equal limits stay; above and unlimited drop; all are restored."""
    _set_soft(restored_descriptor_limit, soft)

    with bounded_descriptor_limit():
        assert _soft_limit() == expected_inside, "the bounded limit must apply"

    assert _soft_limit() == soft, "the original soft limit must be restored"


class _Recorder:
    """A runner double that records the soft limit it ran under."""

    def __init__(self, *, error: OSError | None = None) -> None:
        """Remember the error to raise, if any."""
        self.observed: list[int] = []
        self._error = error

    def __call__(self, **_: object) -> DegenerateRunner:
        """Record the limit in force, then return or raise as configured."""
        self.observed.append(_soft_limit())
        if self._error is not None:
            raise self._error
        return DegenerateRunner()


@pytest.mark.parametrize(
    "error", [None, OSError("runner failed")], ids=["returns", "oserror"]
)
def test_converge_runs_the_runner_under_the_bounded_limit(
    restored_descriptor_limit: tuple[int, int],
    tmp_path: pathlib.Path,
    error: OSError | None,
) -> None:
    """`RoleHarness.converge` bounds the limit for the call and restores it after."""
    raised = RUNNER_DESCRIPTOR_SOFT_LIMIT * 2
    _set_soft(restored_descriptor_limit, raised)
    recorder = _Recorder(error=error)
    harness = RoleHarness(
        tmp_path,
        EXAMPLE_MARKER_ROLE,
        config=RoleHarnessConfig(runner_run=recorder),
    )

    if error is None:
        harness.converge({"example_marker_path": str(tmp_path / "marker")})
    else:
        with pytest.raises(OSError, match="runner failed"):
            harness.converge({"example_marker_path": str(tmp_path / "marker")})

    assert recorder.observed == [RUNNER_DESCRIPTOR_SOFT_LIMIT], (
        "the runner must see the bounded limit"
    )
    assert _soft_limit() == raised, "the limit must be restored after the call"


def test_a_failed_limit_change_surfaces_before_the_runner_is_called(
    restored_descriptor_limit: tuple[int, int],
    tmp_path: pathlib.Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An OSError from `setrlimit` propagates, is logged as such, and the runner never runs."""
    _set_soft(restored_descriptor_limit, RUNNER_DESCRIPTOR_SOFT_LIMIT * 2)

    def refuse(*_: object) -> None:
        """Fail the way a locked-down environment would."""
        message = "setrlimit refused"
        raise OSError(message)

    recorder = _Recorder()
    harness = RoleHarness(
        tmp_path,
        EXAMPLE_MARKER_ROLE,
        config=RoleHarnessConfig(runner_run=recorder),
    )

    # The patch ends before the fixture restores the real limit.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(resource, "setrlimit", refuse)
        with pytest.raises(OSError, match="setrlimit refused"):
            harness.converge({"example_marker_path": str(tmp_path / "marker")})

    assert not recorder.observed, "the runner must not start without the bound"
    messages = [record.getMessage() for record in caplog.records]
    assert "ansible-runner could not be prepared" in messages, (
        "a limit failure must not be reported as a runner failure"
    )
    assert "ansible-runner invocation failed" not in messages, (
        "the runner never ran, so it cannot have failed"
    )
