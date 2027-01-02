#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Make a running user unit's kernel memory limits match its properties.

A `daemon-reload` does not write a changed memory limit to a running unit's
control group on systemd 257. :mod:`user_unit` reads and writes,
:mod:`limit_values` translates requests into typed limits, and the decisions
live in :mod:`unit_memory`. The admission role's ``sccache_memory`` tasks call
the module.
"""

from __future__ import annotations

import os
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    limit_values,
    unit_memory,
    user_unit,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.module_run import (
    run_module,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    ManagerUnavailableError,
    QueryError,
)

DOCUMENTATION = r"""
---
module: user_unit_memory
short_description: Make a running user unit's kernel hold its memory limits
version_added: "0.1.0"
description:
  - Compares the C(MemoryHigh), C(MemoryMax) and C(MemorySwapMax) that the
    calling user's manager reports for a unit with the C(memory.high),
    C(memory.max) and C(memory.swap.max) of its control group.
  - systemd 257 reports the values of a changed drop-in after a
    C(daemon-reload) but leaves a running unit's control group unchanged;
    systemd 258 writes it at the reload.
  - When they differ, writes the reported values with
    C(systemctl --user set-property --runtime), removes the three drop-ins that
    call creates under the runtime directory and reloads the manager. The
    kernel keeps the limits, and no drop-in is left to override later changes.
    Nothing is restarted.
  - Where there is something to write, fails, changing nothing, when a runtime
    drop-in for one of the three properties already exists.
  - Before writing, records the values in
    C(df12-buildlimits/UNIT.set-property.json) under O(runtime_dir), mode 0600,
    and removes the record once the drop-ins are gone and the manager has
    reloaded. A run that finds the record, whether or not anything differs,
    first removes each of the three drop-ins that assigns exactly the recorded
    value, then reloads and compares again, with a warning naming the unit and
    how many it removes. Any other runtime drop-in is left as it is. The same
    value set again by an owner with C(set-property) after the interruption
    cannot be told from the module's own, so it is removed too; the owner sets
    it again after the run, or better, uses a persistent drop-in. A record
    that cannot be read or understood fails the run, naming
    it. With O(plan_only) or in check mode the unfinished write is reported as
    a change, with a warning, and nothing is written.
  - Fails, writing nothing, when a requested or new C(MemoryMax) is at or below
    the anonymous and shared memory the running unit holds, or when that memory
    cannot be read.
  - Fails, asking and writing nothing, when the requested C(MemoryHigh) is
    above the requested C(MemoryMax). An unset or C(infinity) value limits
    nothing and is not compared.
  - Without O(expected), a runtime limit that the control group already holds is
    left in force. With it, fails when the manager reports anything else.
    Nothing locks those drop-ins, so one set for the unit while the module runs
    can be removed with its own.
  - A unit that is not running is left alone.
  - Supports check mode, which only reads, and reports the change or the reason
    it would be refused. There, a manager that does not answer is not an error,
    and O(expected) is not compared, because nothing was reloaded.
options:
  name:
    description:
      - The user unit.
    type: str
    required: true
  runtime_dir:
    description:
      - The user's runtime directory, normally C(/run/user/UID). It selects the
        manager and holds the drop-ins of C(set-property --runtime).
    type: path
    required: true
  cgroup_root:
    description:
      - The control group filesystem. Tests point it at a fixture tree.
    type: path
    default: /sys/fs/cgroup
  expected:
    description:
      - What the unit should be configured with, by property name, among
        C(MemoryHigh), C(MemoryMax), C(MemorySwapMax) and C(OOMPolicy). A limit
        is C(infinity) or bytes with an optional K, M, G or T suffix.
      - After a reload, the module fails when the manager reports something
        else, naming the property, both values and the unit's drop-ins.
        Nothing is removed.
    type: dict
    default: {}
  plan_only:
    description:
      - Read and report only, as check mode does, but still fail when the
        manager does not answer. A requested C(MemoryMax) is checked against
        the running unit before anything loads it.
    type: bool
    default: false
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Make the kernel hold the server's limits
  df12.buildlimits.user_unit_memory:
    name: buildlimits-sccache.service
    runtime_dir: "/run/user/{{ owner_uid }}"
    expected:
      MemoryMax: 48G
"""

RETURN = r"""
running:
  description: Whether the unit has a control group.
  returned: success
  type: bool
limits:
  description:
    - What the control group holds, by property name, as the kernel prints it.
      Empty when the unit is not running. When only reading, what it holds now.
  returned: success
  type: dict
effective:
  description: The settings the manager reports, by property name.
  returned: success
  type: dict
reload_needed:
  description: Whether the manager's view of the unit was out of date.
  returned: success
  type: bool
"""


def gather(module: AnsibleModule) -> dict[str, object]:
    """Reconcile the unit that the module's parameters name.

    Parameters
    ----------
    module : AnsibleModule
        The running module, which supplies parameters and runs commands.

    Returns
    -------
    dict[str, object]
        The module's return values.

    Raises
    ------
    ManagerUnavailableError
        If the manager does not answer, outside check mode.
    """
    unit = user_unit.UserUnit(
        name=str(module.params["name"]),
        runtime_dir=Path(module.params["runtime_dir"]),
        cgroup_root=Path(module.params["cgroup_root"]),
        run_command=module.run_command,
    )
    expected = _requested(module.params["expected"])
    _require_ordered(expected)
    page_size = os.sysconf("SC_PAGE_SIZE")
    try:
        plan = user_unit.query(unit, page_size=page_size, expected=expected)
    except ManagerUnavailableError as error:
        # Check mode may run before the user manager exists.
        if not module.check_mode:
            raise
        module.warn(f"the limits could not be compared: {error}")
        return {
            "changed": False,
            "running": False,
            "limits": {},
            "effective": {},
            "reload_needed": False,
        }
    reading = module.check_mode or module.params["plan_only"]
    if plan.unfinished is not None:
        run = "a run that may write" if reading else "this run"
        module.warn(
            f"an earlier write of the limits of {unit.name} is unfinished; "
            f"{run} removes {len(plan.unfinished)} runtime drop-in(s) of it, "
            "reloads and compares again"
        )
    if reading:
        plan.refuse()
        after = plan
    else:
        after = user_unit.apply(unit, plan, page_size=page_size, expected=expected)
    return {
        "changed": bool(plan.changes) or plan.unfinished is not None,
        "running": plan.running,
        "limits": dict(after.kernel),
        "effective": {name: after.properties[name] for name in user_unit.SETTINGS},
        "reload_needed": after.properties["NeedDaemonReload"] == "yes",
    }


def _require_ordered(expected: dict[str, str]) -> None:
    """Refuse, before anything is asked or written, a useless MemoryHigh."""  # ruff: ignore[docstring-missing-exception] - Internal helper has a concise local contract.
    try:
        unit_memory.require_throttle_within_ceiling(
            limit_values.requested_bytes(expected.get("MemoryHigh")),
            limit_values.requested_bytes(expected.get("MemoryMax")),
        )
    except unit_memory.ThrottleAboveCeilingError as error:
        raise QueryError(str(error)) from error


def _requested(settings: dict[str, object]) -> dict[str, str]:
    """Return the requested properties as ``systemctl show`` prints them."""  # ruff: ignore[docstring-missing-returns, docstring-missing-exception] - Internal helper has a concise local contract.
    unknown = sorted(set(settings) - set(user_unit.SETTINGS))
    if unknown:
        msg = f"expected names unsupported properties: {', '.join(unknown)}"
        raise QueryError(msg)
    return {
        name: limit_values.property_value(name, str(value))
        for name, value in settings.items()
    }


def main() -> None:
    """Run the module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "runtime_dir": {"type": "path", "required": True},
            "cgroup_root": {"type": "path", "default": "/sys/fs/cgroup"},
            "expected": {"type": "dict", "default": {}},
            "plan_only": {"type": "bool", "default": False},
        },
        supports_check_mode=True,
    )
    run_module(module, gather)


if __name__ == "__main__":
    main()
