#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Report the state of a guildmaster token pool without taking a token.

Guildmaster exposes no status interface: a read from its device takes a token,
and the daemon only logs its capacity once at start-up. This module gathers
what can be observed safely, namely the systemd unit's state, the capacity the
running daemon was started with, the capacity the current invocation logged,
and which processes hold the device open, so that roles can verify an
activation and wait for a drain before a restart. It never opens the device
itself.

The capacity of the running pool is the ``--tokens`` value in the main
process's own argument vector: the daemon refuses an invalid value before it
creates the pool, and the vector lasts as long as the process. The start-up
journal line is optional corroboration, because a pool that has run for weeks
has had it rotated out of the journal.

Both are evidence only while the invocation they belong to is still the
current one. systemd starts a new ``InvocationID`` for every start, so the
module re-reads the unit after the journal and process reads and discards what
it read from an invocation or main process that has since been replaced.
"""

from __future__ import annotations

from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    guildmaster_pool as pool,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.module_run import (
    run_module,
)
from ansible_collections.df12.buildlimits.plugins.module_utils.systemd_show import (
    optional_int,
)

DOCUMENTATION = r"""
---
module: guildmaster_info
short_description: Report a guildmaster pool's service state, capacity and holders
version_added: "0.1.0"
description:
  - Reads the guildmaster unit's state with C(systemctl show), the capacity
    its current invocation logged in the system journal with
    C(journalctl --system), the main process's argument vector from
    C(/proc), and the processes that hold the token device open from C(/proc).
  - Never opens the token device, because any read from it takes a token.
  - Fails when C(systemctl show) or C(journalctl) cannot be run successfully,
    so that an unreadable journal is never reported as a missing capacity.
  - Re-reads the unit after the journal and process reads when it has an
    invocation, so a capacity logged by an invocation, or an argument vector
    read from a main process, that has since been replaced is never reported
    as the running pool's. This narrows the race; it cannot make the
    observation atomic, because systemd may still replace the invocation after
    the last read.
  - Reading other users' descriptors needs root; without it, RV(holders) may be
    incomplete and RV(holders_complete) is false.
options:
  unit:
    description:
      - The guildmaster system unit.
    type: str
    default: guildmaster.service
  device:
    description:
      - The token device the daemon creates.
    type: path
    default: /dev/guild
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Read the pool's state
  df12.buildlimits.guildmaster_info:
  register: pool

- name: Require the configured capacity
  ansible.builtin.assert:
    that:
      - pool.active_state == 'active'
      - pool.logged_capacity == 2
"""

RETURN = r"""
active_state:
  description: The unit's C(ActiveState).
  returned: always
  type: str
sub_state:
  description: The unit's C(SubState).
  returned: always
  type: str
result:
  description: The unit's C(Result), such as C(success) or C(exit-code).
  returned: always
  type: str
exec_main_status:
  description: The exit status of the unit's last main process, or null.
  returned: always
  type: int
main_pid:
  description: The daemon's process identifier, or 0 when it is not running.
  returned: always
  type: int
invocation_id:
  description:
    - The unit's C(InvocationID) at the end of the observation, or an empty
      string when the unit has never started.
    - systemd assigns a new value for each start, so this names the invocation
      that RV(logged_capacity) belongs to.
  returned: always
  type: str
invocation_changed:
  description:
    - Whether the unit's C(InvocationID) differed between the first read and
      the read after the journal query.
    - When true, RV(logged_capacity) and RV(argv_capacity) are null even if the
      earlier invocation had supplied them.
  returned: always
  type: bool
logged_capacity:
  description:
    - The capacity the current invocation logged as C(token pool capacity N).
    - Optional corroboration of RV(argv_capacity). Null is normal for a pool
      that has run long enough for its start-up line to rotate out of the
      journal, and is not an error.
    - Null has three meanings - the unit has no invocation, the invocation's
      readable journal holds no such line, or the invocation changed during the
      observation. RV(invocation_id) and RV(invocation_changed) tell them apart.
  returned: always
  type: int
argv_capacity:
  description:
    - The capacity the main process was started with, which is the last
      C(--tokens) value in its argument vector, in either C(--tokens N) or
      C(--tokens=N) form.
    - Null when the unit is not active, has no invocation, changed invocation,
      or its vector could not establish a capacity. RV(argv_error) then says
      which.
  returned: always
  type: int
argv_error:
  description:
    - Why RV(argv_capacity) is null. Every null carries a reason, for example
      a unit that is not active or reports no C(InvocationID), a changed
      invocation, an unreadable or replaced main process, a command line
      without C(--tokens) or one the daemon would have rejected.
    - An empty string when RV(argv_capacity) is set.
  returned: always
  type: str
argv:
  description:
    - The main process's argument vector as read, program name first.
    - Empty when it was not read or was withheld.
  returned: always
  type: list
  elements: str
cuse_available:
  description: Whether C(/dev/cuse) exists, which the daemon needs to start.
  returned: always
  type: bool
device_present:
  description: Whether the token device exists.
  returned: always
  type: bool
holders:
  description: Process identifiers holding the token device open, ascending.
  returned: always
  type: list
  elements: int
holders_complete:
  description: Whether every process's descriptors could be read.
  returned: always
  type: bool
"""


def gather(module: AnsibleModule, proc_root: Path = Path("/proc")) -> dict[str, object]:
    """Collect the unit's state, logged capacity and device holders.

    Parameters
    ----------
    module : AnsibleModule
        The running module, which supplies parameters and runs commands.
    proc_root : Path
        The proc file system.

    Returns
    -------
    dict[str, object]
        The module's return values.

    Raises
    ------
    pool.QueryError
        If the unit or its journal cannot be read.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the query helpers.
    device = Path(module.params["device"])
    observation = pool.read_pool(module.run_command, module.params["unit"], proc_root)
    properties = observation.properties
    holders, complete = pool.device_holders(proc_root, device)
    return {
        "changed": False,
        "active_state": properties.get("ActiveState", ""),
        "sub_state": properties.get("SubState", ""),
        "result": properties.get("Result", ""),
        "exec_main_status": optional_int(properties.get("ExecMainStatus")),
        "main_pid": optional_int(properties.get("MainPID")) or 0,
        "invocation_id": properties.get("InvocationID", ""),
        "invocation_changed": observation.invocation_changed,
        "logged_capacity": observation.capacity,
        "argv_capacity": observation.argv_capacity,
        "argv_error": observation.argv_error,
        "argv": list(observation.argv),
        "cuse_available": Path("/dev/cuse").is_char_device(),
        "device_present": device.exists(),
        "holders": holders,
        "holders_complete": complete,
    }


def main() -> None:
    """Run the module."""
    module = AnsibleModule(
        argument_spec={
            "unit": {"type": "str", "default": "guildmaster.service"},
            "device": {"type": "path", "default": "/dev/guild"},
        },
        supports_check_mode=True,
    )
    run_module(module, gather)


if __name__ == "__main__":
    main()
