#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Python command-line tools installed with uv.

The uv_tool.py Ansible module creates, updates, or removes tools managed by
``uv tool`` while reporting the command it ran or would run in check mode. Use
it to keep user-level Python tooling repeatable with parameters such as
``name``, ``version``, ``spec``, ``python``, ``with_packages``,
``with_executables_from``, ``force``, ``reinstall``, and ``state``. The module
resolves the ``uv`` executable, reads installed tool versions from
``uv tool list``, and applies installs or removals from ``main``.

Pass ``tools`` instead of ``name`` to converge a vector of tools in one run:
decisions come from one inventory snapshot and the result carries one entry per tool.

Example playbook task::

    - name: Install ruff with uv
      df12.packaging.uv_tool:
        name: ruff
        version: 0.14.0
        python: "3.12"
"""

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.packaging.plugins.module_utils import (
    batch_converge,
    uv_package_state,
    uv_tool_batch,
)

DOCUMENTATION = r"""
---
module: uv_tool
short_description: Manage uv-installed tools
version_added: "1.0.0"
description:
  - Install and remove tools managed by C(uv tool).
  - Installed versions are detected from C(uv tool list).
  - Use C(tools) to manage several tools in one module run. Decisions come
    from one inventory snapshot taken before the first tool; each tool owns its
    own inventory entry, so installing one does not change the decision for
    another. Each tool is converged in order with the same commands as a
    single-tool run (confirmation reads after a change still happen), and the
    first failure ends the run with the results of the tools that already
    converged.
options:
  name:
    description:
      - Tool name to manage.
      - Required unless C(tools) is given.
    type: str
  names:
    description:
      - Tool names to manage in one run, each converged to C(state) with no
        further options. Shorthand for C(tools) entries that carry only a name.
      - Mutually exclusive with C(name), C(tools) and the per-tool options.
    type: list
    elements: str
  tools:
    description:
      - Tools to manage in one run, each converged to C(state).
      - Mutually exclusive with C(name), C(names) and the per-tool options.
      - Each name may appear once. A malformed vector fails before any tool
        changes.
    type: list
    elements: dict
    suboptions:
      name:
        description:
          - Tool name to manage.
        type: str
        required: true
      version:
        description:
          - Exact package version to install when C(spec) is omitted.
        type: str
      spec:
        description:
          - Explicit package spec passed to C(uv tool install).
        type: str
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
        type: list
        elements: str
        default: []
      force:
        description:
          - Pass C(--force) to C(uv tool install).
        type: bool
        default: false
      reinstall:
        description:
          - Run C(uv tool install --force --reinstall) even when installed.
        type: bool
        default: false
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
  reinstall:
    description:
      - Run C(uv tool install --force --reinstall) even when the tool is
        already installed, so the install replaces the existing environment
        in place.
      - Use this when the caller has decided, from evidence the module cannot
        see such as the C(uv-receipt.toml) source revision, that the installed
        tool is not the wanted one. The module does not inspect the receipt
        itself; without C(reinstall) an installed tool whose version matches
        is left unchanged whatever its source.
      - The install is not preceded by a separate uninstall, but the tool's
        executable is not guaranteed to stay available while it is
        replaced. uv can remove the existing executables, or the whole tool
        environment, before it writes the new ones.
    type: bool
    default: false
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install an exact uv tool version
  df12.packaging.uv_tool:
    name: ruff
    version: 0.14.0
    python: '3.14'

- name: Install a uv tool from an explicit spec
  df12.packaging.uv_tool:
    name: my-tool
    spec: git+https://example.invalid/tools/my-tool
    with_packages:
      - requests

- name: Replace a tool whose recorded source is out of date
  df12.packaging.uv_tool:
    name: my-tool
    spec: "my-tool @ git+https://example.invalid/tools/my-tool@0123456789abcdef0123456789abcdef01234567"
    reinstall: true

- name: Install ansible with ansible-core executables linked
  df12.packaging.uv_tool:
    name: ansible
    with_executables_from:
      - ansible-core,ansible-lint

- name: Install several uv tools in one run
  df12.packaging.uv_tool:
    tools:
      - name: ruff
      - name: ansible
        with_executables_from:
          - ansible-core,ansible-lint
      - name: molecule
        with_packages:
          - molecule-plugins[podman]

- name: Remove several uv tools by name
  df12.packaging.uv_tool:
    state: absent
    names:
      - nixie
      - lading

- name: Remove a uv tool
  df12.packaging.uv_tool:
    name: ruff
    state: absent
"""

RETURN = r"""
name:
  description: Tool name that was managed.
  returned: when C(name) is given
  type: str
changed:
  description: Whether any tool changed.
  returned: always
  type: bool
results:
  description:
    - One entry per requested tool, in request order, each with the fields
      described below.
    - On failure, the entries for the tools that converged before the failure.
  returned: when C(tools) or C(names) is given
  type: list
  elements: dict
failed_tool:
  description: Name of the tool whose convergence failed.
  returned: when C(tools) or C(names) is given and a tool failed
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
    """Validate arguments and converge the requested uv tool state."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str"},
            "names": {"type": "list", "elements": "str"},
            "tools": {
                "type": "list",
                "elements": "dict",
                "options": {
                    "name": {"type": "str", "required": True},
                    "version": {"type": "str", "default": None},
                    "spec": {"type": "str", "default": None},
                    "python": {"type": "str", "default": None},
                    "with_packages": {"type": "list", "elements": "str", "default": []},
                    "with_executables_from": {
                        "type": "list",
                        "elements": "str",
                        "default": [],
                    },
                    "force": {"type": "bool", "default": False},
                    "reinstall": {"type": "bool", "default": False},
                },
            },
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
            "reinstall": {"type": "bool", "default": False},
        },
        required_one_of=[["name", "names", "tools"]],
        mutually_exclusive=uv_tool_batch.mutually_exclusive_options(),
        supports_check_mode=True,
    )

    params = module.params
    uv_bin = uv_package_state.resolve_binary(module, params["uv_path"])
    if batch_converge.has_vector(params, "tools", "names"):
        uv_tool_batch.converge_tools(module, params, uv_bin)
        return
    installed = uv_package_state.read_installed_tools(module, uv_bin)
    installed_version = installed.get(params["name"])

    if params["state"] == "absent":
        uv_package_state.ensure_absent(module, params, uv_bin, installed_version)
    else:
        uv_package_state.ensure_present(module, params, uv_bin, installed_version)


if __name__ == "__main__":
    main()
