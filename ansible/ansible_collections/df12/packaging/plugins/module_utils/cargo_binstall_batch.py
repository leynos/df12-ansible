"""Converge a vector of Cargo packages in one module run.

A role that installs many crates used to call ``cargo_binstall`` once per
crate, which costs one remote module dispatch each. The batch applies the
single-crate convergence the module already owns to each entry in order
through ``batch_converge``, so decisions, commands and failure messages stay
those of the single-crate path.
"""

from __future__ import annotations

import typing as typ

from ansible_collections.df12.packaging.plugins.module_utils import batch_converge

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from ansible.module_utils.basic import AnsibleModule

# Options a batch carries inside each ``crates`` entry. The module rejects them
# at the top level when a vector is used, so a request never means both.
PER_CRATE_OPTIONS = ("name", "version", "git", "tag", "locked", "force")


def mutually_exclusive_options() -> list[list[str]]:
    """Return the argument-spec pairs that keep a batch apart from one crate.

    Returns
    -------
    list[list[str]]
        Each pair names two parameters that must not be given together.
    """
    return [
        [batch, option]
        for batch in ("crates", "names")
        for option in (*PER_CRATE_OPTIONS, "names" if batch == "crates" else "crates")
        if (batch, option) != ("names", "crates")
    ]


def requested_crates(params: dict[str, typ.Any]) -> list[dict[str, typ.Any]]:
    """Return the batch as ``crates`` entries, expanding ``names`` shorthand.

    Returns
    -------
    list[dict[str, Any]]
        One entry per requested crate, with the single-crate defaults filled in.
    """
    if params.get("crates") is not None:
        return list(params["crates"])
    return [
        {
            "name": name,
            "version": None,
            "git": None,
            "tag": None,
            "locked": False,
            "force": False,
        }
        for name in params["names"]
    ]


def converge_crates(
    module: AnsibleModule,
    params: dict[str, typ.Any],
    converge_one: cabc.Callable[[dict[str, typ.Any]], None],
) -> None:
    """Converge every requested crate and exit with one result per crate.

    Parameters
    ----------
    module : AnsibleModule
        Module providing the result boundary.
    params : dict[str, Any]
        Validated module parameters, with ``crates`` or ``names`` and the
        shared ``state``, ``cargo_path``, ``root`` and ``no_confirm`` options.
    converge_one : Callable[[dict[str, Any]], None]
        The module's single-crate convergence, given one complete request.

    Notes
    -----
    The first failing crate ends the run. Its failure carries ``results`` for
    the crates that already converged, so a partial run stays diagnosable.
    """
    crates = requested_crates(params)
    batch_converge.validate_unique_names(module, crates, "crates")
    shared = {key: params[key] for key in ("state", "cargo_path", "root", "no_confirm")}
    results = batch_converge.converge_all(
        module,
        crates,
        lambda crate: batch_converge.converge_item(
            module, lambda: converge_one({**shared, **crate})
        ),
        failed_key="failed_crate",
    )
    batch_converge.exit_with_results(module, results, params["state"])
