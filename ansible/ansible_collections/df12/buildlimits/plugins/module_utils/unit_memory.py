# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Decide what a unit's memory limits need, from typed values and without I/O.

A limit is a number of bytes, or ``None`` for no limit. The callers translate:
:mod:`limit_values` turns the text of ``systemctl`` and the control group into
these values, and :mod:`user_unit` and the ``user_unit_memory`` module ask the
questions and word the answers. The rules that a running unit must fit a new
MemoryMax, and that MemoryHigh must not be above it, live here alone.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# The limits of a unit that this collection reconciles, in the order reported.
LIMITS = ("MemoryHigh", "MemoryMax", "MemorySwapMax")


class ThrottleAboveCeilingError(ValueError):
    """MemoryHigh is above MemoryMax, so it could never throttle."""

    def __init__(self, high: int, maximum: int) -> None:
        """Name both limits."""
        super().__init__(
            f"MemoryHigh ({high} bytes) is above MemoryMax ({maximum} bytes), so "
            "the kernel would reach the ceiling first and never throttle"
        )


def require_throttle_within_ceiling(high: int | None, maximum: int | None) -> None:
    """Refuse a MemoryHigh above MemoryMax.

    Parameters
    ----------
    high : int or None
        The requested MemoryHigh; ``None`` when unset or unlimited.
    maximum : int or None
        The requested MemoryMax; ``None`` when unset or unlimited.

    Raises
    ------
    ThrottleAboveCeilingError
        If both are limits and *high* is the greater.

    Examples
    --------
    >>> require_throttle_within_ceiling(4096, 4096)
    >>> require_throttle_within_ceiling(8192, None)
    >>> require_throttle_within_ceiling(8192, 4096)
    Traceback (most recent call last):
    ...
    ansible_collections.df12.buildlimits.plugins.module_utils.unit_memory.ThrottleAboveCeilingError: MemoryHigh (8192 bytes) is above MemoryMax (4096 bytes), so the kernel would reach the ceiling first and never throttle
    """  # ruff: ignore[line-too-long] - the doctest states the whole message.
    if high is None or maximum is None:
        return
    if high > maximum:
        raise ThrottleAboveCeilingError(high, maximum)


def differing(
    effective: cabc.Mapping[str, int | None],
    kernel: cabc.Mapping[str, int | None],
) -> tuple[str, ...]:
    """Name the limits that the kernel does not hold.

    Parameters
    ----------
    effective : Mapping[str, int | None]
        What the kernel would hold for each of the unit's limits.
    kernel : Mapping[str, int | None]
        What it does hold.

    Returns
    -------
    tuple[str, ...]
        The differing limits, in :data:`LIMITS` order.

    Examples
    --------
    >>> unit = {"MemoryHigh": None, "MemoryMax": 8192, "MemorySwapMax": 0}
    >>> differing(unit, unit | {"MemoryMax": None})
    ('MemoryMax',)
    """
    return tuple(name for name in LIMITS if effective[name] != kernel[name])


def overridden(
    expected: cabc.Mapping[str, int | str | None],
    effective: cabc.Mapping[str, int | str | None],
) -> tuple[str, ...]:
    """Name the requested settings that are not the ones in force.

    Parameters
    ----------
    expected : Mapping[str, int | str | None]
        The requested settings: limits as above, and any policy as its name.
    effective : Mapping[str, int | str | None]
        The same settings as the unit has them.

    Returns
    -------
    tuple[str, ...]
        The names whose requested value is not in force.

    Examples
    --------
    >>> overridden({"MemoryMax": 8192}, {"MemoryMax": None})
    ('MemoryMax',)
    """
    return tuple(name for name, value in expected.items() if value != effective[name])


@dc.dataclass(frozen=True, slots=True)
class FitRefusal:
    """Why a unit does not fit a new MemoryMax.

    Attributes
    ----------
    held : int
        The bytes the unit cannot give back.
    new_max : int
        The bytes it was to be limited to.
    """

    held: int
    new_max: int


def fit_refusal(held: int, new_max: int | None) -> FitRefusal | None:
    """Say why a unit does not fit a new MemoryMax.

    Writing a limit at or below what the unit cannot give back has the kernel
    kill inside it. This is the collection's only statement of that rule.

    Parameters
    ----------
    held : int
        The bytes the unit cannot give back.
    new_max : int or None
        The limit the kernel would hold; ``None`` for no limit.

    Returns
    -------
    FitRefusal or None
        The reason, or ``None`` when the unit fits.

    Examples
    --------
    >>> fit_refusal(4096, 8192) is None
    True
    >>> fit_refusal(8192, 8192)
    FitRefusal(held=8192, new_max=8192)
    """
    if new_max is None or held < new_max:
        return None
    return FitRefusal(held, new_max)
