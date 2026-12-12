"""Execute package-manager commands shared by the Bun, Cargo and uv adapters.

Keep executable lookup and process invocation independent of tool-specific
metadata parsing and package-state decisions. Compatibility imports retain the
existing Bun and Cargo helper paths. The install-target selection that the Bun
and uv adapters spell the same way lives here too, parameterized by the
separator between a package name and its version.
"""

from __future__ import annotations

import typing as typ

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule


def resolve_binary(module: AnsibleModule, value: str) -> str:
    """Resolve a package-tool executable or terminate with the existing diagnostic.

    Parameters
    ----------
    module : AnsibleModule
        Module providing executable lookup and terminating failure reporting.
    value : str
        Executable path or command name searched on the managed host.

    Returns
    -------
    str
        Resolved executable path.

    Raises
    ------
    SystemExit
        If executable lookup fails and failure reporting returns.
    """
    path = module.get_bin_path(value, required=False)
    if path:
        return typ.cast("str", path)
    module.fail_json(msg=f"Could not find executable: {value}")
    raise SystemExit(1)


def package_install_target(
    name: str, spec: str | None, version: str | None, *, separator: str
) -> str:
    """Select the install target: the explicit spec, ``name<sep>version`` or name.

    Parameters
    ----------
    name : str
        The package name.
    spec : str | None
        An explicit specifier, which wins when truthy.
    version : str | None
        A version, joined to the name with ``separator`` when truthy.
    separator : str
        The tool's name-to-version separator, such as ``==`` or ``@``.

    Returns
    -------
    str
        The package target selected from the spec, the version, or the name.
    """
    if spec:
        return spec
    if version:
        return f"{name}{separator}{version}"
    return name


def run(
    module: AnsibleModule,
    cmd: list[str],
    env: dict[str, str] | None = None,
    cwd: str | None = None,
) -> tuple[int, str, str]:
    """Execute a package command through the managed-host Ansible runner.

    Parameters
    ----------
    module : AnsibleModule
        Module providing process execution.
    cmd : list[str]
        Exact executable and argument vector.
    env : dict[str, str] | None
        Environment updates, preserving the process's inherited environment.
    cwd : str | None
        Optional working directory used by Bun's package-trust operation.

    Returns
    -------
    tuple[int, str, str]
        Exit status, standard output, and standard error.
    """
    if cwd is None:
        rc, stdout, stderr = module.run_command(cmd, environ_update=env or {})
    else:
        rc, stdout, stderr = module.run_command(cmd, environ_update=env or {}, cwd=cwd)
    return rc, stdout, stderr
