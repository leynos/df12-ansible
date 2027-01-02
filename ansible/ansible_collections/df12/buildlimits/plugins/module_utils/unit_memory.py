# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Decide what a unit's memory limits need, without any I/O.

:mod:`user_unit` asks systemd and the control group, and writes what these
functions decide. The rule for whether a running unit fits a new limit lives
here alone.
"""

from __future__ import annotations

import json
import re
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    QueryError,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    optional_int,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

# Each property and the control group file that holds it.
LIMIT_FILES = {
    "MemoryHigh": "memory.high",
    "MemoryMax": "memory.max",
    "MemorySwapMax": "memory.swap.max",
}
# The kernel counts pages in a signed 64-bit word and prints its ceiling as max.
_COUNTER_CEILING = 2**63 - 1


_SIZE = re.compile(r"([0-9]+)([KMGT]?)")
_SUFFIXES = ("", "K", "M", "G", "T")


def kernel_value(property_value: str, page_size: int) -> str:
    """Return what the kernel prints once it holds *property_value*.

    Parameters
    ----------
    property_value : str
        ``infinity`` or a number of bytes, as ``systemctl show`` prints it.
    page_size : int
        The kernel's page size in bytes.

    Returns
    -------
    str
        ``max``, or the bytes rounded down to a whole page.

    Raises
    ------
    QueryError
        If the value is neither.

    Examples
    --------
    >>> kernel_value("2000000001", 4096), kernel_value("infinity", 4096)
    ('1999998976', 'max')
    """
    if property_value == "infinity":
        return "max"
    number = optional_int(property_value)
    if number is None or number < 0:
        msg = f"systemd reported a memory limit that is not one: {property_value!r}"
        raise QueryError(msg)
    pages = number // page_size
    if pages >= _COUNTER_CEILING // page_size:
        return "max"
    return str(pages * page_size)


def differing(
    effective: cabc.Mapping[str, str],
    kernel: cabc.Mapping[str, str],
    page_size: int,
) -> tuple[str, ...]:
    """Name the properties whose value the kernel does not hold.

    Parameters
    ----------
    effective : Mapping[str, str]
        The unit's properties, by name.
    kernel : Mapping[str, str]
        The control group's limits, by property name.
    page_size : int
        The kernel's page size in bytes.

    Returns
    -------
    tuple[str, ...]
        The differing properties, in :data:`LIMIT_FILES` order.

    Examples
    --------
    >>> unit = {"MemoryHigh": "infinity", "MemoryMax": "8192", "MemorySwapMax": "0"}
    >>> held = {"MemoryHigh": "max", "MemoryMax": "max", "MemorySwapMax": "0"}
    >>> differing(unit, held, 4096)
    ('MemoryMax',)
    """
    return tuple(
        name
        for name in LIMIT_FILES
        if kernel_value(effective[name], page_size) != kernel[name]
    )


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


def overridden(
    expected: cabc.Mapping[str, str],
    effective: cabc.Mapping[str, str],
    page_size: int,
) -> tuple[str, ...]:
    """Name the requested properties that the manager reports differently.

    Parameters
    ----------
    expected : Mapping[str, str]
        The requested properties, as :func:`property_value` returns them.
    effective : Mapping[str, str]
        The unit's properties, by name.
    page_size : int
        The kernel's page size in bytes, for comparing limits.

    Returns
    -------
    tuple[str, ...]
        The names whose requested value is not in force.

    Examples
    --------
    >>> overridden({"MemoryMax": "8192"}, {"MemoryMax": "infinity"}, 4096)
    ('MemoryMax',)
    """
    return tuple(
        name
        for name, value in expected.items()
        if (
            kernel_value(value, page_size) != kernel_value(effective[name], page_size)
            if name in LIMIT_FILES
            else value != effective[name]
        )
    )


def fit_refusal(memory_stat: str, new_max: str, page_size: int) -> str | None:
    r"""Say why a unit does not fit a new MemoryMax.

    Writing a limit at or below what the unit cannot give back has the kernel
    kill inside it. This is the collection's only statement of that rule.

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
    str or None
        The reason, or ``None`` when the unit fits.

    Examples
    --------
    >>> fit_refusal("anon 4096\n", "8192", 4096) is None
    True
    """
    limit = kernel_value(new_max, page_size)
    if limit == "max":
        return None
    held = unreclaimable(memory_stat)
    if held < int(limit):
        return None
    return (
        f"the unit holds {held} bytes that it cannot give back, so writing "
        f"MemoryMax={new_max} to the kernel would kill inside it"
    )


def recorded_values(text: str, unit: str) -> dict[str, str] | None:
    r"""Return the values a record says were about to be written to *unit*.

    Parameters
    ----------
    text : str
        The record's text.
    unit : str
        The unit the record must name.

    Returns
    -------
    dict[str, str] or None
        One value for each limit, or ``None`` when the text is not a record of
        a write to this unit.

    Examples
    --------
    >>> recorded_values("{}", "example.service") is None
    True
    """
    try:
        record = json.loads(text)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("unit") != unit:
        return None
    values = record.get("values")
    if not isinstance(values, dict) or set(values) != set(LIMIT_FILES):
        return None
    if not all(isinstance(value, str) for value in values.values()):
        return None
    return values


def is_recorded_write(
    name: str, drop_in: str, recorded: cabc.Mapping[str, str]
) -> bool:
    r"""Say whether a runtime drop-in is the one the recorded write leaves.

    Only a file that assigns exactly the recorded value, and nothing else, is
    ours; anything more or different in it is somebody else's.

    Parameters
    ----------
    name : str
        The property the file is named for.
    drop_in : str
        The file's text.
    recorded : Mapping[str, str]
        The values the record holds.

    Returns
    -------
    bool
        Whether the file is ours to remove.

    Examples
    --------
    >>> is_recorded_write("MemoryMax", "[Service]\nMemoryMax=4\n", {"MemoryMax": "4"})
    True
    >>> is_recorded_write("MemoryMax", "[Service]\nMemoryMax=5\n", {"MemoryMax": "4"})
    False
    """
    lines = [
        line.strip()
        for line in drop_in.splitlines()
        if line.strip() and not line.startswith(("#", ";"))
    ]
    section, *assignments = lines or [""]
    return section.startswith("[") and assignments == [f"{name}={recorded[name]}"]
