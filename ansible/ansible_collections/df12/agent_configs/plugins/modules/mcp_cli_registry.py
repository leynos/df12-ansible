#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage the operator-owned MCP CLI registry declaratively.

The module merges caller-managed servers into an existing registry without
discarding unrelated operator entries. It holds a shared advisory lock while it
validates, merges, and atomically writes the JSON document, so cooperating
playbook runs do not lose each other's changes. For example, invoke it with
``path``, ``lock_path``, and ``managed_servers`` to converge a private
``servers.json`` file; the Ansible ``DOCUMENTATION`` block describes the full
interface.
"""

from __future__ import annotations

import math
import time
import typing as typ
from pathlib import Path

from ansible_collections.df12.agent_configs.plugins.module_utils import (
    registry_document,
    registry_transaction,
    registry_types,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

DOCUMENTATION = r"""
---
module: mcp_cli_registry
short_description: Merge managed servers into an MCP CLI registry atomically
version_added: "1.0.0"
description:
  - Merge managed entries into an MCP CLI C(servers.json) registry.
  - Preserve unrelated top-level keys and server entries, while replacing
    managed server definitions wholesale.
  - Hold an advisory lock across the bounded read, validation, merge, and
    atomic replacement transaction so concurrent module invocations retain
    each other's changes.
  - The module never returns registry content. Use C(no_log: true) when the
    managed server definitions can contain credentials.
options:
  path:
    description: Registry JSON file to manage.
    type: path
    required: true
  lock_path:
    description: Advisory lock file used to serialize transactions for C(path).
    type: path
    required: true
  managed_servers:
    description: Mapping of server names to definitions owned by the caller.
    type: dict
    required: true
  max_bytes:
    description: Maximum existing registry size accepted before parsing.
    type: int
    default: 1048576
  mode:
    description: Octal mode applied to an updated registry.
    type: str
    default: "0600"
  lock_timeout:
    description: Seconds to wait for the registry lock, from 0 through 60.
    type: float
    default: 10
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Merge site-owned MCP CLI servers without exposing registry contents
  df12.agent_configs.mcp_cli_registry:
    path: "{{ ansible_env.HOME }}/.config/mcp/servers.json"
    lock_path: "{{ ansible_env.HOME }}/.config/mcp/servers.json.lock"
    managed_servers:
      deepwiki:
        url: https://mcp.deepwiki.com/mcp
    max_bytes: 1048576
    mode: "0600"
    lock_timeout: 10
  no_log: true
  diff: false
"""

RETURN = r"""
registry_state:
  description: Whether the registry existed before the transaction.
  returned: always
  type: str
  sample: existing
metrics:
  description: Fixed-label timing metadata without registry content or paths.
  returned: always
  type: dict
"""


def validate_transaction_parameters(
    params: cabc.Mapping[str, object], *, check_mode: bool
) -> registry_types.RegistryTransaction:
    """Validate plain parameter values and construct one registry transaction.

    Parameters
    ----------
    params : Mapping[str, object]
        Parameters supplying the paths, size limit, mode and lock timeout.
    check_mode : bool
        Whether the caller runs in Ansible check mode.

    Returns
    -------
    registry_types.RegistryTransaction
        Validated transaction inputs and runtime dependencies.

    Raises
    ------
    registry_types.RegistryError
        If the size limit, timeout or private file mode is invalid.
    """
    max_bytes = typ.cast("int", params["max_bytes"])
    timeout = typ.cast("float", params["lock_timeout"])
    if max_bytes < 0:
        error = "[invalid-max-bytes]"
        raise registry_types.RegistryError(error)
    if (
        not math.isfinite(timeout)
        or not 0 <= timeout <= registry_types.MAX_LOCK_TIMEOUT_SECONDS
    ):
        error = "[invalid-lock-timeout]"
        raise registry_types.RegistryError(error)
    return registry_types.RegistryTransaction(
        registry_path=Path(typ.cast("str", params["path"])),
        lock_path=Path(typ.cast("str", params["lock_path"])),
        max_bytes=max_bytes,
        mode=registry_document.parse_mode(typ.cast("str", params["mode"])),
        lock_timeout_seconds=timeout,
        timing=registry_types.LockTimingDependencies(time.monotonic, time.sleep),
        check_mode=check_mode,
    )


def main() -> None:
    """Run the MCP CLI registry module entrypoint."""
    from ansible.module_utils.basic import AnsibleModule

    module = AnsibleModule(
        argument_spec={
            "path": {"type": "path", "required": True},
            "lock_path": {"type": "path", "required": True},
            "managed_servers": {"type": "dict", "required": True, "no_log": True},
            "max_bytes": {"type": "int", "default": 1048576},
            "mode": {"type": "str", "default": "0600"},
            "lock_timeout": {"type": "float", "default": 10},
        },
        supports_check_mode=True,
    )
    try:
        transaction = validate_transaction_parameters(
            module.params, check_mode=module.check_mode
        )
        result = registry_transaction.update_registry(
            transaction, module.params["managed_servers"]
        )
    except registry_types.RegistryError as exc:
        module.fail_json(msg=f"mcp_cli registry transaction failed {exc}")
    module.exit_json(**result)


if __name__ == "__main__":
    main()
