# Copyright: (c) 2027, Leynos
# ISC License (see LICENSE in the collection root)
"""Translate the text of systemd and the control group into typed limits.

This is the adapter side of :mod:`unit_memory`, which decides from numbers of
bytes and ``None`` for no limit. Here are the formats: ``infinity`` and the size
suffixes of a request, what ``systemctl show`` prints, the kernel's ``max`` and
whole pages, the control group file of each limit and ``memory.stat``.
:mod:`user_unit`, :mod:`limit_write` and the ``user_unit_memory`` module use it.
Nothing here does I/O.
"""

from __future__ import annotations

import re
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    QueryError,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    optional_int,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.unit_memory import (
    LIMITS,
    FitRefusal,
    differing,
    fit_refusal,
    overridden,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Each limit and the control group file that holds it.
LIMIT_FILES = dict(
    zip(LIMITS, ("memory.high", "memory.max", "memory.swap.max"), strict=True)
)
# The kernel counts pages in a signed 64-bit word and prints its ceiling as max.
_COUNTER_CEILING = 2**63 - 1
_SIZE = re.compile(r"([0-9]+)([KMGT]?)")
_SUFFIXES = ("", "K", "M", "G", "T")


def held_bytes(shown: str, page_size: int) -> int | None:
    """Return what the kernel holds once it is given the limit *shown*.

    Parameters
    ----------
    shown : str
        ``infinity`` or a number of bytes, as ``systemctl show`` prints it.
    page_size : int
        The kernel's page size in bytes.

    Returns
    -------
    int or None
        The bytes rounded down to a whole page, or ``None`` for no limit.

    Raises
    ------
    QueryError
        If the value is neither.

    Examples
    --------
    >>> held_bytes("2000000001", 4096), held_bytes("infinity", 4096)
    (1999998976, None)
    """
    if shown == "infinity":
        return None
    number = optional_int(shown)
    if number is None or number < 0:
        msg = f"systemd reported a memory limit that is not one: {shown!r}"
        raise QueryError(msg)
    pages = number // page_size
    if pages >= _COUNTER_CEILING // page_size:
        return None
    return pages * page_size


def kernel_bytes(text: str) -> int | None:
    """Return the limit a control group file states.

    Parameters
    ----------
    text : str
        ``max`` or a number of bytes.

    Returns
    -------
    int or None
        The bytes, or ``None`` for no limit.

    Raises
    ------
    QueryError
        If the text is neither.

    Examples
    --------
    >>> kernel_bytes("8192"), kernel_bytes("max")
    (8192, None)
    """
    number = None if text == "max" else optional_int(text)
    if number is None and text != "max":
        msg = f"the control group holds a memory limit that is not one: {text!r}"
        raise QueryError(msg)
    return number


def typed(
    settings: cabc.Mapping[str, str], page_size: int
) -> dict[str, int | str | None]:
    """Return *settings* as the decisions compare them.

    Parameters
    ----------
    settings : Mapping[str, str]
        Properties as ``systemctl show`` prints them.
    page_size : int
        The kernel's page size in bytes.

    Returns
    -------
    dict[str, int | str | None]
        Each limit as :func:`held_bytes` returns it; anything else as it was.

    Examples
    --------
    >>> typed({"MemoryMax": "8193", "OOMPolicy": "stop"}, 4096)
    {'MemoryMax': 8192, 'OOMPolicy': 'stop'}
    """
    return {
        name: held_bytes(value, page_size) if name in LIMIT_FILES else value
        for name, value in settings.items()
    }


def stale(
    properties: cabc.Mapping[str, str],
    kernel: cabc.Mapping[str, str],
    page_size: int,
) -> tuple[str, ...]:
    """Name the limits of *properties* that the control group does not hold.

    Parameters
    ----------
    properties : Mapping[str, str]
        What ``systemctl show`` reported.
    kernel : Mapping[str, str]
        The control group's text for each limit.
    page_size : int
        The kernel's page size in bytes.

    Returns
    -------
    tuple[str, ...]
        As :func:`unit_memory.differing` names them.
    """
    return differing(
        {name: held_bytes(properties[name], page_size) for name in LIMIT_FILES},
        {name: kernel_bytes(value) for name, value in kernel.items()},
    )


def unmet(
    expected: cabc.Mapping[str, str],
    properties: cabc.Mapping[str, str],
    page_size: int,
) -> tuple[str, ...]:
    """Name the requested settings that *properties* does not have.

    Parameters
    ----------
    expected : Mapping[str, str]
        The requested settings, as :func:`property_value` returns them.
    properties : Mapping[str, str]
        What ``systemctl show`` reported.
    page_size : int
        The kernel's page size in bytes, for comparing limits.

    Returns
    -------
    tuple[str, ...]
        As :func:`unit_memory.overridden` names them.
    """
    return overridden(
        typed(expected, page_size),
        typed({name: properties[name] for name in expected}, page_size),
    )


def misfit(memory_stat: str, new_max: str, page_size: int) -> FitRefusal | None:
    """Say why a unit with *memory_stat* does not fit the limit *new_max*.

    Parameters
    ----------
    memory_stat : str
        The text of the unit's ``memory.stat``.
    new_max : str
        ``infinity`` or a number of bytes.
    page_size : int
        The kernel's page size in bytes.

    Returns
    -------
    FitRefusal or None
        As :func:`unit_memory.fit_refusal` decides; ``None`` without a limit.
    """
    ceiling = held_bytes(new_max, page_size)
    if ceiling is None:
        return None
    return fit_refusal(unreclaimable(memory_stat), ceiling)


def requested_bytes(requested: str | None) -> int | None:
    """Return a requested limit as a number, before any rounding.

    Parameters
    ----------
    requested : str or None
        A value as :func:`property_value` returns it, or ``None`` when unset.

    Returns
    -------
    int or None
        The bytes, or ``None`` when unset or unlimited.

    Examples
    --------
    >>> requested_bytes("4096"), requested_bytes("infinity"), requested_bytes(None)
    (4096, None, None)
    """
    return None if requested in {None, "infinity"} else int(requested)


def unreclaimable(memory_stat: str) -> int:
    r"""Return the bytes of a control group that the kernel cannot give back.

    Parameters
    ----------
    memory_stat : str
        The text of ``memory.stat``.

    Returns
    -------
    int
        Anonymous plus shared memory.

    Examples
    --------
    >>> unreclaimable("anon 4096\nfile 8192\nshmem 4096\n")
    8192
    """
    counts = dict(line.split() for line in memory_stat.splitlines())
    return int(counts.get("anon", 0)) + int(counts.get("shmem", 0))


def property_value(name: str, setting: str) -> str:
    """Return a requested setting in the form ``systemctl show`` prints it.

    Parameters
    ----------
    name : str
        The property the setting is for.
    setting : str
        ``infinity``, a number of bytes with an optional K, M, G or T suffix,
        or an OOM policy.

    Returns
    -------
    str
        ``infinity``, a number of bytes, or the policy.

    Raises
    ------
    QueryError
        If a limit is neither ``infinity`` nor a size.

    Examples
    --------
    >>> property_value("MemoryMax", "4K"), property_value("OOMPolicy", "stop")
    ('4096', 'stop')
    """
    if name not in LIMIT_FILES or setting == "infinity":
        return setting
    size = _SIZE.fullmatch(setting)
    if size is None:
        msg = f"{name} was requested as {setting!r}, which is not a size"
        raise QueryError(msg)
    number, suffix = size.groups()
    return str(int(number) * 1024 ** _SUFFIXES.index(suffix))
