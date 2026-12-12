#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Report whether a running systemd user manager holds a required group.

Adding an account to a group changes nothing for processes that are already
running, and a user manager passes its own groups to every service it starts.
This module answers, without changing anything, whether the account has the
group, whether the manager is running, and whether that running manager's
process credentials include the group. A role can then restart the manager
exactly when it is stale instead of on every run.

The decision reads the manager's ``/proc/<pid>/status`` entry, never the
account database alone: a stale account entry is not evidence that the running
manager is stale, and a correct account entry is not evidence that it is not.
The decision itself lives in :mod:`user_manager` so that a fixture can run it
against a scripted name service.
"""

from __future__ import annotations

from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.buildlimits.plugins.module_utils import user_manager
from ansible_collections.df12.buildlimits.plugins.module_utils.module_run import (
    run_module,
)

DOCUMENTATION = r"""
---
module: user_manager_info
short_description: Report a user manager's group credentials safely
version_added: "0.1.0"
description:
  - Resolves the account's user and group identifiers, whether the account
    holds the group, and whether logind keeps the account's manager running.
  - Reads the C(user@UID.service) unit's state and main process identifier from
    the system manager with C(systemctl show).
  - Reads the running manager's group credentials from
    C(/proc/<pid>/status) and reports whether they include the required group.
  - Reports the manager as stale only when the account holds the group, the
    manager is active or becoming active with a main process, and that
    process's credentials lack the group. A process that has already exited is
    reported as not running, not stale, so a vanished process cannot trigger a
    second restart.
  - Never changes state, and supports check mode.
options:
  user:
    description:
      - The account whose user manager is inspected.
    type: str
    required: true
  group:
    description:
      - The group the running manager must hold.
    type: str
    required: true
  unit:
    description:
      - The system unit that runs the manager. It is derived from the account's
        user identifier when empty.
    type: str
    default: ""
  proc_root:
    description:
      - The proc filesystem holding process status entries. Tests point it at
        a fixture tree.
    type: path
    default: /proc
  linger_root:
    description:
      - The directory holding one marker file per lingering account. Tests
        point it at a fixture tree.
    type: path
    default: /var/lib/systemd/linger
  runtime_root:
    description:
      - The directory holding one runtime directory per account, whose
        C(systemd/private) socket proves the manager answers. Tests point it
        at a fixture tree.
    type: path
    default: /run/user
  query_timeout:
    description:
      - The client-side bound, in seconds, for the C(systemctl show) query.
        A stalled query is killed at the bound and reported as a query error,
        so the caller's own readiness deadline remains the outer limit. Zero
        leaves the query unbounded.
    type: int
    default: 0
  deadline_epoch:
    description:
      - The caller's absolute deadline, in seconds since the epoch. The
        remaining time is recomputed before every query, so a retry that
        starts at or after the deadline is refused without running systemd.
        Zero disables the check.
    type: float
    default: 0
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Decide whether the owner's user manager needs a restart
  df12.buildlimits.user_manager_info:
    user: "{{ owner_user }}"
    group: guild
  register: manager

- name: Restart only a manager that predates the group grant
  ansible.builtin.systemd_service:
    name: "{{ manager.unit }}"
    state: restarted
  when: manager.stale
"""

RETURN = r"""
user:
  description: The account name.
  returned: always
  type: str
uid:
  description: The account's user identifier, or null when it does not exist.
  returned: always
  type: int
group:
  description: The required group name.
  returned: always
  type: str
gid:
  description: The required group's identifier, or null when it does not exist.
  returned: always
  type: int
user_exists:
  description: Whether the account exists.
  returned: always
  type: bool
group_exists:
  description: Whether the group exists.
  returned: always
  type: bool
account_member:
  description:
    - Whether the account holds the group as its primary or a supplementary
      group. This is account-database membership, not process credentials.
  returned: always
  type: bool
linger_enabled:
  description: Whether logind keeps the account's manager running without a session.
  returned: always
  type: bool
unit:
  description: The system unit that runs the account's manager.
  returned: always
  type: str
runtime_dir:
  description: The account's runtime directory, empty when it has no account.
  returned: always
  type: str
manager_active_state:
  description: The unit's C(ActiveState), empty when it could not be read.
  returned: always
  type: str
manager_sub_state:
  description: The unit's C(SubState), empty when it could not be read.
  returned: always
  type: str
manager_pid:
  description:
    - The main process identifier, or 0 when the manager is not running or its
      main process has already exited.
  returned: always
  type: int
manager_running:
  description:
    - Whether the unit is active or becoming active and has a live main
      process. A manager whose main process has already exited is not running.
  returned: always
  type: bool
manager_has_group:
  description:
    - Whether the running manager's process credentials include the group.
      False when no credentials could be read.
  returned: always
  type: bool
stale:
  description:
    - Whether the account holds the group but the running manager does not.
      True for an active or transitioning manager with a live main process.
  returned: always
  type: bool
"""


def gather(module: AnsibleModule) -> dict[str, object]:
    """Collect the account's and the running manager's group credentials.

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
    user_manager.QueryError
        If the unit's properties or the account's groups cannot be read.
    """  # ruff: ignore[docstring-extraneous-exception] - raised by the helper.
    return user_manager.inspect(
        user_manager.ManagerQuery(
            user=str(module.params["user"]),
            group=str(module.params["group"]),
            unit=str(module.params["unit"]),
            proc_root=Path(module.params["proc_root"]),
            linger_root=Path(module.params["linger_root"]),
            runtime_root=Path(module.params["runtime_root"]),
            run_command=module.run_command,
            limits=user_manager.ManagerLimits(
                query_timeout=int(module.params["query_timeout"]),
                deadline_epoch=float(module.params["deadline_epoch"]),
            ),
        )
    )


def main() -> None:
    """Run the module."""
    module = AnsibleModule(
        argument_spec={
            "user": {"type": "str", "required": True},
            "group": {"type": "str", "required": True},
            "unit": {"type": "str", "default": ""},
            "proc_root": {"type": "path", "default": "/proc"},
            "linger_root": {"type": "path", "default": "/var/lib/systemd/linger"},
            "runtime_root": {"type": "path", "default": "/run/user"},
            "query_timeout": {"type": "int", "default": 0},
            "deadline_epoch": {"type": "float", "default": 0},
        },
        supports_check_mode=True,
    )
    run_module(module, gather)


if __name__ == "__main__":
    main()
