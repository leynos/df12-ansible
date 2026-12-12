#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Python command-line tools installed with uv.

The uv_tool.py Ansible module creates, updates, or removes tools managed by
``uv tool`` while reporting the command it ran or would run in check mode. Use
it to keep user-level Python tooling repeatable with parameters such as
``name``, ``version``, ``spec``, ``python``, ``with_packages``,
``with_executables_from``, ``force``, and ``state``. The module resolves the
``uv`` executable, reads installed tool
versions from ``uv tool list``, and applies installs or removals from ``main``.

Example playbook task::

    - name: Install ruff with uv
      df12.agent_configs.uv_tool:
        name: ruff
        version: 0.14.0
        python: "3.12"
"""

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.agent_configs.plugins.module_utils import (
    agent_config_common as _agent_config_common,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    uv_package_state as _uv_package_state,
)
from ansible_collections.df12.packaging.plugins.module_utils.binary_common import (
    resolve_binary as resolve_binary,
)
from ansible_collections.df12.packaging.plugins.module_utils.uv_package_state import (
    UV_LIST_RE as UV_LIST_RE,
)
from ansible_collections.df12.packaging.plugins.module_utils.uv_package_state import (
    read_installed_tools as read_installed_tools,
)
from ansible_collections.df12.packaging.plugins.module_utils.uv_package_state import (
    run as run,
)

DOCUMENTATION = r"""
---
module: uv_tool
short_description: Manage uv-installed tools
version_added: "1.0.0"
description:
  - Install and remove tools managed by C(uv tool).
  - Installed versions are detected from C(uv tool list).
options:
  name:
    description:
      - Tool name to manage.
    type: str
    required: true
  version:
    description:
      - Exact package version to install when C(spec) is omitted.
      - When omitted, any installed version satisfies C(state=present).
    type: str
  spec:
    description:
      - Explicit package spec passed to C(uv tool install).
      - Overrides the spec derived from C(name) and C(version).
    type: str
  state:
    description:
      - Whether the tool should be installed or absent.
    type: str
    choices: [present, absent]
    default: present
  uv_path:
    description:
      - uv executable path or name to resolve on C(PATH).
    type: str
    default: uv
  python:
    description:
      - Python interpreter constraint passed with C(--python).
    type: str
  with_packages:
    description:
      - Extra packages passed with repeated C(--with) options.
    type: list
    elements: str
    default: []
  with_executables_from:
    description:
      - Packages passed with repeated C(--with-executables-from) options.
      - Use this when dependency package executables must be linked into the
        installed tool environment.
    type: list
    elements: str
    default: []
  force:
    description:
      - Pass C(--force) to C(uv tool install).
    type: bool
    default: false
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install an exact uv tool version
  df12.agent_configs.uv_tool:
    name: ruff
    version: 0.14.0
    python: '3.14'

- name: Install a uv tool from an explicit spec
  df12.agent_configs.uv_tool:
    name: my-tool
    spec: git+https://example.invalid/tools/my-tool
    with_packages:
      - requests

- name: Install ansible with ansible-core executables linked
  df12.agent_configs.uv_tool:
    name: ansible
    with_executables_from:
      - ansible-core,ansible-lint

- name: Remove a uv tool
  df12.agent_configs.uv_tool:
    name: ruff
    state: absent
"""

RETURN = r"""
name:
  description: Tool name that was managed.
  returned: always
  type: str
state:
  description: Final requested tool state.
  returned: always
  type: str
previous_version:
  description: Version detected before a change was made.
  returned: when changed and a previous version was installed
  type: str
installed_version:
  description: Version detected after installation, or the already-installed version.
  returned: when state == 'present'
  type: str
target:
  description: Package spec passed to C(uv tool install).
  returned: when state == 'present' and a change is needed
  type: str
cmd:
  description: Command executed or that would be executed in check mode.
  returned: when changed
  type: list
  elements: str
stdout:
  description: Command standard output.
  returned: when a command is executed
  type: str
stderr:
  description: Command standard error.
  returned: when a command is executed
  type: str
"""


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "version": {"type": "str", "required": False, "default": None},
            "spec": {"type": "str", "required": False, "default": None},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "uv_path": {"type": "str", "default": "uv"},
            "python": {"type": "str", "required": False, "default": None},
            "with_packages": {"type": "list", "elements": "str", "default": []},
            "with_executables_from": {
                "type": "list",
                "elements": "str",
                "default": [],
            },
            "force": {"type": "bool", "default": False},
        },
        supports_check_mode=True,
    )

    params = module.params
    try:
        uv_bin = resolve_binary(params["uv_path"])
    except ValueError as exc:
        _agent_config_common.log_operation(
            module,
            "uv_tool",
            action="resolve_failed",
            changed=False,
            error=str(exc),
            uv_path=params["uv_path"],
        )
        module.fail_json(msg=str(exc), uv_path=params["uv_path"])
    installed = _uv_package_state.read_installed_tools(module, uv_bin)
    installed_version = installed.get(params["name"])

    if params["state"] == "absent":
        _uv_package_state.ensure_absent(module, params, uv_bin, installed_version)
    else:
        _uv_package_state.ensure_present(module, params, uv_bin, installed_version)


if __name__ == "__main__":
    main()
