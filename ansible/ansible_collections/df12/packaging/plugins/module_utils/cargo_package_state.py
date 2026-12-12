"""Converge Cargo package state using explicit execution dependencies.

Registry and Git-tag installs share the same result transaction; the metadata
utility owns installed-source parsing and the request schema.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    cargo_package_metadata as metadata,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


def fail_installed_package_query(
    module: AnsibleModule, error: metadata.InstalledPackageQueryError
) -> None:
    """Report a Cargo query failure through the Ansible result boundary.

    Parameters
    ----------
    module : AnsibleModule
        Running module whose ``fail_json`` terminates the request.
    error : metadata.InstalledPackageQueryError
        Failed installed-package query with its status, streams, and command.

    Notes
    -----
    Reports the stable ``Failed to query installed Cargo packages`` message
    alongside the original query details. Successful return is not expected
    because Ansible's ``fail_json`` terminates the module.
    """
    module.fail_json(
        msg="Failed to query installed Cargo packages",
        rc=error.rc,
        stdout=error.stdout,
        stderr=error.stderr,
        cmd=error.cmd,
    )


def _desired_version(params: metadata.CargoBinstallParams) -> str | None:
    """Return the requested registry version, when one was supplied.

    Returns
    -------
    str | None
        The requested registry version, or None when no version was
        supplied.
    """
    return params["version"]


def _installed_version_satisfies_request(
    ctx: metadata.HandlerContext, desired_version: str | None
) -> bool:
    """Return whether the installed package already satisfies the request.

    Returns
    -------
    bool
        Whether the installed package satisfies the requested source and
        version.
    """
    if ctx.params["force"] or ctx.installed_version is None:
        return False
    if ctx.params["git"]:
        return (
            ctx.installed_git_url == ctx.params["git"]
            and ctx.installed_git_tag == ctx.params["tag"]
        )
    return desired_version is None or ctx.installed_version == desired_version


def _finish_install_command(
    params: metadata.CargoBinstallParams, cmd: list[str], target: str
) -> tuple[str, list[str]]:
    """Append the shared ``--force`` flag and target to an install command.

    Both install paths end with the same two steps, and the order is the
    contract: the flag belongs before the target, because cargo and
    cargo-binstall read the target as the last positional argument.

    Returns
    -------
    tuple[str, list[str]]
        The installation target and the completed command arguments.
    """
    if params["force"]:
        cmd.append("--force")
    cmd.append(target)
    return target, cmd


def _build_git_install_command(ctx: metadata.HandlerContext) -> tuple[str, list[str]]:
    """Build the Cargo Git-install target and command.

    Returns
    -------
    tuple[str, list[str]]
        The Git installation target and cargo-binstall command arguments.
    """
    params = ctx.params
    target = params["name"]
    cmd = [
        ctx.cargo_bin,
        "install",
        "--git",
        # Ansible's required_together validation and the Git dispatch guard
        # establish both strings before this command builder is entered.
        typ.cast("str", params["git"]),
        "--tag",
        typ.cast("str", params["tag"]),
    ]
    if params["locked"]:
        cmd.append("--locked")
    return _finish_install_command(params, cmd, target)


def _build_binstall_command(ctx: metadata.HandlerContext) -> tuple[str, list[str]]:
    """Build the cargo-binstall target and command.

    Returns
    -------
    tuple[str, list[str]]
        The package target and cargo-binstall command arguments.
    """
    params = ctx.params
    target = (
        f"{params['name']}@{params['version']}" if params["version"] else params["name"]
    )
    cmd = [ctx.cargo_bin, "binstall"]
    if params["no_confirm"]:
        cmd.append("--no-confirm")
    return _finish_install_command(params, cmd, target)


def _build_present_install_command(
    ctx: metadata.HandlerContext,
) -> tuple[str, list[str]]:
    """Build the appropriate present-state installation command.

    Returns
    -------
    tuple[str, list[str]]
        The selected target and present-state command arguments.
    """
    if ctx.params["git"]:
        return _build_git_install_command(ctx)
    return _build_binstall_command(ctx)


def handle_absent(
    ctx: metadata.HandlerContext, command_runner: metadata.CommandRunner
) -> None:
    """Remove an installed Cargo package or report an unchanged absence.

    Parameters
    ----------
    ctx : metadata.HandlerContext
        Validated request, executable, inherited environment, installed metadata,
        and module boundary for the removal transaction.
    command_runner : metadata.CommandRunner
        Injected executor receiving the module, exact command, and environment.

    Notes
    -----
    An absent package exits unchanged. Check mode reports the uninstall command
    without executing it. Otherwise the executor runs ``cargo uninstall`` with
    the optional install root, and the module exits with the previous version
    and command streams. Command failure terminates through ``fail_json``.
    """
    module, params = ctx.module, ctx.params
    if ctx.installed_version is None:
        module.exit_json(changed=False, name=params["name"], state="absent")

    cmd = [ctx.cargo_bin, "uninstall", "--package", params["name"]]
    if params["root"]:
        cmd.extend(["--root", params["root"]])

    if module.check_mode:
        module.exit_json(
            changed=True,
            name=params["name"],
            state="absent",
            cmd=cmd,
        )

    rc, stdout, stderr = command_runner(module, cmd, ctx.env)
    if rc != 0:
        module.fail_json(
            msg=f"Failed to uninstall Cargo package {params['name']}",
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=cmd,
        )

    module.exit_json(
        changed=True,
        name=params["name"],
        state="absent",
        previous_version=ctx.installed_version,
        cmd=cmd,
        stdout=stdout,
        stderr=stderr,
    )


def _complete_installation(
    ctx: metadata.HandlerContext,
    dependencies: metadata.PresentStateDependencies,
    result: metadata.CompletedInstallation,
) -> None:
    """Confirm the installed package and emit its complete result evidence."""
    module, params = ctx.module, ctx.params
    try:
        installed_after = dependencies.installed_package_reader(
            metadata.InstalledPackageQuery(
                module=module,
                cargo_bin=ctx.cargo_bin,
                crate_name=params["name"],
                env=ctx.env,
            )
        )
    except metadata.InstalledPackageQueryError as error:
        fail_installed_package_query(module, error)
        return
    if installed_after is None:
        module.fail_json(
            msg=(
                f"Installed Cargo package {params['name']} was not visible "
                "after installation"
            ),
            previous_version=ctx.installed_version,
            target=result.target,
            cmd=result.cmd,
            stdout=result.stdout,
            stderr=result.stderr,
        )
        # ``fail_json`` raises, but it is untyped, so return explicitly to keep
        # the post-condition (a package was found) visible to readers and tools.
        return

    module.exit_json(
        changed=True,
        name=params["name"],
        state="present",
        previous_version=ctx.installed_version,
        installed_version=installed_after.version,
        target=result.target,
        cmd=result.cmd,
        stdout=result.stdout,
        stderr=result.stderr,
    )


def handle_present(
    ctx: metadata.HandlerContext, dependencies: metadata.PresentStateDependencies
) -> None:
    """Converge a Cargo package against its requested version or Git source.

    Parameters
    ----------
    ctx : metadata.HandlerContext
        Validated request, executable, inherited environment, installed metadata,
        and module boundary for the installation transaction.
    dependencies : metadata.PresentStateDependencies
        Injected command executor and installed-package reader used after a
        successful installation to confirm its result.

    Notes
    -----
    Matching installed source metadata exits unchanged unless force is enabled.
    Check mode reports the planned installation without invoking dependencies.
    A real installation preserves the requested registry or Git-tag command and
    environment, then requires the installed package to be visible before
    reporting success. All result and failure paths use the Ansible boundary.
    """
    module, params = ctx.module, ctx.params
    desired_version = _desired_version(params)
    if _installed_version_satisfies_request(ctx, desired_version):
        module.exit_json(
            changed=False,
            name=params["name"],
            state="present",
            installed_version=ctx.installed_version,
        )

    target, cmd = _build_present_install_command(ctx)

    if module.check_mode:
        module.exit_json(
            changed=True,
            name=params["name"],
            state="present",
            previous_version=ctx.installed_version,
            target=target,
            cmd=cmd,
        )

    rc, stdout, stderr = dependencies.command_runner(module, cmd, ctx.env)
    if rc != 0:
        module.fail_json(
            msg=f"Failed to install Cargo package {params['name']}",
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=cmd,
        )

    _complete_installation(
        ctx,
        dependencies,
        metadata.CompletedInstallation(target, cmd, stdout, stderr),
    )
