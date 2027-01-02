#!/usr/bin/python
# Copyright: (c) 2026, Leynos
# ISC License (see LICENSE in the collection root)
"""Plan, switch and retire the admission package's side-by-side releases."""

from __future__ import annotations

import typing as typ
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_layout as layouts,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_legacy as legacies,
)
from ansible_collections.df12.buildlimits.plugins.module_utils import (
    release_processes as processes,
)

DOCUMENTATION = r"""
---
module: admission_release
short_description: Switch between side-by-side installs of the admission package
version_added: "0.1.0"
description:
  - Each release is a commit built for one Python version, installed by uv into
    its own directory. The public links go through one C(current) link, so
    changing release is a single rename and no command goes missing.
  - This module decides and moves links; it never runs uv. Build the release it
    names with the tool and bin directories it returns, then switch.
options:
  state:
    description:
      - C(planned) reports what is active and what would change.
      - C(prepared) removes the damaged remains of a release before it is built.
      - C(switched) makes the release called O(name) active.
      - C(retired) removes releases, and the older tool environment, that
        nothing leads into or runs from, keeping the current and previous ones.
    type: str
    required: true
    choices: [planned, prepared, switched, retired]
  releases_dir:
    description: The directory holding the releases.
    type: path
    required: true
  bin_dir:
    description: The directory of public links.
    type: path
    required: true
  legacy_dir:
    description: The tool environment an earlier C(uv tool install) made.
    type: path
  repository:
    description: The Git repository of the wanted build.
    type: str
  rev:
    description: The full commit of the wanted build.
    type: str
  python:
    description: The Python version of the wanted build, as major.minor.
    type: str
  required:
    description: Console scripts the release must provide.
    type: list
    elements: str
    default: []
  name:
    description: The release to prepare or switch to, as returned by C(planned).
    type: str
  keep_failure:
    description:
      - What building the legacy environment's commit reported, if it failed.
    type: str
author:
  - Leynos
"""

EXAMPLES = r"""
- name: Decide what to do
  df12.buildlimits.admission_release:
    state: planned
    releases_dir: /home/me/.local/share/buildlimits-releases
    bin_dir: /home/me/.local/bin
    repository: https://github.com/leynos/buildlimits
    rev: "{{ admission_package_rev }}"
    python: "3.14"
  register: plan
"""

RETURN = r"""
current:
  description: Whether the wanted build is active with every link in place.
  returned: when O(state=planned)
  type: bool
release:
  description: The release directory name to switch to.
  returned: when O(state=planned)
  type: str
build:
  description: Whether that release has to be built.
  returned: when O(state=planned)
  type: bool
tool_dir:
  description: The C(UV_TOOL_DIR) to build the release with.
  returned: when O(state=planned)
  type: str
private_bin_dir:
  description: The C(UV_TOOL_BIN_DIR) to build the release with.
  returned: when O(state=planned)
  type: str
active_matches:
  description: Whether the one active install's receipt names the wanted build.
  returned: when O(state=planned)
  type: bool
keep:
  description:
    - The release to build so that the commit of the legacy environment stays
      available for a rollback, or null.
  returned: when O(state=planned)
  type: dict
removed:
  description: The directories removed, or that would be in check mode.
  returned: when O(state=retired)
  type: list
  elements: str
"""


def report_outside(
    module: AnsibleModule, layout: layouts.Layout, wanted: layouts.Wanted
) -> None:
    """Warn of an install the links run that this role will never remove."""
    for environment in layouts.outside(layout, wanted):
        module.warn(
            f"the links lead into {environment}, outside admission_releases_dir; "
            "it is left in place for the operator to remove"
        )


def require_release_name(module: AnsibleModule, name: str) -> None:
    """Fail unless *name* is a name this module gives to a release."""
    if not layouts.RELEASE_NAME.fullmatch(name):
        module.fail_json(msg=f"{name!r} is not the name of a release")


def planned(
    module: AnsibleModule, layout: layouts.Layout, wanted: layouts.Wanted
) -> dict[str, typ.Any]:
    """Report the active install and the release to move to.

    Returns
    -------
    dict[str, Any]
        The module result; nothing is changed.
    """
    report_outside(module, layout, wanted)
    current = layouts.is_current(layout, wanted)
    active = layouts.active_release(layout)
    if current:
        name, build = typ.cast("str", active), False
    else:
        name, build = layouts.choose(layout, wanted, processes.scanner())
    return {
        "changed": False,
        "current": current,
        "release": name,
        "build": build,
        "tool_dir": str(layout.tool_dir(name)),
        "private_bin_dir": str(layout.releases / name / "bin"),
        "active_matches": layouts.active_matches(layout, wanted),
        "keep": legacies.plan(layout, wanted, name, processes.scanner()),
    }


def prepared(
    module: AnsibleModule, layout: layouts.Layout, name: str
) -> dict[str, typ.Any]:
    """Remove what is left of an earlier, incomplete build of *name*.

    Returns
    -------
    dict[str, Any]
        The module result.
    """
    require_release_name(module, name)
    path = layout.releases / name
    held = layout.led_into() | {layout.pointed_release(layouts.PREVIOUS)}
    if name in held or processes.scanner()(path):
        module.fail_json(msg=f"refusing to rebuild {path}: it is in use")
    if module.check_mode:
        return {"changed": path.exists()}
    return {"changed": layouts.discard(layout, name)}


def switched(
    module: AnsibleModule, layout: layouts.Layout, wanted: layouts.Wanted, name: str
) -> dict[str, typ.Any]:
    """Make the release called *name* active, unless it already is.

    Returns
    -------
    dict[str, Any]
        The module result.
    """
    require_release_name(module, name)
    if layouts.is_current(layout, wanted):
        return {"changed": False}
    if not module.check_mode:
        report_outside(module, layout, wanted)
        failure = module.params.get("keep_failure") or ""
        if warning := legacies.record(layout, wanted, failure):
            module.warn(warning)
        layouts.switch(layout, wanted, name)
        if warning := layouts.shebang_warning(layout, name):
            module.warn(warning)
    return {"changed": True}


def retired(module: AnsibleModule, layout: layouts.Layout) -> dict[str, typ.Any]:
    """Remove the installs that nothing uses any more.

    Returns
    -------
    dict[str, Any]
        The module result.
    """
    paths = layouts.retirable(layout, processes.scanner())
    if not module.check_mode:
        for path in paths:
            layouts.remove(path)
    return {"changed": bool(paths), "removed": [str(path) for path in paths]}


def run(module: AnsibleModule) -> dict[str, typ.Any]:
    """Carry out the requested step.

    Returns
    -------
    dict[str, Any]
        The module result.
    """
    params = module.params
    legacy = params["legacy_dir"]
    layout = layouts.Layout(
        Path(params["releases_dir"]),
        Path(params["bin_dir"]),
        Path(legacy) if legacy else None,
    )
    state = params["state"]
    if state == "retired":
        return retired(module, layout)
    if state == "prepared":
        return prepared(module, layout, params["name"])
    wanted = layouts.Wanted(
        params["repository"],
        params["rev"],
        params["python"],
        tuple(params["required"]),
    )
    if state == "planned":
        return planned(module, layout, wanted)
    return switched(module, layout, wanted, params["name"])


def main() -> None:
    """Run the module."""
    build = ["repository", "rev", "python"]
    module = AnsibleModule(
        argument_spec={
            "state": {
                "type": "str",
                "required": True,
                "choices": ["planned", "prepared", "switched", "retired"],
            },
            "releases_dir": {"type": "path", "required": True},
            "bin_dir": {"type": "path", "required": True},
            "legacy_dir": {"type": "path"},
            "repository": {"type": "str"},
            "rev": {"type": "str"},
            "python": {"type": "str"},
            "required": {"type": "list", "elements": "str", "default": []},
            "name": {"type": "str"},
            "keep_failure": {"type": "str"},
        },
        required_if=[
            ("state", "planned", build),
            ("state", "switched", [*build, "name"]),
            ("state", "prepared", ["name"]),
        ],
        supports_check_mode=True,
    )
    try:
        result = run(module)
    except (OSError, layouts.ReleaseError) as error:
        module.fail_json(msg=str(error))
    module.exit_json(**result)


if __name__ == "__main__":
    main()
