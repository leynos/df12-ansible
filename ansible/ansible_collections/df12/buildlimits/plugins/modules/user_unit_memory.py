#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Make a running user unit's kernel memory limits match its properties.

A `daemon-reload` does not write a changed memory limit to a running unit's
control group on systemd 257. The decision lives in :mod:`unit_memory`.
"""

from __future__ import annotations

import os
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.buildlimits.plugins.module_utils import unit_memory
from ansible_collections.df12.buildlimits.plugins.module_utils.module_run import (
    run_module,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.query_error import (
    ManagerUnavailableError,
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
    drop-in for one of the three properties already exists, or when a new
    C(MemoryMax) is at or below the anonymous and shared memory the unit holds.
    A runtime limit that the control group already holds is left in force.
    Nothing locks those drop-ins, so one set for the unit while the module runs
    can be removed with its own.
  - A unit that is not running is left alone.
  - Supports check mode, which reports the change or the reason it would be
    refused. There, a manager that does not answer is not an error.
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
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Make the kernel hold the server's limits
  df12.buildlimits.user_unit_memory:
    name: buildlimits-sccache.service
    runtime_dir: "/run/user/{{ owner_uid }}"
"""

RETURN = r"""
running:
  description: Whether the unit has a control group.
  returned: success
  type: bool
limits:
  description:
    - What the control group holds, by property name, as the kernel prints it.
      Empty when the unit is not running. In check mode, what it holds now.
  returned: success
  type: dict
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
    unit = unit_memory.UserUnit(
        name=str(module.params["name"]),
        runtime_dir=Path(module.params["runtime_dir"]),
        cgroup_root=Path(module.params["cgroup_root"]),
        run_command=module.run_command,
    )
    try:
        return unit_memory.reconcile(
            unit,
            page_size=os.sysconf("SC_PAGE_SIZE"),
            check_mode=module.check_mode,
        )
    except ManagerUnavailableError as error:
        # Check mode may run before the user manager exists.
        if not module.check_mode:
            raise
        module.warn(f"the limits could not be compared: {error}")
        return {"changed": False, "running": False, "limits": {}}


def main() -> None:
    """Run the module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "runtime_dir": {"type": "path", "required": True},
            "cgroup_root": {"type": "path", "default": "/sys/fs/cgroup"},
        },
        supports_check_mode=True,
    )
    run_module(module, gather)


if __name__ == "__main__":
    main()
