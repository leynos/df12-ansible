"""Read systemd unit properties for the sampler.

``systemctl show`` is the only reader. A unit systemd cannot describe, a
property it omits or a value that is not a number is reported as unavailable,
never as zero, so a gauge built from it is absent rather than false.
"""

from __future__ import annotations

import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed local tools and argv vectors only.
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

USEC_PER_SECOND = 1_000_000
# Longest digit string that still fits a signed 64-bit integer.
MAX_DIGITS = 18
# systemd reports a property it does not have, or that is unlimited, in these ways.
UNSET_NUMBER = "[not set]"
ACTIVE_STATES = frozenset({
    "active",
    "inactive",
    "failed",
    "activating",
    "deactivating",
    "reloading",
    "maintenance",
    "refreshing",
})


class Runner(typ.Protocol):
    """The process boundary, injectable so parsing can be tested."""

    def __call__(self, argv: cabc.Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Run one argument vector and return its completed process."""


def run_command(argv: cabc.Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run one fixed argument vector without a shell.

    Returns
    -------
    subprocess.CompletedProcess[str]
        The completed process, whose status is never raised as an error.
    """
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - explicit argv, never a shell.
        argv, capture_output=True, text=True, check=False, timeout=15
    )


def read_properties(
    unit: str, names: cabc.Sequence[str], runner: Runner
) -> dict[str, str] | None:
    """Read the named properties of ``unit``.

    Parameters
    ----------
    unit : str
        The unit name.
    names : sequence[str]
        Property names to request.
    runner : Runner
        Runs the command.

    Returns
    -------
    dict[str, str] | None
        The properties systemd returned, or ``None`` when ``systemctl`` is
        missing, fails or times out.
    """
    argv = ["systemctl", "show", unit, f"--property={','.join(names)}"]
    try:
        completed = runner(argv)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    return dict(
        line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line
    )


def whole_number(properties: cabc.Mapping[str, str], name: str) -> int | None:
    """Return a property as a non-negative integer.

    Returns
    -------
    int | None
        The integer, or ``None`` when absent, unset, unlimited or malformed.
    """
    text = properties.get(name, UNSET_NUMBER)
    return (
        int(text)
        if text.isascii() and text.isdigit() and len(text) <= MAX_DIGITS
        else None
    )


class Lifecycle(typ.NamedTuple):
    """The engine unit's lifecycle properties; ``None`` marks an unavailable one."""

    active_state: str | None
    restarts: int | None
    active_enter_monotonic_seconds: float | None
    control_group: str | None = None


def read_lifecycle(unit: str, runner: Runner) -> Lifecycle | None:
    """Read the engine unit's lifecycle properties.

    Returns
    -------
    Lifecycle | None
        The properties, or ``None`` when systemd could not be read at all.
        An unrecognized ``ActiveState`` is ``None``, not a guess.
    """
    properties = read_properties(
        unit,
        ("ActiveState", "NRestarts", "ActiveEnterTimestampMonotonic", "ControlGroup"),
        runner,
    )
    if properties is None:
        return None
    state = properties.get("ActiveState")
    # Zero means the unit has never been active: a time, not a measurement.
    entered = whole_number(properties, "ActiveEnterTimestampMonotonic") or None
    return Lifecycle(
        state if state in ACTIVE_STATES else None,
        whole_number(properties, "NRestarts"),
        None if entered is None else entered / USEC_PER_SECOND,
        properties.get("ControlGroup") or None,
    )
