# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Query and change one unit of the calling user's manager.

systemd 257 reports the values of a changed drop-in after a `daemon-reload` but
leaves a running unit's control group as it was. ``set-property`` does write the
control group, at the price of drop-ins under the runtime directory that would
override every later change. So the limits are written with ``set-property``,
those drop-ins are removed again and the manager is reloaded: the kernel keeps
the limits through that. :mod:`limit_write` does that, and records the write until it is
finished, so a later run can tell its drop-ins from another's.

:func:`query` only reads, and returns a :class:`Plan`; :func:`apply` writes from
one. The ``user_unit_memory`` module calls both. Text is turned into typed
limits by :mod:`limit_values`, and the decisions are in :mod:`unit_memory`.
"""

from __future__ import annotations

import dataclasses as dc
import typing as typ

from ansible_collections.df12.buildlimits.plugins.module_utils.limit_values import (
    LIMIT_FILES,
    misfit,
    stale,
    unmet,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.limit_write import (
    drop_and_reload,
    drop_in_present,
    read_optional,
    unfinished,
    write_limits,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    ManagerUnavailableError,
    QueryError,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    parse_show,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.unit_memory import (
    LIMITS,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    from pathlib import Path

    from ansible_collections.df12.buildlimits.plugins.module_utils.unit_memory import (
        FitRefusal,
    )

# The properties a caller may request, and so compare.
SETTINGS = (*LIMITS, "OOMPolicy")


class RunCommand(typ.Protocol):
    """Run a command and return its return code, stdout and stderr."""

    def __call__(
        self, args: list[str], /, *, environ_update: dict[str, str]
    ) -> tuple[int, str, str]:
        """Run *args* with *environ_update* added to the environment."""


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
        """Return the unit's control group, settings and reload state.

        Returns
        -------
        dict[str, str]
            ``ControlGroup``, ``NeedDaemonReload``, each name in
            :data:`SETTINGS` and, when the manager lists any, ``DropInPaths``.

        Raises
        ------
        ManagerUnavailableError
            If the manager does not answer.
        QueryError
            If it leaves a property out.
        """
        wanted = ("ControlGroup", "NeedDaemonReload", *SETTINGS)
        named = ",".join((*wanted, "DropInPaths"))
        try:
            out = self.systemctl("show", self.name, "--property=" + named)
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
        text = read_optional(group / file_name)
        if text is not None:
            limits[name] = text.strip()
    return limits


@dc.dataclass(frozen=True, slots=True)
class Plan:
    """What :func:`query` found, and what :func:`apply` writes from.

    Attributes
    ----------
    properties : Mapping[str, str]
        What ``systemctl show`` reported.
    kernel : Mapping[str, str]
        The control group's limits; empty when the unit is not running.
    changes : tuple[str, ...]
        The limits the kernel does not hold.
    refusals : tuple[str, ...]
        Why writing them, or the requested MemoryMax, would be unsafe.
    unfinished : tuple[Path, ...] or None
        The drop-ins an interrupted write of ours left, as
        :func:`limit_write.unfinished` returns them.
    """

    properties: cabc.Mapping[str, str]
    kernel: cabc.Mapping[str, str]
    changes: tuple[str, ...] = ()
    refusals: tuple[str, ...] = ()
    unfinished: tuple[Path, ...] | None = None

    @property
    def running(self) -> bool:
        """Whether the unit has a control group."""
        return bool(self.properties["ControlGroup"])

    def refuse(self) -> None:
        """Raise the reasons against writing, if there are any.

        Raises
        ------
        QueryError
            Naming every reason.
        """
        if self.refusals:
            raise QueryError(" ".join(self.refusals))


def _foreign_limits(unit: UserUnit, ours: tuple[Path, ...]) -> str | None:
    """Say that somebody else set a runtime limit, if one did."""  # ruff: ignore[docstring-missing-returns] - Internal helper has a concise local contract.
    present = [
        str(path)
        for path in unit.runtime_drop_ins()
        if path not in ours and drop_in_present(path)
    ]
    if not present:
        return None
    return (
        f"{unit.name} already has runtime limits, which this module did not "
        f"set and will not replace: {', '.join(present)}. Remove them and "
        "run systemctl --user daemon-reload, then run this again."
    )


def _misfit(refusal: FitRefusal | None, new_max: str) -> str | None:
    """Word why writing a new MemoryMax would kill inside the unit."""  # ruff: ignore[docstring-missing-returns] - Internal helper has a concise local contract.
    return (
        None
        if refusal is None
        else f"the unit holds {refusal.held} bytes that it cannot give back, so "
        f"writing MemoryMax={new_max} to the kernel would kill inside it"
    )


def query(unit: UserUnit, *, page_size: int, expected: cabc.Mapping[str, str]) -> Plan:
    """Read the unit and decide what its kernel limits need.

    Parameters
    ----------
    unit : UserUnit
        The unit.
    page_size : int
        The kernel's page size in bytes.
    expected : Mapping[str, str]
        Requested properties. A requested MemoryMax must fit the running unit
        even before the manager has loaded it.

    Returns
    -------
    Plan
        The differences, the reasons against writing and the present state.

    Raises
    ------
    QueryError
        If systemd or the control group cannot be read. A manager that does not
        answer raises the subclass ``ManagerUnavailableError``.
    """
    properties = unit.properties()
    # Looked for whether or not anything differs: once the manager and the
    # kernel agree on an interrupted write, nothing else would notice it.
    left = unfinished(unit)
    if not properties["ControlGroup"]:
        return Plan(properties, {}, unfinished=left)
    group = unit.group(properties["ControlGroup"])
    kernel = read_kernel(group)
    changes = stale(properties, kernel, page_size)
    refusals = [_foreign_limits(unit, left or ())] if changes else []
    new_max = expected.get("MemoryMax")
    if new_max is None and "MemoryMax" in changes:
        new_max = properties["MemoryMax"]
    if new_max not in {None, "infinity"}:
        stat = read_optional(group / "memory.stat")
        if stat is None:
            msg = f"cannot tell whether {unit.name} fits: {group}/memory.stat is absent"
            raise QueryError(msg)
        refusals.append(_misfit(misfit(stat, new_max, page_size), new_max))
    return Plan(properties, kernel, changes, tuple(filter(None, refusals)), left)


def _require_in_force(
    unit: UserUnit,
    plan: Plan,
    expected: cabc.Mapping[str, str],
    page_size: int,
) -> None:
    """Fail when the manager reports something other than what was requested."""  # ruff: ignore[docstring-missing-exception] - Internal helper has a concise local contract.
    names = unmet(expected, plan.properties, page_size)
    if not names:
        return
    found = ", ".join(
        f"{name} was requested as {expected[name]} but is {plan.properties[name]}"
        for name in names
    )
    listed = plan.properties.get("DropInPaths") or "none"
    msg = (
        f"another setting of {unit.name} overrides the request: {found}. "
        f"Drop-ins the manager lists: {listed}"
    )
    raise QueryError(msg)


def apply(
    unit: UserUnit,
    plan: Plan,
    *,
    page_size: int,
    expected: cabc.Mapping[str, str],
) -> Plan:
    """Write what *plan* says the kernel does not hold.

    Parameters
    ----------
    unit : UserUnit
        The unit.
    plan : Plan
        What :func:`query` returned for it, after any reload.
    page_size : int
        The kernel's page size in bytes.
    expected : Mapping[str, str]
        Requested properties, which the manager must report.

    Returns
    -------
    Plan
        What the manager reports and the control group holds afterwards.

    Raises
    ------
    QueryError
        If another setting overrides a request, writing would be unsafe or
        fails, or the kernel still differs afterwards.
    """
    if plan.unfinished is not None:
        drop_and_reload(unit, plan.unfinished)
        plan = query(unit, page_size=page_size, expected=expected)
    _require_in_force(unit, plan, expected, page_size)
    plan.refuse()
    if not plan.changes:
        return plan
    write_limits(unit, plan.properties)
    kernel = read_kernel(unit.group(plan.properties["ControlGroup"]))
    after = unit.properties()
    # A file changed meanwhile is loaded by that reload, so compare again.
    _require_in_force(unit, Plan(after, kernel), expected, page_size)
    still = stale(after, kernel, page_size)
    if still:
        msg = f"the kernel still does not hold {', '.join(still)} of {unit.name}"
        raise QueryError(msg)
    return Plan(after, kernel)
