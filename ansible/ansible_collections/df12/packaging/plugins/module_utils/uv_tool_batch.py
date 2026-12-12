"""Converge a vector of uv tools in one module run.

A role that installs many tools used to call ``uv_tool`` once per tool, which
costs one remote module dispatch (and one ``uv tool list``) per tool. The batch
reads the inventory once and then applies the single-tool convergence in
``uv_package_state`` to each request in order through ``batch_converge``, so the
decisions, commands and failure messages stay those of the single-tool path.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import (
    batch_converge,
    uv_package_state,
)

if typ.TYPE_CHECKING:
    from ansible.module_utils.basic import AnsibleModule

# Per-tool options that a batch carries inside each ``tools`` entry. The
# module rejects them at the top level when ``tools`` is used, so a request can
# never mean both.
PER_TOOL_OPTIONS = (
    "name",
    "version",
    "spec",
    "python",
    "with_packages",
    "with_executables_from",
    "force",
    "reinstall",
)


def mutually_exclusive_options() -> list[list[str]]:
    """Return the argument-spec pairs that keep a batch apart from one tool.

    Returns
    -------
    list[list[str]]
        Each pair names two parameters that must not be given together.
    """
    return [
        [batch, option]
        for batch in ("tools", "names")
        for option in (*PER_TOOL_OPTIONS, "tools" if batch == "names" else "names")
    ]


def requested_tools(params: dict[str, typ.Any]) -> list[dict[str, typ.Any]]:
    """Return the batch as ``tools`` entries, expanding ``names`` shorthand.

    Returns
    -------
    list[dict[str, Any]]
        One entry per requested tool, with the single-tool defaults filled in.
    """
    if params.get("tools") is not None:
        return list(params["tools"])
    return [_name_only(name) for name in params["names"]]


def _name_only(name: str) -> dict[str, typ.Any]:
    """Return the entry ``tools`` would hold for a bare name.

    Returns
    -------
    dict[str, Any]
        The name with every other per-tool option at its default.
    """
    return {
        "name": name,
        "version": None,
        "spec": None,
        "python": None,
        "with_packages": [],
        "with_executables_from": [],
        "force": False,
        "reinstall": False,
    }


def converge_tools(
    module: AnsibleModule, params: dict[str, typ.Any], uv_bin: str
) -> None:
    """Converge every requested tool and exit with one result per tool.

    Parameters
    ----------
    module : AnsibleModule
        Module providing process execution and the result boundary.
    params : dict[str, Any]
        Validated module parameters, with ``tools`` or ``names`` and ``state``.
    uv_bin : str
        Resolved uv executable.

    Notes
    -----
    The first failing tool ends the run. Its failure carries ``results`` for
    the tools that already converged, so a partial run stays diagnosable.
    """
    tools = requested_tools(params)
    batch_converge.validate_unique_names(module, tools, "tools")
    installed = uv_package_state.read_installed_tools(module, uv_bin)
    ensure = (
        uv_package_state.ensure_absent
        if params["state"] == "absent"
        else uv_package_state.ensure_present
    )

    def converge_one(tool: dict[str, typ.Any]) -> None:
        """Converge one tool against the inventory read once for the batch."""
        ensure(
            module,
            {**tool, "state": params["state"]},
            uv_bin,
            installed.get(tool["name"]),
        )

    results = batch_converge.converge_all(
        module,
        tools,
        lambda tool: batch_converge.converge_item(module, lambda: converge_one(tool)),
        failed_key="failed_tool",
    )
    batch_converge.exit_with_results(module, results, params["state"])
