# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Make a running user unit's kernel memory limits match its properties.

systemd 257 reports the values of a changed drop-in after a `daemon-reload` but
leaves a running unit's control group as it was. ``set-property`` does write the
control group, at the price of drop-ins under the runtime directory that would
override every later change. So the limits are written with ``set-property``,
those drop-ins are removed again and the manager is reloaded: the kernel keeps
the limits through that.

The functions at the top decide and have no I/O; :class:`UserUnit` asks systemd
and the control group.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    ManagerUnavailableError,
    QueryError,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    optional_int,
    parse_show,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

# Each property and the control group file that holds it.
LIMIT_FILES = {
    "MemoryHigh": "memory.high",
    "MemoryMax": "memory.max",
    "MemorySwapMax": "memory.swap.max",
}
# The kernel counts pages in a signed 64-bit word and prints its ceiling as max.
_COUNTER_CEILING = 2**63 - 1


class RunCommand(typ.Protocol):
    """Run a command and return its return code, stdout and stderr."""

    def __call__(
        self, args: list[str], *, environ_update: dict[str, str]
    ) -> tuple[int, str, str]:
        """Run *args* with *environ_update* added to the environment."""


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


@dc.dataclass(frozen=True, slots=True)
class UserUnit:
    """One unit of the calling user's manager.

    Attributes
    ----------
    name : str
        The unit.
    runtime_dir : Path
        The user's runtime directory, which selects the manager and holds the
        drop-ins that ``set-property --runtime`` writes.
    cgroup_root : Path
        The control group filesystem.
    run_command : RunCommand
        Runs ``systemctl``.
    """

    name: str
    runtime_dir: Path
    cgroup_root: Path
    run_command: RunCommand

    def systemctl(self, *args: str) -> str:
        """Run one ``systemctl --user`` command and return its output.

        Returns
        -------
        str
            The command's standard output.

        Raises
        ------
        QueryError
            If the command fails.
        """
        rc, out, err = self.run_command(
            ["systemctl", "--user", *args],
            environ_update={"XDG_RUNTIME_DIR": str(self.runtime_dir)},
        )
        if rc != 0:
            msg = f"systemctl --user {args[0]} failed (rc={rc}): {err.strip()}"
            raise QueryError(msg)
        return out

    def properties(self) -> dict[str, str]:
        """Return the unit's control group and effective memory limits.

        Returns
        -------
        dict[str, str]
            ``ControlGroup`` and each name in :data:`LIMIT_FILES`.

        Raises
        ------
        ManagerUnavailableError
            If the manager does not answer.
        QueryError
            If it leaves a property out.
        """
        wanted = ("ControlGroup", *LIMIT_FILES)
        try:
            out = self.systemctl("show", self.name, "--property=" + ",".join(wanted))
        except QueryError as error:
            raise ManagerUnavailableError(str(error)) from error
        properties = parse_show(out)
        missing = [name for name in wanted if name not in properties]
        if missing:
            msg = f"systemctl show {self.name} did not report {', '.join(missing)}"
            raise QueryError(msg)
        return properties

    def group(self, control_group: str) -> Path:
        """Return the directory of the unit's control group.

        Returns
        -------
        Path
            The directory below :attr:`cgroup_root`.

        Raises
        ------
        QueryError
            If it does not exist.
        """
        path = self.cgroup_root / control_group.lstrip("/")
        if not path.is_dir():
            msg = f"the control group of {self.name} is missing: {path}"
            raise QueryError(msg)
        return path

    def runtime_drop_ins(self) -> tuple[Path, ...]:
        """Return the paths ``set-property --runtime`` writes the limits to.

        Returns
        -------
        tuple[Path, ...]
            One path for each name in :data:`LIMIT_FILES`, present or not.
        """
        directory = self.runtime_dir / "systemd/user.control" / f"{self.name}.d"
        return tuple(directory / f"50-{name}.conf" for name in LIMIT_FILES)


def read_kernel(group: Path) -> dict[str, str]:
    """Read a control group's limits, by property name.

    A file is absent when the memory controller, or swap accounting, is not
    enabled for the group, and then the kernel holds no limit.

    Parameters
    ----------
    group : Path
        The control group's directory.

    Returns
    -------
    dict[str, str]
        ``max`` or a number of bytes for each property.

    Raises
    ------
    QueryError
        If a file exists and cannot be read.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the helper.
    limits = dict.fromkeys(LIMIT_FILES, "max")
    for name, file_name in LIMIT_FILES.items():
        text = _read_optional(group / file_name)
        if text is not None:
            limits[name] = text.strip()
    return limits


def _read_optional(path: Path) -> str | None:
    """Return a file's text, or ``None`` when there is no such file."""  # ruff: ignore[docstring-missing-returns, docstring-missing-exception] - Internal helper has a concise local contract.
    try:
        return path.read_text()
    except FileNotFoundError:
        return None
    except OSError as error:
        msg = f"cannot read {path}: {error}"
        raise QueryError(msg) from error


def _require_fit(group: Path, new_max: str, page_size: int) -> None:
    """Refuse a new MemoryMax that would have the kernel kill inside the unit."""  # ruff: ignore[docstring-missing-exception] - Internal helper has a concise local contract.
    limit = kernel_value(new_max, page_size)
    if limit == "max":
        return
    stat = _read_optional(group / "memory.stat")
    if stat is None:
        return
    held = unreclaimable(stat)
    if held >= int(limit):
        msg = (
            f"the unit holds {held} bytes that it cannot give back, so writing "
            f"MemoryMax={new_max} to the kernel would kill inside it"
        )
        raise QueryError(msg)


def _require_no_runtime_drop_ins(unit: UserUnit) -> None:
    """Refuse to overwrite a runtime limit that somebody else set."""  # ruff: ignore[docstring-missing-exception] - Internal helper has a concise local contract.
    present = [str(path) for path in unit.runtime_drop_ins() if path.exists()]
    if present:
        msg = (
            f"{unit.name} already has runtime limits, which this module did not "
            f"set and will not replace: {', '.join(present)}. Remove them and "
            "run systemctl --user daemon-reload, then run this again."
        )
        raise QueryError(msg)


def _write_limits(unit: UserUnit, effective: cabc.Mapping[str, str]) -> None:
    """Write the limits to the kernel and leave no runtime drop-in behind."""
    try:
        unit.systemctl(
            "set-property",
            "--runtime",
            unit.name,
            *(f"{name}={effective[name]}" for name in LIMIT_FILES),
        )
    finally:
        # Absent before the call, so whatever is there now was written by it.
        for path in unit.runtime_drop_ins():
            path.unlink(missing_ok=True)
        unit.systemctl("daemon-reload")


def reconcile(unit: UserUnit, *, page_size: int, check_mode: bool) -> dict[str, object]:
    """Make the running unit's kernel limits match its effective properties.

    Parameters
    ----------
    unit : UserUnit
        The unit.
    page_size : int
        The kernel's page size in bytes.
    check_mode : bool
        Report the change, or what would stop it, without making it.

    Returns
    -------
    dict[str, object]
        ``changed``; ``running``; and ``limits``, what the kernel holds now.

    Raises
    ------
    QueryError
        If systemd or the control group cannot be read, somebody else set a
        runtime limit, the new MemoryMax does not fit, or the kernel still
        differs after the limits were written. A manager that does not answer
        raises the subclass ``ManagerUnavailableError``.
    """
    effective = unit.properties()
    if not effective["ControlGroup"]:
        return {"changed": False, "running": False, "limits": {}}
    group = unit.group(effective["ControlGroup"])
    kernel = read_kernel(group)
    changes = differing(effective, kernel, page_size)
    if not changes:
        return {"changed": False, "running": True, "limits": kernel}
    _require_no_runtime_drop_ins(unit)
    if "MemoryMax" in changes:
        _require_fit(group, effective["MemoryMax"], page_size)
    if check_mode:
        return {"changed": True, "running": True, "limits": kernel}
    _write_limits(unit, effective)
    kernel = read_kernel(group)
    still = differing(unit.properties(), kernel, page_size)
    if still:
        msg = f"the kernel still does not hold {', '.join(still)} of {unit.name}"
        raise QueryError(msg)
    return {"changed": True, "running": True, "limits": kernel}
