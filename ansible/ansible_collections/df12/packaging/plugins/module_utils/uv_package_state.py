"""Query and converge uv tools with structured Ansible result logging.

The module entry point owns argument validation; this utility preserves the
command and result contract for uv installation and removal.
"""

from __future__ import annotations

import dataclasses
import json
import re
import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    package_commands as _package_commands,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


UV_LIST_RE = re.compile(r"^(?P<name>\S+)\s+v(?P<version>\S+)(?:\s|$)")


def _log_operation(
    module: AnsibleModule,
    operation: str,
    action: str | None = None,
    **fields: object,
) -> None:
    """Emit a structured module log message when Ansible exposes logging."""
    logger = getattr(module, "log", None)
    if logger is None:
        return
    payload = {"operation": operation, **fields}
    if action is not None:
        payload["action"] = action
    logger(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def exit_uv_tool(module: AnsibleModule, **payload: object) -> None:
    """Log and exit with a uv_tool result payload.

    Parameters
    ----------
    module : AnsibleModule
        Module providing structured logging and the result boundary.
    **payload : object
        Validated result fields, including state, changed, and name.
    """
    action = str(payload["state"])
    if not payload["changed"]:
        action = "unchanged"
    version_key = (
        "previous_version" if payload["state"] == "absent" else "installed_version"
    )
    _log_operation(
        module,
        "uv_tool",
        action=action,
        name=payload["name"],
        version=payload.get(version_key),
        changed=payload["changed"],
        state=payload["state"],
    )
    module.exit_json(**payload)


def fail_uv_tool(
    module: AnsibleModule, action: str, msg: str, **payload: object
) -> typ.NoReturn:
    """Log a structured uv_tool failure before failing the Ansible module.

    Parameters
    ----------
    module : AnsibleModule
        Module providing structured logging and the failure boundary.
    action : str
        Failure stage to record.
    msg : str
        Operator-facing failure description.
    **payload : object
        Diagnostic result fields. Command output is excluded from ordinary logs.

    Raises
    ------
    SystemExit
        If a non-terminating test double returns from fail_json.
    """
    log_payload = dict(payload)
    if not getattr(module, "_debug", False):
        for field in ("cmd", "stdout", "stderr"):
            log_payload.pop(field, None)
    _log_operation(
        module,
        "uv_tool",
        action=action,
        changed=False,
        error=msg,
        **log_payload,
    )
    module.fail_json(msg=msg, **payload)
    # Ansible exits here; retain that boundary if an untyped runner returns.
    raise SystemExit(1)


@dataclasses.dataclass(frozen=True, slots=True)
class ConvergeFailure:
    """How one uv-tool convergence reports a failed command.

    The failure stage, the operator-facing description and the tool's identity
    travel together to :func:`run_or_fail`: all three are plain strings, so a
    positional call site could swap the stage for the description without the
    type checker objecting, and a wrong stage would mislabel the run.

    Attributes
    ----------
    action : str
        Failure stage to record, such as ``absent_failed``.
    msg : str
        Operator-facing failure description.
    name : str
        Name of the uv tool the command targets.
    version : str or None
        Version installed before the command ran.
    state : str
        Requested state, ``present`` or ``absent``.
    """

    action: str
    msg: str
    name: str
    version: str | None
    state: str

    def report(self, module: AnsibleModule, **diagnostics: object) -> typ.NoReturn:
        """Fail the module with this convergence's identity and diagnostics.

        Parameters
        ----------
        module : AnsibleModule
            Module providing structured logging and the failure boundary.
        **diagnostics : object
            Exit status and command streams recorded with the failure.

        Notes
        -----
        The run ends in ``module.fail_json``; the declared ``NoReturn`` records
        that boundary for callers rather than being enforced here.
        """
        fail_uv_tool(
            module,
            action=self.action,
            msg=self.msg,
            name=self.name,
            version=self.version,
            state=self.state,
            **diagnostics,
        )


def resolve_binary(module: AnsibleModule, value: str) -> str:
    """Resolve the requested executable or fail the Ansible module.

    Returns
    -------
    str
        The absolute path to the requested executable.
    """
    path = module.get_bin_path(value, required=False)
    if path:
        return path
    msg = f"Could not find executable: {value}"
    fail_uv_tool(module, action="resolve_failed", msg=msg, uv_path=value)


def run(module: AnsibleModule, cmd: list[str]) -> tuple[int, str, str]:
    """Run cmd via the Ansible module runner and return rc, stdout, and stderr.

    Returns
    -------
    tuple[int, str, str]
        The command exit status, standard output, and standard error.
    """
    rc, stdout, stderr = module.run_command(cmd)
    return rc, stdout, stderr


def read_installed_tools(module: AnsibleModule, uv_bin: str) -> dict[str, str]:
    """Return installed tool versions parsed from ``uv tool list``.

    Returns
    -------
    dict[str, str]
        A mapping from installed tool names to their reported versions.
    """
    rc, stdout, stderr = run(module, [uv_bin, "tool", "list"])
    if rc != 0:
        msg = "Failed to query installed uv tools"
        fail_uv_tool(
            module,
            action="list_failed",
            msg=msg,
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=[uv_bin, "tool", "list"],
        )

    tools: dict[str, str] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        match = UV_LIST_RE.match(line)
        if match:
            tools[match.group("name")] = match.group("version")
    return tools


def build_install_target(params: dict[str, typ.Any]) -> str:
    """Compute the package install target string from spec, version, or name.

    Returns
    -------
    str
        The package target selected from the explicit specifier, version, or
        package name.
    """
    return _package_commands.package_install_target(
        params["name"], params["spec"], params["version"], separator="=="
    )


def build_install_cmd(
    params: dict[str, typ.Any], uv_bin: str, install_target: str
) -> list[str]:
    """Build the uv tool install command list from params, uv_bin, and target.

    Returns
    -------
    list[str]
        The argument vector for the requested global package installation.
    """
    cmd = [uv_bin, "tool", "install"]
    # ``--reinstall`` rebuilds the environment, but uv only replaces the
    # linked executables in place when ``--force`` accompanies it.
    if params["force"] or params.get("reinstall"):
        cmd.append("--force")
    if params.get("reinstall"):
        cmd.append("--reinstall")
    if params["python"]:
        cmd.extend(["--python", params["python"]])
    for pkg in params["with_packages"]:
        cmd.extend(["--with", pkg])
    for pkg in params["with_executables_from"]:
        cmd.extend(["--with-executables-from", pkg])
    cmd.append(install_target)
    return cmd


def run_or_fail(
    module: AnsibleModule,
    cmd: list[str],
    *,
    failure: ConvergeFailure,
) -> tuple[str, str]:
    """Run cmd, reporting a non-zero status as a failed uv tool operation.

    Every converging operation shares the same diagnostic bundle -- the exit
    status and both command streams -- so the bundle is assembled once here
    rather than restated per operation.

    Parameters
    ----------
    module : AnsibleModule
        Module providing process execution and the failure boundary.
    cmd : list[str]
        Exact executable and argument vector to run.
    failure : ConvergeFailure
        The failure stage, operator-facing message and tool identity to report.

    Returns
    -------
    tuple[str, str]
        The command's standard output and standard error. A non-zero status
        does not return; it ends the run through ``module.fail_json``.
    """
    rc, stdout, stderr = run(module, cmd)
    if rc != 0:
        failure.report(
            module,
            rc=rc,
            stdout=stdout,
            stderr=stderr,
            cmd=cmd,
        )
    return stdout, stderr


def ensure_absent(
    module: AnsibleModule,
    params: dict[str, typ.Any],
    uv_bin: str,
    installed_version: str | None,
) -> None:
    """Ensure the specified uv tool is absent."""
    if installed_version is None:
        exit_uv_tool(module, changed=False, name=params["name"], state="absent")

    failure = ConvergeFailure(
        action="absent_failed",
        msg=f"Failed to uninstall uv tool {params['name']}",
        name=params["name"],
        version=installed_version,
        state="absent",
    )
    cmd = [uv_bin, "tool", "uninstall", params["name"]]
    if module.check_mode:
        exit_uv_tool(module, changed=True, name=params["name"], state="absent", cmd=cmd)

    stdout, stderr = run_or_fail(module, cmd, failure=failure)

    exit_uv_tool(
        module,
        changed=True,
        name=params["name"],
        state="absent",
        previous_version=installed_version,
        cmd=cmd,
        stdout=stdout,
        stderr=stderr,
    )


def is_current(params: dict[str, typ.Any], installed_version: str | None) -> bool:
    """Report whether an installed tool already satisfies the request.

    Returns
    -------
    bool
        True when the tool is installed at the requested version, or at any
        version when none is requested, and no reinstall was asked for.
    """
    if installed_version is None or params.get("reinstall"):
        return False
    desired_version = params["version"]
    return desired_version is None or installed_version == desired_version


def ensure_present(
    module: AnsibleModule,
    params: dict[str, typ.Any],
    uv_bin: str,
    installed_version: str | None,
) -> None:
    """Ensure the specified uv tool is present."""
    if is_current(params, installed_version):
        exit_uv_tool(
            module,
            changed=False,
            name=params["name"],
            state="present",
            installed_version=installed_version,
        )

    install_target = build_install_target(params)
    failure = ConvergeFailure(
        action="present_failed",
        msg=f"Failed to install uv tool {params['name']}",
        name=params["name"],
        version=installed_version,
        state="present",
    )
    cmd = build_install_cmd(params, uv_bin, install_target)
    if module.check_mode:
        exit_uv_tool(
            module,
            changed=True,
            name=params["name"],
            state="present",
            previous_version=installed_version,
            target=install_target,
            cmd=cmd,
        )

    stdout, stderr = run_or_fail(module, cmd, failure=failure)

    installed_after = read_installed_tools(module, uv_bin)
    exit_uv_tool(
        module,
        changed=True,
        name=params["name"],
        state="present",
        previous_version=installed_version,
        installed_version=installed_after.get(params["name"]),
        target=install_target,
        cmd=cmd,
        stdout=stdout,
        stderr=stderr,
    )
