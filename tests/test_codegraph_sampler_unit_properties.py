"""``systemctl show`` parsing for the sampler: unavailable is never zero.

Run with::

    make test
"""

from __future__ import annotations

import subprocess

import pytest
from codegraph_telemetry_support import telemetry_module

unit_properties = telemetry_module("codegraph_sampler", "unit_properties")


def _runner(status: int, stdout: str) -> object:
    """Build a runner returning one scripted result.

    Returns
    -------
    object
        The runner.
    """
    return lambda argv: subprocess.CompletedProcess(argv, status, stdout, "")


def test_lifecycle_properties_are_parsed() -> None:
    """A normal active unit reads as its state, restarts and start time."""
    show = "ActiveState=active\nNRestarts=3\nActiveEnterTimestampMonotonic=2500000\n"

    result = unit_properties.read_lifecycle("u.service", _runner(0, show))

    assert result == unit_properties.Lifecycle("active", 3, 2.5), (
        "expected result == unit_properties.Lifecycle('active', 3, 2.5)"
    )


def test_the_control_group_is_read_when_systemd_reports_one() -> None:
    """The cgroup path feeds the memory reading; an empty value is absent."""
    named = "ActiveState=active\nControlGroup=/system.slice/u.service\n"
    empty = "ActiveState=inactive\nControlGroup=\n"

    assert (
        unit_properties.read_lifecycle("u.service", _runner(0, named)).control_group
        == "/system.slice/u.service"
    ), "the reported control group is kept"
    assert (
        unit_properties.read_lifecycle("u.service", _runner(0, empty)).control_group
        is None
    ), "an empty control group is unavailable"


@pytest.mark.parametrize(
    ("show", "expected"),
    [
        (
            "ActiveState=failed\nNRestarts=[not set]\nActiveEnterTimestampMonotonic=0\n",
            ("failed", None, None, None),
        ),
        (
            "ActiveState=surprising\nNRestarts=-1\nActiveEnterTimestampMonotonic=x\n",
            (None, None, None, None),
        ),
        ("", (None, None, None, None)),
    ],
    ids=["never-active", "unrecognized", "empty"],
)
def test_an_unusable_property_is_unavailable_not_zero(
    show: str, expected: tuple[object, ...]
) -> None:
    """Zero is a measurement; the unit's never-active zero is not one."""
    result = unit_properties.read_lifecycle("u.service", _runner(0, show))
    assert tuple(result) == expected, "expected tuple(result) == expected"


@pytest.mark.parametrize(
    "error", [FileNotFoundError, subprocess.TimeoutExpired("x", 1)]
)
def test_a_missing_or_stuck_systemctl_is_unavailable(error: BaseException) -> None:
    """The sampler reports the section unavailable instead of failing."""

    def runner(_argv: list[str]) -> object:
        """Raise the scripted error."""
        raise error if isinstance(error, BaseException) else error()

    assert unit_properties.read_lifecycle("u.service", runner) is None, (
        "expected unit_properties.read_lifecycle('u.service', runner) is None"
    )


def test_a_failing_systemctl_is_unavailable() -> None:
    """A non-zero ``systemctl show`` yields no properties at all."""
    assert unit_properties.read_lifecycle("u.service", _runner(1, "x=1")) is None, (
        "expected unit_properties.read_lifecycle('u.service', _runner(1, 'x=1')) is None"
    )
