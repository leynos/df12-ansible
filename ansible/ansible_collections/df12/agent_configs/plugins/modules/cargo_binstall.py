#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
r"""Manage Rust command-line tools with cargo-binstall.

This Ansible module installs or removes Cargo packages through
``cargo binstall`` while preserving idempotence by reading
``cargo install --list``. Common options include ``name`` for the crate,
``version`` for an exact release, ``root`` for a custom install root, and
``state=absent`` to uninstall an existing tool.

Example playbook task::

    - name: Install cargo-nextest
      df12.agent_configs.cargo_binstall:
        name: cargo-nextest
        version: 0.9.100
        root: /opt/cargo-tools

Example ad-hoc call::

    ansible localhost -m df12.agent_configs.cargo_binstall \\
      -a "name=cargo-nextest version=0.9.100"
"""

from __future__ import annotations

import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as metadata,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_state as package_state,
)
from ansible_collections.df12.packaging.plugins.module_utils.binary_common import (
    resolve_binary as resolve_binary,
)
from ansible_collections.df12.packaging.plugins.module_utils.package_commands import (
    run as run,
)

DOCUMENTATION = r"""
---
module: cargo_binstall
short_description: Manage Cargo packages with cargo-binstall
version_added: "1.0.0"
description:
  - Install Cargo packages with C(cargo binstall) and remove them with C(cargo
    uninstall).
  - Installed versions are detected from C(cargo install --list).
options:
  name:
    description:
      - Cargo package name to manage.
    type: str
    required: true
  version:
    description:
      - Exact package version to install.
      - When omitted, any installed version satisfies C(state=present).
    type: str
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
      - Sets C(CARGO_INSTALL_ROOT) and is passed to C(cargo uninstall --root) when
        removing packages.
    type: path
  no_confirm:
    description:
      - Pass C(--no-confirm) to C(cargo binstall).
    type: bool
    default: true
  force:
    description:
      - Pass C(--force) to C(cargo binstall).
    type: bool
    default: false
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install an exact Cargo tool version
  df12.agent_configs.cargo_binstall:
    name: cargo-nextest
    version: 0.9.100
    root: /opt/cargo-tools

- name: Remove a Cargo tool
  df12.agent_configs.cargo_binstall:
    name: cargo-nextest
    state: absent
"""

RETURN = r"""
name:
  description: Package name that was managed.
  returned: always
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
  description: Package spec passed to C(cargo binstall).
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


class CargoBinstallParameters(typ.TypedDict):
    """Validated module parameters used to manage one Cargo package."""

    name: str
    version: str | None
    state: typ.Literal["present", "absent"]
    cargo_path: str
    root: str | None
    no_confirm: bool
    force: bool


def read_installed_version(
    module: AnsibleModule,
    cargo_bin: str,
    crate_name: str,
    env: dict[str, str],
) -> str | None:
    """Read an installed version while preserving the legacy registry-only view.

    Parameters
    ----------
    module : AnsibleModule
        Module providing Cargo execution and terminating failure reporting.
    cargo_bin : str
        Resolved Cargo executable.
    crate_name : str
        Package name selected from the installed-package listing.
    env : dict[str, str]
        Inherited-environment updates, including any custom Cargo install root.

    Returns
    -------
    str | None
        Registry package version, or none for absent or source-qualified entries.

    Notes
    -----
    The legacy module never recognized parenthesized Git or local source entries.
    Keep that boundary while packaging's richer module retains source metadata.
    Query failures retain the existing Ansible diagnostic and command evidence.
    """
    try:
        installed = metadata.read_installed_package(
            metadata.InstalledPackageQuery(module, cargo_bin, crate_name, env),
            command_runner=run,
        )
    except metadata.InstalledPackageQueryError as error:
        package_state.fail_installed_package_query(module, error)
        return None
    return (
        installed.version
        if installed is not None and installed.git_url is None
        else None
    )


def _read_legacy_package(
    query: metadata.InstalledPackageQuery,
) -> metadata.InstalledPackage | None:
    """Adapt the legacy version query for shared post-install verification.

    Returns
    -------
    metadata.InstalledPackage or None
        Shared metadata containing the registry version, or none when the
        package is outside the legacy query view.
    """
    version = read_installed_version(
        query.module, query.cargo_bin, query.crate_name, query.env
    )
    return metadata.InstalledPackage(version) if version is not None else None


def main() -> None:
    """Run the Ansible module."""
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str", "required": True},
            "version": {"type": "str", "required": False, "default": None},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "cargo_path": {"type": "str", "default": "cargo"},
            "root": {"type": "path", "required": False, "default": None},
            "no_confirm": {"type": "bool", "default": True},
            "force": {"type": "bool", "default": False},
        },
        supports_check_mode=True,
    )

    params = typ.cast("CargoBinstallParameters", module.params)
    try:
        cargo_bin = resolve_binary(params["cargo_path"])
    except ValueError as exc:
        module.fail_json(msg=str(exc))

    env: dict[str, str] = {}
    if params["root"]:
        env["CARGO_INSTALL_ROOT"] = params["root"]

    installed_version = read_installed_version(module, cargo_bin, params["name"], env)

    # Source options belong only to packaging's richer Ansible API.
    shared_params = typ.cast(
        "metadata.CargoBinstallParams",
        {**params, "git": None, "tag": None, "locked": False},
    )
    ctx = metadata.HandlerContext(
        module=module,
        params=shared_params,
        cargo_bin=cargo_bin,
        env=env,
        installed_version=installed_version,
    )
    if params["state"] == "absent":
        package_state.handle_absent(ctx, run)
    else:
        package_state.handle_present(
            ctx,
            metadata.PresentStateDependencies(
                command_runner=run,
                installed_package_reader=_read_legacy_package,
            ),
        )


if __name__ == "__main__":
    main()
