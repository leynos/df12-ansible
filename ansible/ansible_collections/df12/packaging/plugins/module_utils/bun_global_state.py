"""Converge Bun package state while keeping Ansible entry points thin.

Both Bun module entry points delegate their install, removal, and lifecycle
trust transaction here. Path and package metadata queries remain in the
existing shared Bun utilities; both adapters reuse the packaging-owned implementation.
"""

from __future__ import annotations

import dataclasses
import functools
import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common as _bun_common,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_manifest_state as _bun_manifest_state,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_paths as _bun_paths,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_trust as _bun_trust,
)
from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_trust_policy as _bun_trust_policy,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_global_report import (
    PresentPlan as _PresentPlan,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_global_report import (
    applied_result as _applied_result,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_global_report import (
    check_mode_result as _check_mode_result,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_global_report import (
    manifest_warning as _manifest_warning,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_global_report import (
    trust_fields as _trust_fields,
)
from ansible_collections.df12.packaging.plugins.module_utils.bun_global_report import (
    unchanged_result as _unchanged_result,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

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


def _asks_for_trust(verdict: _bun_trust.TrustVerdict | None) -> bool:
    """Return whether a requested trust is to be planned or run.

    Returns
    -------
    bool
        ``False`` without ``trust_postinstall``, and when nothing is asked for.
    """
    return verdict is not None and verdict.decision.asks_for_trust


def _planned_trust(
    global_dir: str, name: str, *, installs_first: bool
) -> _bun_trust.TrustVerdict:
    """Return the decision a plan starts from, where one can be made.

    Returns
    -------
    TrustVerdict
        What ``bun_trust.plan`` decided.

    Raises
    ------
    ValueError
        If the global manifest leaves it untold, naming the path and cause.
    """
    match _bun_trust.plan(global_dir, name, installs_first=installs_first):
        case _bun_manifest_state.Unread(cause=cause):
            raise ValueError(cause)
        case verdict:
            return verdict


def _plan_present(params: BunModuleParams) -> _PresentPlan:
    """Resolve Bun paths and installed state into a plan, running no command.

    A global manifest that cannot be read is a ``ValueError`` here, unlike in
    the trust decision: the run cannot compare ``spec`` or tell what is already
    trusted without it, and the module reports the path and the cause.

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
    bun_env = _bun_common.build_bun_env(global_dir, global_bin_dir)
    verdict = (
        _planned_trust(global_dir, params["name"], installs_first=needs_install)
        if params["trust_postinstall"]
        else None
    )
    bun_bin = (
        _bun_common.resolve_binary(params["bun_path"])
        if needs_install or _asks_for_trust(verdict)
        else ""
    )
    return _PresentPlan(
        name=params["name"],
        global_dir=global_dir,
        global_bin_dir=global_bin_dir,
        env=bun_env,
        pkg_json=pkg_json,
        installed_version=installed_version,
        target=target,
        install_cmd=_install_command(bun_bin, params, target),
        needs_install=needs_install,
        trust=_bun_trust.TrustRequest(
            name=params["name"],
            cmd=[bun_bin, "pm", "trust", params["name"]],
            env=bun_env,
            global_dir=global_dir,
        )
        if _asks_for_trust(verdict)
        else None,
        verdict=verdict,
    )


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


def _trust_after_install(
    plan: _PresentPlan,
    decide: cabc.Callable[[str, str], _bun_trust.TrustVerdict],
) -> _PresentPlan:
    """Make the decision a plan left until the install had written the package.

    Returns
    -------
    _PresentPlan
        The plan with its decision made, and no trust when none is asked for.
    """
    decided_later = _bun_trust_policy.TrustDecision.DECIDED_AFTER_INSTALL
    if plan.verdict is None or plan.verdict.decision is not decided_later:
        return plan
    verdict = decide(plan.global_dir, plan.name)
    trust = plan.trust if _asks_for_trust(verdict) else None
    return dataclasses.replace(plan, trust=trust, verdict=verdict)


def _run_trust(module: AnsibleModule, plan: _PresentPlan) -> dict[str, typ.Any]:
    """Run the trust the plan holds, failing the module when Bun does.

    Returns
    -------
    dict[str, Any]
        The trust command and its output, or nothing without a trust.
    """
    report: dict[str, typ.Any] = {}
    if plan.trust is not None:
        runner = functools.partial(_bun_common.run, module)
        try:
            report = _bun_trust.run(plan.trust, runner)
        except _bun_trust.TrustFailedError as exc:
            module.fail_json(
                msg=f"Failed to trust Bun post-install scripts for package {exc.name}",
                rc=exc.rc,
                stdout=exc.stdout,
                stderr=exc.stderr,
                cmd=exc.cmd,
            )
    return report


def _warn_of_manifests(module: AnsibleModule, plan: _PresentPlan) -> None:
    """Warn once of a manifest the decision could not make out."""
    warning = None if plan.verdict is None else _manifest_warning(plan.verdict.faults)
    if warning:
        module.warn(warning)


def ensure_present(module: AnsibleModule, params: BunModuleParams) -> None:
    """Install, update, or trust a Bun global package as requested.

    Install missing or mismatched packages and, when requested, trust the
    scripts of one that has any. Exit through ``exit_json`` or ``fail_json``.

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
    unchanged = not plan.needs_install and plan.trust is None
    if unchanged or module.check_mode:
        _warn_of_manifests(module, plan)
        report = _unchanged_result if unchanged else _check_mode_result
        module.exit_json(**report(plan), **_trust_fields(plan))
    install_report = _run_install(module, plan)
    plan = _trust_after_install(plan, _bun_trust.decide)
    _warn_of_manifests(module, plan)
    trust_report = _run_trust(module, plan)
    result = _applied_result(plan, install_report, trust_report)
    module.exit_json(**result, **_trust_fields(plan))
