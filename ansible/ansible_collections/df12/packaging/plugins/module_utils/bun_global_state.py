"""Converge Bun package state while keeping Ansible entry points thin.

Both Bun module entry points delegate their install, removal, and lifecycle
trust transaction here. Path and package metadata queries remain in the
existing shared Bun utilities; both adapters reuse the packaging-owned implementation.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common as _bun_common,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_paths as _bun_paths,
)

if typ.TYPE_CHECKING:
    import pathlib

    from ansible.module_utils.basic import AnsibleModule


class BunModuleParams(typ.TypedDict):
    """Typed parameters accepted by the Bun global module."""

    name: str
    spec: str | None
    version: str | None
    state: typ.Literal["present", "absent"]
    bun_path: str
    global_dir: str | None
    global_bin_dir: str | None
    ignore_scripts: bool
    trust_postinstall: bool


def ensure_absent(module: AnsibleModule, params: BunModuleParams) -> None:
    """Remove a Bun global package when it is installed.

    The function always terminates the module through ``exit_json`` or
    ``fail_json``; it reports ``changed=False`` when the package is already
    absent and only reports the removal command in check mode.

    Parameters
    ----------
    module : AnsibleModule
        The running module, used for check mode, command execution, and exit.
    params : BunModuleParams
        The validated module parameters, including ``name``, ``bun_path``,
        ``global_dir``, and ``global_bin_dir``.

    Notes
    -----
    Executable lookup is deferred until work is needed. A lookup failure raises
    ``ValueError``, which the module entry point translates into a failure.

    Examples
    --------
    ``main`` dispatches here for ``state: absent``; with ``name: tool``
    installed, the module runs ``bun remove -g tool`` and exits with
    ``changed=True`` and the removed ``previous_version``.
    """
    global_dir = _bun_paths.resolve_global_dir(params["global_dir"])
    global_bin_dir = _bun_paths.resolve_global_bin_dir(params["global_bin_dir"])
    bun_env = _bun_common.build_bun_env(global_dir, global_bin_dir)
    pkg_json = _bun_common.package_json_path(global_dir, params["name"])
    installed_version = _bun_common.read_installed_version(pkg_json)

    if installed_version is None:
        module.exit_json(
            changed=False,
            name=params["name"],
            state="absent",
            global_dir=global_dir,
            global_bin_dir=global_bin_dir,
        )

    bun_bin = _bun_common.resolve_binary(params["bun_path"])
    cmd = [bun_bin, "remove", "-g", params["name"]]

    if module.check_mode:
        module.exit_json(
            changed=True,
            name=params["name"],
            state="absent",
            global_dir=global_dir,
            global_bin_dir=global_bin_dir,
            cmd=cmd,
        )

    rc, stdout, stderr = _bun_common.run(module, cmd, env=bun_env)
    if rc != 0:
        module.fail_json(
            msg=f"Failed to remove Bun global package {params['name']}",
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=cmd,
        )

    module.exit_json(
        changed=True,
        name=params["name"],
        state="absent",
        previous_version=installed_version,
        global_dir=global_dir,
        global_bin_dir=global_bin_dir,
        cmd=cmd,
        stdout=stdout,
        stderr=stderr,
    )


@dataclasses.dataclass(frozen=True, slots=True)
class _PresentPlan:
    """What a ``state: present`` run must do, derived before anything runs."""

    name: str
    global_dir: str
    global_bin_dir: str
    env: dict[str, str]
    pkg_json: pathlib.Path
    installed_version: str | None
    target: str
    install_cmd: list[str]
    trust_cmd: list[str]
    needs_install: bool
    trust_needed: bool


def _install_target(params: BunModuleParams) -> str:
    """Return the install target: ``spec``, ``name@version`` or the bare name.

    Returns
    -------
    str
        The resolved Bun package installation target.
    """
    return _bun_common.package_install_target(
        params["name"], params["spec"], params["version"], separator="@"
    )


def _install_command(bun_bin: str, params: BunModuleParams, target: str) -> list[str]:
    """Return the ``bun install -g`` command for ``target``.

    Returns
    -------
    list[str]
        The Bun global-install argument vector.
    """
    cmd = [bun_bin, "install", "-g"]
    if params["ignore_scripts"]:
        cmd.append("--ignore-scripts")
    return [*cmd, target]


def _needs_install(
    installed_version: str | None,
    desired_version: str | None,
    spec: str | None,
    installed_target: str | None,
) -> bool:
    """Return whether the package is missing or at a different version.

    Returns
    -------
    bool
        Whether the current installation differs from the requested package
        state.
    """
    return (
        installed_version is None
        or (spec is not None and spec != installed_target)
        or (desired_version is not None and installed_version != desired_version)
    )


def _plan_present(params: BunModuleParams) -> _PresentPlan:
    """Resolve Bun paths and installed state into a plan, running no command.

    Returns
    -------
    _PresentPlan
        The commands required to converge the requested present state.
    """
    global_dir = _bun_paths.resolve_global_dir(params["global_dir"])
    global_bin_dir = _bun_paths.resolve_global_bin_dir(params["global_bin_dir"])
    pkg_json = _bun_common.package_json_path(global_dir, params["name"])
    installed_version = _bun_common.read_installed_version(pkg_json)
    target = _install_target(params)
    installed_target = (
        _bun_common.read_installed_target(global_dir, params["name"])
        if params["spec"] is not None
        else None
    )
    needs_install = _needs_install(
        installed_version, params["version"], params["spec"], installed_target
    )
    trust_needed = params[
        "trust_postinstall"
    ] and not _bun_common.is_trusted_dependency(global_dir, params["name"])
    bun_bin = (
        _bun_common.resolve_binary(params["bun_path"])
        if needs_install or trust_needed
        else ""
    )
    return _PresentPlan(
        name=params["name"],
        global_dir=global_dir,
        global_bin_dir=global_bin_dir,
        env=_bun_common.build_bun_env(global_dir, global_bin_dir),
        pkg_json=pkg_json,
        installed_version=installed_version,
        target=target,
        install_cmd=_install_command(bun_bin, params, target),
        trust_cmd=[bun_bin, "pm", "trust", params["name"]],
        needs_install=needs_install,
        trust_needed=trust_needed,
    )


def _unchanged_result(plan: _PresentPlan) -> dict[str, typ.Any]:
    """Return the exit payload for a package that needs no work.

    Returns
    -------
    dict[str, Any]
        The module result for an already-converged package.
    """
    return {
        "changed": False,
        "name": plan.name,
        "state": "present",
        "installed_version": plan.installed_version,
        "global_dir": plan.global_dir,
        "global_bin_dir": plan.global_bin_dir,
    }


def _changed_result(plan: _PresentPlan) -> dict[str, typ.Any]:
    """Return the payload keys shared by check mode and an applied change.

    Returns
    -------
    dict[str, Any]
        The module result after a package installation changes state.
    """
    return {
        "changed": True,
        "name": plan.name,
        "state": "present",
        "previous_version": plan.installed_version,
    }


def _planned_commands(plan: _PresentPlan) -> dict[str, typ.Any]:
    """Return the commands the plan would run, keyed as the module reports them.

    Returns
    -------
    dict[str, Any]
        The command descriptions planned for check mode.
    """
    commands: dict[str, typ.Any] = {}
    if plan.needs_install:
        commands["cmd"] = plan.install_cmd
    if plan.trust_needed:
        commands["trust_cmd"] = plan.trust_cmd
    return commands


def _check_mode_result(plan: _PresentPlan) -> dict[str, typ.Any]:
    """Return the check-mode payload: the planned change and its commands.

    Returns
    -------
    dict[str, Any]
        The module result describing the check-mode plan.
    """
    return {
        **_changed_result(plan),
        "target": plan.target,
        "global_dir": plan.global_dir,
        "global_bin_dir": plan.global_bin_dir,
        **_planned_commands(plan),
    }


def _run_install(module: AnsibleModule, plan: _PresentPlan) -> dict[str, typ.Any]:
    """Run the install when needed, failing the module on a non-zero exit.

    Returns
    -------
    dict[str, Any]
        The result of executing the Bun installation command.
    """
    if not plan.needs_install:
        return {}
    rc, stdout, stderr = _bun_common.run(module, plan.install_cmd, env=plan.env)
    if rc != 0:
        module.fail_json(
            msg=f"Failed to install Bun global package {plan.name}",
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=plan.install_cmd,
        )
    return {"cmd": plan.install_cmd, "stdout": stdout, "stderr": stderr}


def _run_trust(module: AnsibleModule, plan: _PresentPlan) -> dict[str, typ.Any]:
    """Run ``bun pm trust`` when needed, tolerating Bun's idempotent failure.

    Returns
    -------
    dict[str, Any]
        The result of trusting the installed package.
    """
    if not plan.trust_needed:
        return {}
    rc, stdout, stderr = _bun_common.run(
        module, plan.trust_cmd, env=plan.env, cwd=plan.global_dir
    )
    if rc != 0 and not _bun_common.trust_result_is_idempotent(stderr):
        module.fail_json(
            msg=f"Failed to trust Bun post-install scripts for package {plan.name}",
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=plan.trust_cmd,
        )
    return {
        "trust_cmd": plan.trust_cmd,
        "trust_stdout": stdout,
        "trust_stderr": stderr,
    }


def _applied_result(
    plan: _PresentPlan,
    install_report: dict[str, typ.Any],
    trust_report: dict[str, typ.Any],
) -> dict[str, typ.Any]:
    """Return the payload after the commands ran, re-reading the version.

    Returns
    -------
    dict[str, Any]
        The module result after applying the planned package changes.
    """
    return {
        **_changed_result(plan),
        "installed_version": _bun_common.read_installed_version(plan.pkg_json),
        "target": plan.target,
        "global_dir": plan.global_dir,
        "global_bin_dir": plan.global_bin_dir,
        **install_report,
        **trust_report,
    }


def ensure_present(module: AnsibleModule, params: BunModuleParams) -> None:
    """Install, update, or trust a Bun global package as requested.

    Install missing or mismatched packages and trust scripts when requested.
    Exit through ``exit_json`` or ``fail_json``.

    Parameters
    ----------
    module : AnsibleModule
        The running module, used for check mode, command execution, and exit.
    params : BunModuleParams
        The validated module parameters, including ``name``, ``spec``,
        ``version``, ``ignore_scripts``, and ``trust_postinstall``.

    Notes
    -----
    Executable lookup is deferred until work is needed. A lookup failure raises
    ``ValueError``, which the module entry point translates into a failure.

    Examples
    --------
    ``main`` dispatches here for ``state: present``; with ``name: tool`` and
    ``version: 1.2.3`` absent, the module runs ``bun install -g tool@1.2.3``
    and exits with ``changed=True``.
    """
    plan = _plan_present(params)
    if not plan.needs_install and not plan.trust_needed:
        module.exit_json(**_unchanged_result(plan))
    if module.check_mode:
        module.exit_json(**_check_mode_result(plan))
    install_report = _run_install(module, plan)
    trust_report = _run_trust(module, plan)
    module.exit_json(**_applied_result(plan, install_report, trust_report))
