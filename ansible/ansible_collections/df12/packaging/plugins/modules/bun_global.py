#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Manage Bun global packages for packaging tools playbooks.

The bun_global Ansible module installs, updates, and removes Bun global
packages while preserving idempotence through installed package metadata. Use
``name``, ``spec``, ``version``, ``state``, ``global_dir``, ``global_bin_dir``, and
``trust_postinstall`` to control the requested package, the Bun installation
paths, and selective post-install script trust.

Example task::

    - name: Install Biome with Bun
      df12.packaging.bun_global:
        name: '@biomejs/biome'
        version: 2.3.8
        state: present
"""

import typing as typ

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common,
    bun_global_batch,
    bun_global_state,
)

DOCUMENTATION = r"""
---
module: bun_global
short_description: Manage Bun global packages
version_added: "1.0.0"
description:
  - Install and remove Bun global packages with idempotence based on the
    installed package version.
  - Use C(packages) to manage several packages in one module run. Each entry
    is converged in order with the same decisions, commands and failure
    messages as a single-package run, and the first failure ends the run with
    the results of the packages before it.
options:
  name:
    description:
      - Package name to manage.
      - Scoped package names such as C(@scope/tool) are supported.
      - Required unless C(packages) is given.
    type: str
  packages:
    description:
      - Packages to manage in one run, each converged to C(state) with the
        shared C(bun_path), C(global_dir), C(global_bin_dir) and
        C(ignore_scripts) options.
      - Mutually exclusive with C(name), C(spec), C(version) and
        C(trust_postinstall).
      - Each name may appear once. A malformed vector fails before any package
        changes.
    type: list
    elements: dict
    suboptions:
      name:
        description:
          - Package name to manage.
        type: str
        required: true
      spec:
        description:
          - Explicit package specifier, as for the single-package option.
        type: str
      version:
        description:
          - Exact package version to install.
        type: str
      trust_postinstall:
        description:
          - Run C(bun pm trust) for this package after ensuring it is installed,
            as for the single-package option.
        type: bool
        default: false
      trust_postinstall_reason:
        description:
          - Why the package's post-install scripts are trusted.
          - Echoed in the package's result so the decision stays reviewable.
        type: str
      enabled:
        description:
          - Whether to manage this entry at all.
          - A disabled entry is reported as skipped and never touched, so a
            role can declare one inventory and switch parts off.
        type: bool
        default: true
  version:
    description:
      - Exact package version to install.
      - When omitted, any installed version satisfies C(state=present).
    type: str
  spec:
    description:
      - Explicit package specifier to pass to C(bun install -g).
      - Use this for git URLs or tarballs whose installed package name differs
        from the install target.
      - Mutually exclusive with C(version).
      - Re-applied when different from the target recorded in the global manifest.
    type: str
  state:
    description:
      - Whether the package should be installed or absent.
    type: str
    choices: [present, absent]
    default: present
  bun_path:
    description:
      - Bun executable path or name to resolve on C(PATH).
    type: str
    default: bun
  global_dir:
    description:
      - Bun global install directory.
      - Defaults to C(BUN_INSTALL_GLOBAL_DIR), then C(~/.bun/install/global).
    type: path
  global_bin_dir:
    description:
      - Bun global binary directory.
      - Defaults to C(BUN_INSTALL_BIN), then C(~/.bun/bin).
    type: path
  ignore_scripts:
    description:
      - Pass C(--ignore-scripts) when installing packages.
    type: bool
    default: false
  trust_postinstall:
    description:
      - Run C(bun pm trust) for this package after ensuring it is installed.
      - Use this only for packages whose post-install scripts should be trusted.
      - A package whose manifest declares no C(preinstall), C(install) or
        C(postinstall) script (an empty one is none), and has no
        C(binding.gyp), has nothing to trust, so no command runs and no change
        is reported. The C(prepare) scripts count as well for a git package,
        judged by the target Bun recorded, not by whether C(spec) is given,
        and whenever that target does not show where the package came from.
    type: bool
    default: false
author:
  - Leynos Project
"""

EXAMPLES = r"""
- name: Install an exact Bun package version
  df12.packaging.bun_global:
    name: '@scope/tool'
    version: 1.2.3
    ignore_scripts: true

- name: Install a package and trust its post-install scripts
  df12.packaging.bun_global:
    name: '@scope/tool'
    trust_postinstall: true

- name: Install several Bun packages in one run
  df12.packaging.bun_global:
    packages:
      - name: '@biomejs/biome'
      - name: '@scope/tool'
        trust_postinstall: true
        trust_postinstall_reason: Installs the command wrapper.
      - name: puppeteer
        enabled: false

- name: Remove a Bun global package
  df12.packaging.bun_global:
    name: '@scope/tool'
    state: absent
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
      described below (or C(skipped=true) for a disabled entry).
    - On failure, the entries for the packages that converged before it.
  returned: when C(packages) is given
  type: list
  elements: dict
failed_package:
  description: Name of the package whose convergence failed.
  returned: when C(packages) is given and a package failed
  type: str
state:
  description: Final requested package state.
  returned: always
  type: str
global_dir:
  description: Bun global install directory used for version detection.
  returned: always
  type: str
global_bin_dir:
  description: Bun global binary directory.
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
  description: Package spec passed to C(bun install -g).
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
trust_decision:
  description: >-
    Why C(bun pm trust) is or is not asked for. C(already_trusted) and
    C(no_scripts) ask for nothing. C(has_scripts) asks. C(could_not_tell) asks
    because a manifest, or the C(binding.gyp) beside it, gave no answer.
    C(decided_after_install) is the check mode answer for a package still to be
    installed. A path that cannot be looked up or read, or a manifest of the
    wrong shape, is also warned of.
  returned: when trust_postinstall is true and state is present
  type: str
  choices:
    - already_trusted
    - no_scripts
    - has_scripts
    - could_not_tell
    - decided_after_install
trust_cmd:
  description: >-
    Command executed, or that would be executed in check mode, to trust
    package scripts.
  returned: when trust_postinstall is true and trust is needed
  type: list
  elements: str
trust_stdout:
  description: Trust command standard output.
  returned: when a trust command is executed
  type: str
trust_stderr:
  description: Trust command standard error.
  returned: when a trust command is executed
  type: str
"""


def main() -> None:
    """Run the Ansible module.

    Build the module from its argument specification, with check mode
    supported, then dispatch on ``state``: ``absent`` goes to
    :func:`ensure_absent` and any other value to :func:`ensure_present`.
    Both handlers end the run through ``exit_json`` or ``fail_json``, so
    ``main`` does not return normally.

    Examples
    --------
    Ansible invokes ``main`` when a task names the module, for example
    ``df12.packaging.bun_global: {name: tool, version: 1.2.3}``.
    """
    module = AnsibleModule(
        argument_spec={
            "name": {"type": "str"},
            "packages": {
                "type": "list",
                "elements": "dict",
                "options": {
                    "name": {"type": "str", "required": True},
                    "spec": {"type": "str", "default": None},
                    "version": {"type": "str", "default": None},
                    "trust_postinstall": {"type": "bool", "default": False},
                    "trust_postinstall_reason": {"type": "str", "default": None},
                    "enabled": {"type": "bool", "default": True},
                },
                "mutually_exclusive": [["spec", "version"]],
            },
            "spec": {"type": "str", "required": False, "default": None},
            "version": {"type": "str", "required": False, "default": None},
            "state": {
                "type": "str",
                "choices": ["present", "absent"],
                "default": "present",
            },
            "bun_path": {"type": "str", "default": "bun"},
            "global_dir": {"type": "path", "required": False, "default": None},
            "global_bin_dir": {"type": "path", "required": False, "default": None},
            "ignore_scripts": {"type": "bool", "default": False},
            "trust_postinstall": {"type": "bool", "default": False},
        },
        mutually_exclusive=[
            ("spec", "version"),
            *bun_global_batch.mutually_exclusive_options(),
        ],
        required_one_of=[("name", "packages")],
        supports_check_mode=True,
    )

    if module.params["packages"] is not None:
        bun_global_batch.converge_packages(module, module.params)
        return

    params = typ.cast("bun_global_state.BunModuleParams", module.params)
    try:
        bun_common.validate_package_request(
            params["name"], params["spec"], params["version"]
        )
        if params["state"] == "absent":
            bun_global_state.ensure_absent(module, params)
        else:
            bun_global_state.ensure_present(module, params)
    except ValueError as exc:
        module.fail_json(msg=str(exc))


if __name__ == "__main__":
    main()
