"""Hold the plan of a ``state: present`` run, and report it.

The payloads here are what both Bun module entry points return.
"""

from __future__ import annotations

import dataclasses
import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    bun_common as _bun_common,
)

if typ.TYPE_CHECKING:
    import pathlib

    from ansible_collections.df12.packaging.plugins.module_utils import (
        bun_manifest_state as _bun_manifest_state,
    )
    from ansible_collections.df12.packaging.plugins.module_utils import (
        bun_trust as _bun_trust,
    )


@dataclasses.dataclass(frozen=True, slots=True)
class PresentPlan:
    """What a ``state: present`` run must do, derived before anything runs.

    Attributes
    ----------
    name : str
        Package name.
    global_dir : str
        Bun global installation directory.
    global_bin_dir : str
        Bun global binary directory.
    env : dict[str, str]
        Environment the Bun commands run with.
    pkg_json : pathlib.Path
        The installed package's manifest.
    installed_version : str | None
        Version found while planning, ``None`` when the package is absent.
    target : str
        What ``bun install -g`` is asked for.
    install_cmd : list[str]
        The install command, run only when ``needs_install`` is true.
    needs_install : bool
        Whether the package is missing or differs from the request.
    trust : TrustRequest | None
        The trust to run, ``None`` when none is to run.
    verdict : TrustVerdict | None
        The trust decision, ``None`` without ``trust_postinstall``.
    """

    name: str
    global_dir: str
    global_bin_dir: str
    env: dict[str, str]
    pkg_json: pathlib.Path
    installed_version: str | None
    target: str
    install_cmd: list[str]
    needs_install: bool
    trust: _bun_trust.TrustRequest | None
    verdict: _bun_trust.TrustVerdict | None


def trust_fields(plan: PresentPlan) -> dict[str, str]:
    """Return why trust is or is not asked for, when it was requested.

    Parameters
    ----------
    plan : PresentPlan
        The plan of the run.

    Returns
    -------
    dict[str, str]
        ``trust_decision``, or nothing without ``trust_postinstall``.
    """
    if plan.verdict is None:
        return {}
    return {"trust_decision": plan.verdict.decision.value}


def manifest_warning(
    faults: tuple[_bun_manifest_state.Unread, ...],
) -> str | None:
    """Name each manifest that could not be made out, never its contents.

    Parameters
    ----------
    faults : tuple[Unread, ...]
        The manifests at fault in the trust decision.

    Returns
    -------
    str | None
        One warning for them all, or ``None`` without a fault.
    """
    if not faults:
        return None
    named = "; ".join(f"{fault.path} {fault.problem}" for fault in faults)
    return f"Bun manifest not understood: {named}"


def unchanged_result(plan: PresentPlan) -> dict[str, typ.Any]:
    """Return the exit payload for a package that needs no work.

    Parameters
    ----------
    plan : PresentPlan
        The plan of the run.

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


def _changed_result(plan: PresentPlan) -> dict[str, typ.Any]:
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


def _planned_commands(plan: PresentPlan) -> dict[str, typ.Any]:
    """Return the commands the plan would run, keyed as the module reports them.

    Returns
    -------
    dict[str, Any]
        The command descriptions planned for check mode.
    """
    commands: dict[str, typ.Any] = {}
    if plan.needs_install:
        commands["cmd"] = plan.install_cmd
    if plan.trust:
        commands["trust_cmd"] = plan.trust.cmd
    return commands


def check_mode_result(plan: PresentPlan) -> dict[str, typ.Any]:
    """Return the check-mode payload: the planned change and its commands.

    Parameters
    ----------
    plan : PresentPlan
        The plan of the run.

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


def applied_result(
    plan: PresentPlan,
    install_report: dict[str, typ.Any],
    trust_report: dict[str, typ.Any],
) -> dict[str, typ.Any]:
    """Return the payload after the commands ran, re-reading the version.

    Parameters
    ----------
    plan : PresentPlan
        The plan of the run.
    install_report : dict[str, Any]
        The install command and its output, empty when none ran.
    trust_report : dict[str, Any]
        The trust command and its output, empty when none ran.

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
