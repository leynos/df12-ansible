#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
r"""Manage Rust command-line tools with cargo-binstall and Cargo Git installs.

This Ansible module installs or removes Cargo packages while preserving
idempotence by reading ``cargo install --list``. Crates.io packages use
``cargo binstall``; a ``git`` URL and ``tag`` use ``cargo install`` directly.
Common options include ``name`` for the crate, ``version`` for an exact
release, ``root`` for a custom install root, and ``state=absent`` to uninstall
an existing tool.

Example playbook task::

    - name: Install cargo-nextest
      df12.packaging.cargo_binstall:
        name: cargo-nextest
        version: 0.9.100
        root: /opt/cargo-tools

Example ad-hoc call::

    ansible localhost -m df12.packaging.cargo_binstall \
      -a "name=cargo-nextest version=0.9.100"

Example Git-tag install::

    - name: Install an MCP CLI release from its upstream repository
      df12.packaging.cargo_binstall:
        name: mcp
        git: https://github.com/avelino/mcp.git
        tag: v0.6.2
        locked: true
        force: true
"""

import functools
import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.packaging.plugins.module_utils import (
    batch_converge,
    cargo_binstall_batch,
    cargo_package_metadata,
    cargo_package_state,
)
from ansible_collections.df12.packaging.plugins.module_utils.package_commands import (
    resolve_binary as resolve_binary,
)
from ansible_collections.df12.packaging.plugins.module_utils.package_commands import (
    run as run,
)

DOCUMENTATION = r"""
---
module: cargo_binstall
short_description: Manage Cargo packages with cargo-binstall or Cargo Git installs
version_added: "1.0.0"
description:
  - Install crates.io packages with C(cargo binstall), Git packages with
    C(cargo install --git), and remove packages with C(cargo uninstall).
  - Installed versions are detected from C(cargo install --list).
  - Use C(crates) or C(names) to manage several packages in one module run.
    Each entry is converged in order with the same decisions, commands and
    failure messages as a single-package run, and the first failure ends the
    run with the results of the packages before it.
options:
  name:
    description:
      - Cargo package name to manage.
      - Required unless C(crates) or C(names) is given.
    type: str
  names:
    description:
      - Package names to manage in one run, each converged to C(state) with
        no per-package options. Shorthand for C(crates) entries that carry
        only a name.
      - Mutually exclusive with C(name), C(crates) and the per-package options.
    type: list
    elements: str
  crates:
    description:
      - Packages to manage in one run, each converged to C(state) with the
        shared C(cargo_path), C(root) and C(no_confirm) options.
      - Mutually exclusive with C(name), C(names) and the per-package options.
      - Each name may appear once. A malformed vector fails before any package
        changes.
    type: list
    elements: dict
    suboptions:
      name:
        description:
          - Cargo package name to manage.
        type: str
        required: true
      version:
        description:
          - Exact package version to install. Exclusive with O(crates[].git).
        type: str
      git:
        description:
          - Git repository URL to install from. Requires O(crates[].tag).
        type: str
      tag:
        description:
          - Git tag to install. Requires O(crates[].git).
        type: str
      locked:
        description:
          - Pass C(--locked) to C(cargo install) for Git installs.
        type: bool
        default: false
      force:
        description:
          - Pass C(--force) to Cargo's install command.
        type: bool
        default: false
  version:
    description:
      - Exact package version to install.
      - When omitted, any installed version satisfies C(state=present).
    type: str
  git:
    description:
      - Git repository URL to install with C(cargo install --git).
      - Requires O(tag) and is mutually exclusive with O(version).
    type: str
  tag:
    description:
      - Git tag to install with C(cargo install --tag).
      - Requires O(git).
    type: str
  locked:
    description:
      - Pass C(--locked) to C(cargo install) for Git installs.
    type: bool
    default: false
  state:
    description:
      - Whether the package should be installed or absent.
    type: str
    choices: [present, absent]
    default: present
  cargo_path:
    description:
      - Cargo executable path or name to resolve on C(PATH).
    type: str
    default: cargo
  root:
    description:
      - Cargo install root.
      - Sets C(CARGO_INSTALL_ROOT) and is passed to C(cargo uninstall --root)
        when removing packages.
    type: path
  no_confirm:
    description:
      - Pass C(--no-confirm) to C(cargo binstall).
    type: bool
    default: true
  force:
    description:
      - Pass C(--force) to Cargo's install command.
    type: bool
    default: false
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install an exact Cargo tool version
  df12.packaging.cargo_binstall:
    name: cargo-nextest
    version: 0.9.100
    root: /opt/cargo-tools

- name: Install several Cargo tools in one run
  df12.packaging.cargo_binstall:
    names:
      - cargo-nextest
      - eza

- name: Remove a Cargo tool
  df12.packaging.cargo_binstall:
    name: cargo-nextest
    state: absent

- name: Install an exact Git tag with Cargo
  df12.packaging.cargo_binstall:
    name: mcp
    git: https://github.com/avelino/mcp.git
    tag: v0.6.2
    locked: true
    force: true
"""

RETURN = r"""
name:
  description: Package name that was managed.
  returned: when C(name) is given
  type: str
changed:
  description: Whether any package changed.
  returned: always
  type: bool
results:
  description:
    - One entry per requested package, in request order, each with the fields
      described below.
    - On failure, the entries for the packages that converged before it.
  returned: when C(crates) or C(names) is given
  type: list
  elements: dict
failed_crate:
  description: Name of the package whose convergence failed.
  returned: when C(crates) or C(names) is given and a package failed
  type: str
state:
  description: Final requested package state.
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
  description: Package name passed to Cargo.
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


def _argument_spec() -> dict[str, dict[str, object]]:
    """Return the Ansible argument specification for the module.

    Returns
    -------
    dict[str, dict[str, object]]
        The Ansible argument specification for the module.
    """
    return {
        "name": {"type": "str"},
        "names": {"type": "list", "elements": "str"},
        "crates": {
            "type": "list",
            "elements": "dict",
            "options": {
                "name": {"type": "str", "required": True},
                "version": {"type": "str", "default": None},
                "git": {"type": "str", "default": None},
                "tag": {"type": "str", "default": None},
                "locked": {"type": "bool", "default": False},
                "force": {"type": "bool", "default": False},
            },
            "mutually_exclusive": [["version", "git"]],
            "required_together": [["git", "tag"]],
        },
        "version": {"type": "str", "required": False, "default": None},
        "git": {"type": "str", "required": False, "default": None},
        "tag": {"type": "str", "required": False, "default": None},
        "locked": {"type": "bool", "default": False},
        "state": {
            "type": "str",
            "choices": ["present", "absent"],
            "default": "present",
        },
        "cargo_path": {"type": "str", "default": "cargo"},
        "root": {"type": "path", "required": False, "default": None},
        "no_confirm": {"type": "bool", "default": True},
        "force": {"type": "bool", "default": False},
    }


def _converge_crate(
    module: AnsibleModule,
    params: cargo_package_metadata.CargoBinstallParams,
    cargo_bin: str,
    env: dict[str, str],
) -> None:
    """Converge one Cargo package, ending in ``exit_json`` or ``fail_json``."""
    query = cargo_package_metadata.InstalledPackageQuery(
        module=module,
        cargo_bin=cargo_bin,
        crate_name=params["name"],
        env=env,
    )
    try:
        installed_package = cargo_package_metadata.read_installed_package(
            query, command_runner=run
        )
    except cargo_package_metadata.InstalledPackageQueryError as error:
        cargo_package_state.fail_installed_package_query(module, error)
        return

    ctx = cargo_package_metadata.HandlerContext(
        module=module,
        params=params,
        cargo_bin=cargo_bin,
        env=env,
        installed_version=installed_package.version if installed_package else None,
        installed_git_url=installed_package.git_url if installed_package else None,
        installed_git_tag=installed_package.git_tag if installed_package else None,
    )
    if params["state"] == "absent":
        cargo_package_state.handle_absent(ctx, run)
    else:
        cargo_package_state.handle_present(
            ctx,
            cargo_package_metadata.PresentStateDependencies(
                command_runner=run,
                installed_package_reader=functools.partial(
                    cargo_package_metadata.read_installed_package, command_runner=run
                ),
            ),
        )


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec=_argument_spec(),
        mutually_exclusive=[
            ["version", "git"],
            *cargo_binstall_batch.mutually_exclusive_options(),
        ],
        required_together=[["git", "tag"]],
        required_one_of=[["name", "names", "crates"]],
        supports_check_mode=True,
    )

    params = typ.cast("cargo_package_metadata.CargoBinstallParams", module.params)
    cargo_bin = resolve_binary(module, params["cargo_path"])

    env: dict[str, str] = {}
    if params["root"]:
        env["CARGO_INSTALL_ROOT"] = params["root"]

    if batch_converge.has_vector(module.params, "crates", "names"):
        cargo_binstall_batch.converge_crates(
            module,
            typ.cast("dict[str, typ.Any]", module.params),
            lambda request: _converge_crate(
                module,
                typ.cast("cargo_package_metadata.CargoBinstallParams", request),
                cargo_bin,
                env,
            ),
        )
        return
    _converge_crate(module, params, cargo_bin, env)


if __name__ == "__main__":
    main()
